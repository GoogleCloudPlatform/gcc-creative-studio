# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Behavioral, security, auth, and gallery tests for NB3 core generation APIs."""

import asyncio
import base64
import io
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image as PILImage
import pytest
from sqlalchemy.dialects import postgresql

from src.auth.auth_guard import get_current_user

from src.common.base_dto import (
    NANO_BANANA_3_MODEL_ALIASES,
    AspectRatioEnum,
    AssetReferenceDto,
    GenerationModelEnum,
    MimeTypeEnum,
    StyleEnum,
    is_nano_banana_3_model,
)
from src.common.schema.media_item_model import (
    JobStatusEnum,
    MediaItemModel,
)
from src.common.secret_redaction import (
    SecretRedactionFilter,
    redact_secrets,
)
from src.folders.repository.folder_repository import FolderRepository
from src.galleries.dto.gallery_response_dto import MediaItemResponse
from src.galleries.dto.gallery_search_dto import GallerySearchDto
from src.galleries.repository.unified_gallery_repository import (
    UnifiedGalleryRepository,
)
from src.galleries.revision_lineage import RevisionLineage
from src.images.dto.clean_upscale_dto import CleanUpscaleDto
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.dto.upscale_imagen_dto import UpscaleImagenDto
from src.images.imagen_controller import router as imagen_router
from src.images.imagen_service import ImagenService
from src.images.nano_banana_3_adapter import (
    NanoBanana3ApiError,
    Nb3GenerateResult,
    Nb3OutputImage,
    register_redact_token,
)
from src.images.nb3_generation_handlers import (
    _execute_nb3_batch,
    fail_rows,
    format_nb3_vertex_error,
)
from src.images.nb3_upscale_handlers import (
    MAX_UPSCALE_BATCH_BYTES,
    _execute_clean_upscale_batch,
    _process_clean_upscale_in_background,
    _UpscaleInputSpec,
    upscale_bytes_via_nb3,
)
from src.multimodal.gemini_service import GEMINI_I2I_TEXT_PRESERVATION_HEADER
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    SourceAssetModel,
)
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.generation_workspace import (
    GenerationContext,
    WorkerReferenceAuthorizer,
)
from src.workspaces.schema.workspace_model import (
    WorkspaceModel,
    WorkspaceRoleEnum,
    WorkspaceScopeEnum,
)


def _png_bytes(
    size: tuple[int, int] = (64, 64),
    color: tuple[int, ...] = (20, 140, 220, 128),
    mode: str = "RGBA",
) -> bytes:
    img = PILImage.new(mode, size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _user(uid: int = 10, role: UserRoleEnum = UserRoleEnum.USER) -> UserModel:
    return UserModel(
        id=uid,
        email=f"u{uid}@example.com",
        name=f"User {uid}",
        roles=[role],
    )


def _ws(
    ws_id: int,
    scope: WorkspaceScopeEnum,
    owner_id: int,
    role: WorkspaceRoleEnum = WorkspaceRoleEnum.EDITOR,
) -> WorkspaceModel:
    return WorkspaceModel(
        id=ws_id,
        name=f"WS-{ws_id}",
        owner_id=owner_id,
        scope=scope,
        current_user_role=role,
    )


def _media_item(
    item_id: int = 50,
    workspace_id: int = 10,
    user_id: int = 10,
    *,
    status: JobStatusEnum = JobStatusEnum.COMPLETED,
    folder_id: int | None = None,
) -> MediaItemModel:
    return MediaItemModel(
        id=item_id,
        workspace_id=workspace_id,
        folder_id=folder_id,
        user_id=user_id,
        user_email=f"u{user_id}@example.com",
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
        prompt="Test prompt",
        original_prompt="Test prompt",
        status=status,
        aspect_ratio=AspectRatioEnum.RATIO_1_1,
        gcs_uris=["gs://test-bucket/out.png"],
        thumbnail_uris=["gs://test-bucket/thumb.webp"],
    )


@pytest.mark.anyio
async def test_nb3_batch_rows_and_media_item_response_fields() -> None:
    user = _user(10)
    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    next_id = 100

    async def _create(item: MediaItemModel) -> MediaItemModel:
        nonlocal next_id
        next_id += 1
        item.id = next_id
        return item

    media_repo.create = AsyncMock(side_effect=_create)
    sa_repo = AsyncMock()
    gcs = MagicMock(bucket_name="test-bucket")

    svc = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=media_repo,
        gemini_service=AsyncMock(),
        gcs_service=gcs,
        source_asset_repo=sa_repo,
    )
    mock_exec = MagicMock()
    ctx = GenerationContext(10, 10, None)
    lin = RevisionLineage(None, None, 1, None)

    with (
        patch(
            "src.images.imagen_service.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.imagen_service.resolve_generation_context",
            new=AsyncMock(return_value=ctx),
        ),
        patch(
            "src.images.imagen_service.resolve_revision_lineage",
            new=AsyncMock(return_value=lin),
        ),
    ):
        batch_resp = await svc.start_image_generation_job(
            CreateImagenDto(
                workspace_id=10,
                prompt="Studio sneaker",
                generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                number_of_media=3,
                background="TRANSPARENT",
                output_format="PNG",
                thinking_level="HIGH",
                image_search=True,
                url_context=True,
                ultra_high_reference_detail=True,
            ),
            user,
            mock_exec,
        )

    assert isinstance(batch_resp, MediaItemResponse)
    assert batch_resp.id == 101
    assert batch_resp.batch_id is not None
    assert batch_resp.has_alpha is True
    assert batch_resp.background_mode == "TRANSPARENT"
    assert batch_resp.output_format == "image/png"
    assert batch_resp.batch_items is not None
    assert len(batch_resp.batch_items) == 3
    assert [it.id for it in batch_resp.batch_items] == [101, 102, 103]
    assert {it.batch_id for it in batch_resp.batch_items} == {
        batch_resp.batch_id
    }
    assert all(it.num_media == 1 for it in batch_resp.batch_items)
    mock_exec.submit.assert_called_once()


@pytest.mark.anyio
async def test_nb3_prompt_rewriting_modifiers_and_per_row_sessions() -> None:
    user = _user(10)
    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    gcs = MagicMock(bucket_name="test-bucket")
    gcs.upload_bytes_to_gcs.side_effect = (
        lambda data, name, mime: f"gs://test-bucket/{name}"
    )

    sessions_opened: list[AsyncMock] = []
    active_sessions = 0
    sessions_open_during_api: list[int] = []

    class _SessionCtx:
        async def __aenter__(self) -> AsyncMock:
            nonlocal active_sessions
            active_sessions += 1
            s = AsyncMock()
            row_obj = _media_item(item_id=11, workspace_id=10, user_id=10)
            row_res = MagicMock()
            row_res.scalar_one_or_none.return_value = row_obj
            s.execute = AsyncMock(return_value=row_res)
            sessions_opened.append(s)
            return s

        async def __aexit__(self, *args) -> None:
            nonlocal active_sessions
            active_sessions -= 1
            return None

    fake_gemini = AsyncMock()
    fake_gemini.apply_brand_guidelines_to_dto = AsyncMock(
        return_value="BRAND_PREFIX\n\nGlass sneaker"
    )
    fake_gemini.enhance_prompt_from_dto = AsyncMock(
        return_value="ENHANCED_PROMPT"
    )
    fake_adapter = AsyncMock()

    async def _gen_content(**kwargs):
        sessions_open_during_api.append(active_sessions)
        return Nb3GenerateResult(
            images=[Nb3OutputImage(_png_bytes((32, 32)), "image/png")]
        )

    fake_adapter.generate_content = AsyncMock(side_effect=_gen_content)
    auth = WorkerReferenceAuthorizer(AsyncMock(), 10, user=user)

    with (
        patch(
            "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
            return_value="gs://test-bucket/t.webp",
        ),
        patch(
            "src.images.nb3_generation_handlers.record_lineage_safely",
            new=AsyncMock(),
        ),
    ):
        await _execute_nb3_batch(
            [11, 12, 13],
            CreateImagenDto(
                workspace_id=10,
                prompt="Glass sneaker",
                generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                number_of_media=3,
                use_brand_guidelines=True,
                style=StyleEnum.MODERN,
                negative_prompt="blur",
            ),
            user,
            media_repo,
            AsyncMock(),
            gcs,
            fake_gemini,
            fake_adapter,
            auth,
            db_factory=_SessionCtx,
        )

    assert len(sessions_opened) == 3
    assert fake_adapter.generate_content.await_count == 3
    assert sessions_open_during_api == [0, 0, 0]
    assert sum(s.commit.await_count for s in sessions_opened) == 3
    fake_gemini.apply_brand_guidelines_to_dto.assert_awaited_once()
    sent_prompt = fake_adapter.generate_content.call_args.kwargs["prompt"]
    assert "BRAND_PREFIX" in sent_prompt
    assert "Style: Modern" in sent_prompt
    assert "Avoid: blur" in sent_prompt

    # Row-level failure isolation with db_factory: fail row 2 rolls back err_db,
    # while rows 1 and 3 commit independently.
    fail_sessions: list[AsyncMock] = []
    call_idx = 0

    class _FailRowCtx:
        async def __aenter__(self) -> AsyncMock:
            s = AsyncMock()
            row_obj = _media_item(item_id=21, workspace_id=10, user_id=10)
            row_res = MagicMock()
            row_res.scalar_one_or_none.return_value = row_obj
            s.execute = AsyncMock(return_value=row_res)
            fail_sessions.append(s)
            return s

        async def __aexit__(self, *args) -> None:
            return None

    async def _gen_partial(**kwargs):
        nonlocal call_idx
        call_idx += 1
        if call_idx == 2:
            raise RuntimeError("Transient vertex fault")
        return Nb3GenerateResult(
            images=[Nb3OutputImage(_png_bytes((32, 32)), "image/png")]
        )

    partial_adapter = AsyncMock()
    partial_adapter.generate_content = AsyncMock(side_effect=_gen_partial)
    with (
        patch(
            "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
            return_value="gs://test-bucket/t.webp",
        ),
        patch(
            "src.images.nb3_generation_handlers.record_lineage_safely",
            new=AsyncMock(),
        ),
    ):
        await _execute_nb3_batch(
            [21, 22, 23],
            CreateImagenDto(
                workspace_id=10,
                prompt="Partial x3",
                generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                number_of_media=3,
            ),
            user,
            media_repo,
            AsyncMock(),
            gcs,
            fake_gemini,
            partial_adapter,
            auth,
            db_factory=_FailRowCtx,
        )
    assert partial_adapter.generate_content.await_count == 3
    assert any(s.rollback.await_count >= 1 for s in fail_sessions)
    assert sum(s.commit.await_count for s in fail_sessions) == 3

    # enhance_prompt=True + reference image appends text-preservation guidance
    # to the Vertex payload while keeping persisted media_items.prompt clean
    # and recording raw user prompt in lineage.
    fake_adapter.generate_content.reset_mock()
    media_repo.update.reset_mock()
    sa_repo = AsyncMock()
    sa_repo.get_by_id = AsyncMock(
        return_value=SourceAssetModel(
            id=55,
            workspace_id=10,
            user_id=10,
            gcs_uri="gs://test-bucket/ref.png",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            scope=AssetScopeEnum.PRIVATE,
        )
    )
    gcs.download_bytes_from_gcs.return_value = _png_bytes((32, 32))
    with (
        patch(
            "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
            return_value="gs://test-bucket/t.webp",
        ),
        patch(
            "src.images.nb3_generation_handlers.record_lineage_safely",
            new=AsyncMock(),
        ) as mock_lin,
    ):
        await _execute_nb3_batch(
            [14],
            CreateImagenDto(
                workspace_id=10,
                prompt="Raw sneaker prompt",
                generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                enhance_prompt=True,
                use_brand_guidelines=True,
                source_asset_ids=[55],
            ),
            user,
            media_repo,
            sa_repo,
            gcs,
            fake_gemini,
            fake_adapter,
            auth,
        )
    fake_gemini.enhance_prompt_from_dto.assert_awaited_once()
    sent_enhanced = fake_adapter.generate_content.call_args.kwargs["prompt"]
    assert sent_enhanced.startswith("ENHANCED_PROMPT")
    assert GEMINI_I2I_TEXT_PRESERVATION_HEADER in sent_enhanced
    persisted_prompt = media_repo.update.call_args.args[1]["prompt"]
    assert persisted_prompt == "ENHANCED_PROMPT"
    assert GEMINI_I2I_TEXT_PRESERVATION_HEADER not in persisted_prompt
    assert mock_lin.call_args.kwargs["user_prompt"] == "Raw sneaker prompt"


@pytest.mark.anyio
async def test_nb3_text_only_fail_closed_external_url_and_ref_video() -> None:
    user = _user(1)
    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    gcs = MagicMock(bucket_name="ws10")
    gcs.upload_bytes_to_gcs.side_effect = (
        lambda data, name, mime: f"gs://ws10/{name}"
    )

    auth = WorkerReferenceAuthorizer(AsyncMock(), 10, user=user)
    auth.is_allowed = AsyncMock(return_value=True)

    # Text-only / empty NB3 response must mark row FAILED, never COMPLETED [].
    empty_adapter = AsyncMock()
    empty_adapter.generate_content = AsyncMock(
        return_value=Nb3GenerateResult(images=[], text_parts=["Safety blocked"])
    )
    await _execute_nb3_batch(
        [702],
        CreateImagenDto(
            workspace_id=10,
            prompt="Blocked prompt",
            generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
        ),
        user,
        media_repo,
        AsyncMock(),
        gcs,
        AsyncMock(),
        empty_adapter,
        auth,
    )
    fail_upd = media_repo.update.call_args.args[1]
    assert fail_upd["status"] == JobStatusEnum.FAILED
    assert "Safety blocked" in fail_upd["error_message"]

    # reference_video + video source_asset_id pass to adapter.generate_content.
    vid_bytes = b"ftypmp42-fake-video"
    ref_vid_sa = SourceAssetModel(
        id=91,
        workspace_id=10,
        user_id=1,
        gcs_uri="gs://ws10/clip.mp4",
        mime_type=MimeTypeEnum.VIDEO_MP4,
        scope=AssetScopeEnum.PRIVATE,
    )
    ref_sa_upper = SimpleNamespace(
        id=92,
        workspace_id=10,
        user_id=1,
        gcs_uri="gs://ws10/clip2.mp4",
        mime_type="VIDEO/MP4",
        scope=AssetScopeEnum.PRIVATE,
        deleted_at=None,
    )
    sa_repo = AsyncMock()
    sa_repo.get_by_id = AsyncMock(
        side_effect=lambda aid: ref_vid_sa if aid == 91 else ref_sa_upper
    )
    gcs.download_bytes_from_gcs.return_value = vid_bytes
    vid_adapter = AsyncMock()
    vid_adapter.generate_content = AsyncMock(
        return_value=Nb3GenerateResult(
            images=[Nb3OutputImage(_png_bytes((32, 32)), "image/png")]
        )
    )
    media_repo.update.reset_mock()
    with (
        patch(
            "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
            return_value="gs://ws10/t.webp",
        ),
        patch(
            "src.images.nb3_generation_handlers.record_lineage_safely",
            new=AsyncMock(),
        ),
    ):
        await _execute_nb3_batch(
            [751],
            CreateImagenDto(
                workspace_id=10,
                prompt="Extract keyframe",
                generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                reference_video=AssetReferenceDto(id=91, type="source_asset"),
                source_asset_ids=[92],
            ),
            user,
            media_repo,
            sa_repo,
            gcs,
            AsyncMock(),
            vid_adapter,
            auth,
        )
    gen_kw = vid_adapter.generate_content.call_args.kwargs
    assert len(gen_kw["reference_videos"]) == 2
    assert gen_kw["reference_images"] is None
    assert (
        media_repo.update.call_args.args[1]["status"] == JobStatusEnum.COMPLETED
    )

    # external_url rejected 400 in start_image_generation_job.
    svc = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=AsyncMock(db=AsyncMock()),
        gemini_service=AsyncMock(),
        gcs_service=gcs,
        source_asset_repo=AsyncMock(),
    )
    with (
        patch(
            "src.images.imagen_service.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.imagen_service.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(10, 10, None)),
        ),
        pytest.raises(HTTPException) as exc_ext,
    ):
        await svc.start_image_generation_job(
            CreateImagenDto(
                workspace_id=10,
                prompt="YT ref",
                generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                external_url="https://youtube.com/watch?v=dQw4w9WgXcQ",
            ),
            user,
            MagicMock(),
        )
    assert exc_ext.value.status_code == 400


@pytest.mark.anyio
async def test_nb3_parent_folder_inheritance() -> None:
    user = _user(1)
    folder_parent = _media_item(item_id=81, workspace_id=1, folder_id=88)
    svc_repo = AsyncMock()
    svc_repo.db = AsyncMock()
    svc_repo.get_by_id = AsyncMock(return_value=folder_parent)
    svc_repo.create = AsyncMock(
        side_effect=lambda m: m.model_copy(update={"id": 805})
    )
    svc = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=svc_repo,
        gemini_service=AsyncMock(),
        gcs_service=MagicMock(bucket_name="ws1"),
        source_asset_repo=AsyncMock(),
    )
    with (
        patch(
            "src.images.imagen_service.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.imagen_service.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(1, 1, None)),
        ),
        patch(
            "src.images.imagen_service.resolve_revision_lineage",
            new=AsyncMock(return_value=RevisionLineage(None, None, 1, None)),
        ),
    ):
        created_resp = await svc.start_image_generation_job(
            CreateImagenDto(
                workspace_id=1,
                prompt="Inherit parent folder",
                generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                parent_media_item_id=81,
            ),
            user,
            MagicMock(),
        )
    assert created_resp.folder_id == 88


@pytest.mark.anyio
async def test_nb3_vertex_error_formatting_and_secret_redaction(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verifies format_vertex_model_error wiring and secret redaction across NB3 handlers."""
    oauth_prefix = "ya" + "29."
    secret_tok = f"{oauth_prefix}nb3-super-secret-oauth-token-987654321"
    register_redact_token(secret_tok)

    err_404 = NanoBanana3ApiError(
        404,
        "Publisher Model `projects/p/locations/global/publishers/google/models/gemini-nano-banana-3` "
        f"was not found (Bearer {secret_tok})",
    )
    msg_404 = format_nb3_vertex_error(err_404)
    assert msg_404 is not None
    assert "Model 'gemini-nano-banana-3'" in msg_404
    assert "Vertex AI Model Garden" in msg_404
    assert "(global)" in msg_404
    assert secret_tok not in msg_404

    err_403 = NanoBanana3ApiError(403, f"Permission denied ({secret_tok})")
    msg_403 = format_nb3_vertex_error(err_403)
    assert msg_403 is not None
    assert (
        "Access to Model 'gemini-nano-banana-3' was denied (global)" in msg_403
    )
    assert secret_tok not in msg_403

    err_gcs = NanoBanana3ApiError(
        403, "Permission denied reading gs://my-bucket/input.png"
    )
    assert format_nb3_vertex_error(err_gcs) is None

    secret_model_tok = "toksecretmodel987654"
    register_redact_token(secret_model_tok)
    err_secret_model = RuntimeError(
        f"Vertex AI publisher model publishers/google/models/{secret_model_tok} was not found"
    )
    msg_secret_model = format_nb3_vertex_error(err_secret_model)
    assert msg_secret_model is not None
    assert secret_model_tok not in msg_secret_model
    assert "[REDACTED]" in msg_secret_model

    repo = AsyncMock()
    repo.db = AsyncMock()
    repo.update = AsyncMock(return_value=_media_item(item_id=301))

    await fail_rows(repo, [301], err_404)
    upd_404 = repo.update.call_args.args[1]
    assert upd_404["status"] == JobStatusEnum.FAILED
    assert (
        "Model 'gemini-nano-banana-3' is not available"
        in upd_404["error_message"]
    )
    assert secret_tok not in upd_404["error_message"]

    repo.update.reset_mock()
    await fail_rows(
        repo, [301], RuntimeError(f"Transport failed with Bearer {secret_tok}")
    )
    upd_raw = repo.update.call_args.args[1]
    assert upd_raw["status"] == JobStatusEnum.FAILED
    assert secret_tok not in upd_raw["error_message"]
    assert "[REDACTED]" in upd_raw["error_message"]

    gen_repo = AsyncMock()
    gen_repo.db = AsyncMock()
    gen_repo.update = AsyncMock(return_value=_media_item(item_id=302))
    failing_gen_adapter = MagicMock(
        model_id="gemini-nano-banana-3", location="global"
    )
    failing_gen_adapter.generate_content = AsyncMock(side_effect=err_403)
    user = _user(1)
    await _execute_nb3_batch(
        [302],
        CreateImagenDto(
            workspace_id=1,
            prompt="Vertex 403 test",
            generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
        ),
        user,
        gen_repo,
        AsyncMock(),
        MagicMock(bucket_name="test-bucket"),
        AsyncMock(),
        failing_gen_adapter,
        WorkerReferenceAuthorizer(AsyncMock(), 1, user=user),
    )
    gen_fail = gen_repo.update.call_args.args[1]
    assert gen_fail["status"] == JobStatusEnum.FAILED
    assert "Access to Model 'gemini-nano-banana-3' was denied (global)" in (
        gen_fail["error_message"]
    )
    assert secret_tok not in gen_fail["error_message"]

    dyn_tok = "dynamic-secret-oauth-token-998877"
    register_redact_token(dyn_tok)
    assert dyn_tok not in redact_secrets(f"leaked {dyn_tok}")
    other_logger = logging.getLogger("test.nb3.redaction.propagation")
    rec = logging.LogRecord(
        other_logger.name,
        logging.ERROR,
        __file__,
        1,
        f"msg {dyn_tok}",
        (),
        None,
    )
    rec.exc_info = RuntimeError(f"boom {dyn_tok}")  # type: ignore[assignment]
    assert SecretRedactionFilter().filter(rec) is True
    assert dyn_tok not in rec.getMessage()
    assert rec.exc_text is not None and dyn_tok not in rec.exc_text
    assert rec.exc_info is None

    caplog.clear()
    with caplog.at_level(
        logging.ERROR, logger="src.images.nb3_generation_handlers"
    ):
        await fail_rows(repo, [999], RuntimeError(f"trace {dyn_tok}"))
    assert dyn_tok not in caplog.text


def test_nb3_normalization_and_gallery_model_alias_filter() -> None:
    assert is_nano_banana_3_model("  GEMINI-NANO-BANANA-3  ") is True
    norm_dto = CreateImagenDto(
        workspace_id=10,
        prompt="Norm",
        generation_model="  GEMINI-NANO-BANANA-3 ",
        output_format="AUTO",
        background=" transparent ",
        thinking_level=" high ",
    )
    assert norm_dto.generation_model == GenerationModelEnum.GEMINI_NANO_BANANA_3
    assert norm_dto.output_format is None
    assert norm_dto.background == "TRANSPARENT"
    assert norm_dto.thinking_level == "HIGH"
    assert (
        CreateImagenDto(
            workspace_id=10,
            prompt="PNG",
            generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
            output_format="IMAGE/PNG",
        ).output_format
        == "image/png"
    )
    assert (
        CreateImagenDto(
            workspace_id=10,
            prompt="JPG",
            generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
            output_format="IMAGE/JPEG",
        ).output_format
        == "image/jpeg"
    )

    up_dto = UpscaleImagenDto(
        generation_model="  GEMINI-NANO-BANANA-3 ",
        user_image="gs://test-bucket/img.png",
    )
    assert up_dto.generation_model == GenerationModelEnum.GEMINI_NANO_BANANA_3

    search_alias = GallerySearchDto(model="  gemini-nano-banana-3  ")
    assert search_alias.model == GenerationModelEnum.GEMINI_NANO_BANANA_3

    repo = UnifiedGalleryRepository(AsyncMock())
    subq = repo._build_filtered_keys_subquery(
        search_alias, requesting_user_id=1
    )
    assert subq is not None
    sql = str(
        subq.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    for alias in NANO_BANANA_3_MODEL_ALIASES:
        assert alias in sql


@pytest.mark.anyio
async def test_folder_cross_workspace_move_clears_batch_id() -> None:
    mock_db = AsyncMock()
    repo = FolderRepository(mock_db)
    repo.get_folder_by_id = AsyncMock(
        side_effect=[
            SimpleNamespace(
                id=10, workspace_id=1, name="Src", parent_id=None, user_id=1
            ),
            SimpleNamespace(
                id=20, workspace_id=2, name="Dst", parent_id=None, user_id=1
            ),
        ]
    )
    media_row = _media_item(item_id=1, workspace_id=1, user_id=1)
    media_exec = MagicMock()
    media_exec.scalars.return_value.all.return_value = [media_row]
    empty_exec = MagicMock(rowcount=1)
    empty_exec.scalars.return_value.all.return_value = []
    mock_db.execute = AsyncMock(
        side_effect=[media_exec, empty_exec, empty_exec, empty_exec, empty_exec]
    )
    repo.get_child_folders = AsyncMock(return_value=[])

    await repo.merge_folders(
        source_folder_id=10,
        target_folder_id=20,
        target_workspace_id=2,
        is_copy=False,
        commit=False,
    )

    update_stmt = mock_db.execute.call_args_list[1].args[0]
    compiled = str(
        update_stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "batch_id=NULL" in compiled

    # Also verify move_folder_to_workspace clears batch_id across workspaces.
    move_db = AsyncMock()
    empty_move_res = MagicMock(rowcount=1)
    empty_move_res.scalars.return_value.all.return_value = []
    move_db.execute = AsyncMock(return_value=empty_move_res)
    move_repo = FolderRepository(move_db)
    move_repo.get_folder_by_id = AsyncMock(
        return_value=SimpleNamespace(
            id=10, workspace_id=1, name="Src", parent_id=None, user_id=1
        )
    )
    move_repo.get_descendant_ids = AsyncMock(return_value=[10])
    await move_repo.move_folder_to_workspace(
        folder_id=10, target_workspace_id=2, commit=False
    )
    move_sqls = [
        str(
            c.args[0].compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        for c in move_db.execute.call_args_list
    ]
    media_updates = [s for s in move_sqls if s.startswith("UPDATE media_items")]
    assert len(media_updates) == 1
    assert "batch_id=NULL" in media_updates[0]


@pytest.mark.anyio
async def test_clean_upscale_cross_workspace_id_injection_rejected_403() -> (
    None
):
    caller = _user(1)
    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    img_svc = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=media_repo,
        gemini_service=AsyncMock(),
        gcs_service=MagicMock(bucket_name="test-bucket"),
        source_asset_repo=AsyncMock(),
    )

    with patch(
        "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
        new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
    ):
        db_res = MagicMock()
        db_res.all.return_value = [(999,)]
        media_repo.db.execute = AsyncMock(return_value=db_res)

        with pytest.raises(HTTPException) as exc_cu:
            await img_svc.start_clean_upscale_job(
                CleanUpscaleDto(
                    workspace_id=1,
                    target_resolution="2K",
                    media_item_ids=[888],
                ),
                caller,
                MagicMock(),
            )
        assert exc_cu.value.status_code == 403
        img_svc.gcs_service.download_bytes_from_gcs.assert_not_called()


def test_clean_upscale_controller_bounds_batch() -> None:
    editor = _user(1)
    mock_svc = AsyncMock()
    mock_svc.start_clean_upscale_job = AsyncMock()

    app = FastAPI()
    app.include_router(imagen_router)
    app.state.executor = MagicMock()
    app.dependency_overrides[get_current_user] = lambda: editor
    app.dependency_overrides[ImagenService] = lambda: mock_svc
    client = TestClient(app)

    # > 14 images rejected (422), 0 rejected (422).
    small_b64 = _b64(_png_bytes((64, 64)))
    resp_15 = client.post(
        "/api/images/clean-upscale",
        json={
            "workspaceId": 1,
            "targetResolution": "2K",
            "inlineImagesBase64": [small_b64] * 15,
        },
    )
    assert resp_15.status_code == 422

    resp_0 = client.post(
        "/api/images/clean-upscale",
        json={"workspaceId": 1, "targetResolution": "2K"},
    )
    assert resp_0.status_code == 422

    # 14 images accepted via controller.
    mock_svc.start_clean_upscale_job.return_value = {
        "batchId": "b14",
        "items": [],
    }
    resp_14 = client.post(
        "/api/images/clean-upscale",
        json={
            "workspaceId": 1,
            "targetResolution": "2K",
            "inlineImagesBase64": [small_b64] * 14,
        },
    )
    assert resp_14.status_code == 200
    assert resp_14.json()["batchId"] == "b14"


@pytest.mark.anyio
async def test_clean_upscale_8k_floor_downscale_alpha_and_legacy_mapping() -> (
    None
):
    user = _user(1)
    personal_ws = _ws(
        1, WorkspaceScopeEnum.PERSONAL, 1, WorkspaceRoleEnum.OWNER
    )
    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    nid = 300

    async def _create(item: MediaItemModel) -> MediaItemModel:
        nonlocal nid
        nid += 1
        item.id = nid
        return item

    media_repo.create = AsyncMock(side_effect=_create)
    gcs = MagicMock(bucket_name="test-bucket")
    gcs.upload_bytes_to_gcs.side_effect = (
        lambda data, name, mime: f"gs://test-bucket/{name}"
    )
    svc = ImagenService(
        iam_signer_credentials=MagicMock(
            generate_presigned_url=lambda u: f"https://signed/{u}",
            generate_presigned_url_async=AsyncMock(
                side_effect=lambda u: f"https://signed/{u}"
            ),
        ),
        media_repo=media_repo,
        gemini_service=AsyncMock(),
        gcs_service=gcs,
        source_asset_repo=AsyncMock(),
    )

    # 1920x1080 -> 8K fails 400 (sub-2K), downscale fails 400, 4096x512 -> 8K passes.
    hd_b64 = _b64(_png_bytes((1920, 1080)))
    wide_b64 = _b64(_png_bytes((4096, 512), (50, 90, 200, 128), "RGBA"))
    ultra_b64 = _b64(_png_bytes((4096, 4096)))

    with (
        patch(
            "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
            new=AsyncMock(return_value=personal_ws),
        ),
        patch(
            "src.galleries.revision_lineage.resolve_revision_lineage",
            new=AsyncMock(return_value=RevisionLineage(None, None, 1, None)),
        ),
    ):
        with pytest.raises(ValueError, match="under 2K"):
            await svc.start_clean_upscale_job(
                CleanUpscaleDto(
                    workspace_id=1,
                    target_resolution="8K",
                    inline_images_base64=[hd_b64],
                ),
                user,
                MagicMock(),
            )
        with pytest.raises(ValueError, match="already at or above"):
            await svc.start_clean_upscale_job(
                CleanUpscaleDto(
                    workspace_id=1,
                    target_resolution="4K",
                    inline_images_base64=[ultra_b64],
                ),
                user,
                MagicMock(),
            )

        exec_mock = MagicMock()
        res = await svc.start_clean_upscale_job(
            CleanUpscaleDto(
                workspace_id=1,
                target_resolution="8K",
                inline_images_base64=[wide_b64],
            ),
            user,
            exec_mock,
        )
        assert len(res.items) == 1
        assert res.items[0].has_alpha is True
        exec_mock.submit.assert_called_once()

    # Worker preserves RGBA alpha on upscaled PNG output.
    out_rgba = _png_bytes((8192, 1024), (10, 20, 30, 64), "RGBA")
    worker_repo = AsyncMock()
    worker_repo.db = AsyncMock()
    fake_adapter = AsyncMock()
    fake_adapter.upscale_images = AsyncMock(
        return_value=[(out_rgba, "image/png")]
    )
    with (
        patch(
            "src.images.nb3_upscale_handlers._make_nb3_adapter",
            return_value=fake_adapter,
        ),
        patch(
            "src.images.nb3_upscale_handlers.GcsService",
            return_value=gcs,
        ),
        patch(
            "src.images.nb3_upscale_handlers.MediaRepository",
            return_value=worker_repo,
        ),
        patch(
            "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
            return_value="gs://test-bucket/t.webp",
        ),
    ):
        db_ctx = AsyncMock()
        with patch("src.images.nb3_upscale_handlers.WorkerDatabase") as wdb:
            wdb.return_value.__aenter__.return_value = MagicMock(
                return_value=db_ctx
            )
            await asyncio.to_thread(
                _process_clean_upscale_in_background,
                media_item_ids=[301],
                specs=[
                    _UpscaleInputSpec(
                        _png_bytes((4096, 512)),
                        "image/png",
                        4096,
                        512,
                        True,
                    )
                ],
                target_resolution="8K",
                workspace_id=1,
            )
    payload = worker_repo.update.call_args.args[1]
    assert payload["status"] == JobStatusEnum.COMPLETED
    assert payload["has_alpha"] is True

    # Legacy upscale_image with NB3 model maps factor via map_legacy_upscale_factor_to_tier.
    with patch(
        "src.images.nb3_upscale_handlers._make_nb3_adapter",
        return_value=AsyncMock(
            upscale_images=AsyncMock(
                return_value=[(_png_bytes((2048, 2048)), "image/png")]
            )
        ),
    ) as mk_ad:
        legacy_res = await svc.upscale_image(
            UpscaleImagenDto(
                user_image=_b64(_png_bytes((1024, 1024))),
                upscale_factor="x4",
                generation_model="gemini-nano-banana-3",
            )
        )
        assert legacy_res is not None
        assert (
            mk_ad.return_value.upscale_images.call_args.kwargs[
                "target_resolution"
            ]
            == "4K"
        )


@pytest.mark.anyio
async def test_clean_upscale_partial_failure_limits_and_controller_routes() -> (
    None
):
    # Per-item partial failure isolation + image/png MIME normalization.
    adapter = AsyncMock()
    adapter.upscale_images = AsyncMock(
        return_value=[
            (_png_bytes((128, 128)), "image/jpeg"),
            (_png_bytes((128, 128)), "image/jpeg"),
        ]
    )
    gcs = MagicMock(bucket_name="test-bucket")
    upload_calls = 0

    def _upload_side(data: bytes, name: str, mime: str) -> str:
        nonlocal upload_calls
        upload_calls += 1
        if upload_calls == 2:
            raise RuntimeError("GCS transient failure")
        return f"gs://test-bucket/{name}"

    gcs.upload_bytes_to_gcs.side_effect = _upload_side

    row_repos: dict[int, AsyncMock] = {}

    class _RowSession:
        def __init__(self, idx: int) -> None:
            self.idx = idx

        async def __aenter__(self) -> AsyncMock:
            return AsyncMock(idx=self.idx)

        async def __aexit__(self, *args) -> None:
            return None

    counter = 0

    def _db_factory():
        nonlocal counter
        counter += 1
        return _RowSession(counter)

    def _make_repo(db):
        idx = db.idx
        r = AsyncMock()
        r.db = db
        row_repos[idx] = r
        return r

    specs = [
        _UpscaleInputSpec(_png_bytes((64, 64)), "image/png", 64, 64, False),
        _UpscaleInputSpec(_png_bytes((64, 64)), "image/png", 64, 64, False),
    ]

    with (
        patch(
            "src.images.nb3_upscale_handlers._make_nb3_adapter",
            return_value=adapter,
        ),
        patch("src.images.nb3_upscale_handlers.GcsService", return_value=gcs),
        patch(
            "src.images.nb3_upscale_handlers.MediaRepository",
            side_effect=_make_repo,
        ),
        patch(
            "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
            return_value="gs://t",
        ),
        patch(
            "src.images.nb3_upscale_handlers.record_lineage_safely",
            new=AsyncMock(),
        ),
    ):
        await _execute_clean_upscale_batch(
            [402, 403],
            specs,
            "2K",
            1,
            _db_factory,
        )

    assert len(adapter.upscale_images.call_args.args[0]) == 2
    assert gcs.upload_bytes_to_gcs.call_args_list[0].args[2] == "image/png"
    row1_upd = row_repos[1].update.call_args.args[1]
    row2_upd = row_repos[2].update.call_args.args[1]
    assert row1_upd["status"] == JobStatusEnum.COMPLETED
    assert row2_upd["status"] == JobStatusEnum.FAILED
    assert row_repos[1].update.call_count == 1

    # Controller HTTP 400 on ValueError.
    editor = _user(1)
    ctrl_repo = AsyncMock()
    ctrl_repo.db = AsyncMock()
    ctrl_gcs = MagicMock(bucket_name="b")
    real_svc = ImagenService(
        iam_signer_credentials=MagicMock(
            generate_presigned_url=lambda u: f"https://signed/{u}",
            generate_presigned_url_async=AsyncMock(
                side_effect=lambda u: f"https://signed/{u}"
            ),
        ),
        media_repo=ctrl_repo,
        gemini_service=AsyncMock(),
        gcs_service=ctrl_gcs,
        source_asset_repo=AsyncMock(),
    )
    app = FastAPI()
    app.include_router(imagen_router)
    app.state.executor = MagicMock()
    app.dependency_overrides[get_current_user] = lambda: editor
    app.dependency_overrides[ImagenService] = lambda: real_svc
    client = TestClient(app)

    ws_priv = _ws(30, WorkspaceScopeEnum.PRIVATE, 1, WorkspaceRoleEnum.EDITOR)
    with (
        patch(
            "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
            new=AsyncMock(return_value=ws_priv),
        ),
        patch(
            "src.images.nb3_upscale_handlers.gw.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.nb3_upscale_handlers.gw.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(30, 30, None)),
        ),
    ):
        bad_8k = client.post(
            "/api/images/clean-upscale",
            json={
                "workspaceId": 30,
                "targetResolution": "8K",
                "inlineImagesBase64": [_b64(_png_bytes((1920, 1080)))],
            },
        )
        assert bad_8k.status_code == 400
        assert "under 2K" in bad_8k.json()["detail"]

    # start_upload_upscale_job under NB3 skips legacy 40MP limit (allows 4000x4000 x4)
    # and rejects tiny direct file_bytes uploads before locking lineage.
    ctrl_repo.create = AsyncMock(
        side_effect=lambda m: m.model_copy(update={"id": 910})
    )
    with (
        patch(
            "src.images.imagen_service.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.imagen_service.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(30, 30, None)),
        ),
        patch(
            "src.images.imagen_service.resolve_revision_lineage",
            new=AsyncMock(return_value=RevisionLineage(None, None, 1, None)),
        ) as mock_lin,
    ):
        ok_4k_up = await real_svc.start_upload_upscale_job(
            user=editor,
            executor=MagicMock(),
            workspace_id=30,
            mime_type="image/png",
            file_bytes=_png_bytes((4000, 4000)),
            upscale_factor="x4",
        )
        assert ok_4k_up.model == GenerationModelEnum.GEMINI_NANO_BANANA_3
        mock_lin.reset_mock()

        with pytest.raises(HTTPException) as exc_tiny:
            await real_svc.start_upload_upscale_job(
                user=editor,
                executor=MagicMock(),
                workspace_id=30,
                mime_type="image/png",
                file_bytes=_png_bytes((8, 8)),
                upscale_factor="x2",
            )
        assert exc_tiny.value.status_code == 400
        mock_lin.assert_not_awaited()

    # Clean upscale batch bypasses Pillow re-encode for PNG, sets exact has_alpha=False,
    # and keeps DB sessions closed during Vertex API call, PNG prep, and GCS/thumb upload.
    rgb_out = _png_bytes((256, 256), (1, 2, 3), "RGB")
    no_reencode_adapter = AsyncMock()
    active_during_upscale: list[int] = []
    active_during_prep: list[int] = []
    active_during_upload: list[int] = []
    open_cnt = 0

    class _ShortDb:
        async def __aenter__(self):
            nonlocal open_cnt
            open_cnt += 1
            return AsyncMock()

        async def __aexit__(self, *args):
            nonlocal open_cnt
            open_cnt -= 1
            return None

    async def _up(*args, **kwargs):
        active_during_upscale.append(open_cnt)
        return [(rgb_out, "image/png")]

    from src.images.nb3_upscale_handlers import _prepare_upscale_png

    def _spy_prep(raw: bytes):
        active_during_prep.append(open_cnt)
        return _prepare_upscale_png(raw)

    def _spy_upload(d, n, m):
        active_during_upload.append(open_cnt)
        return f"gs://b/{n}"

    no_reencode_adapter.upscale_images = AsyncMock(side_effect=_up)
    mock_row_repo = AsyncMock(db=AsyncMock())
    gcs.upload_bytes_to_gcs.side_effect = _spy_upload
    with (
        patch(
            "src.images.nb3_upscale_handlers._make_nb3_adapter",
            return_value=no_reencode_adapter,
        ),
        patch("src.images.nb3_upscale_handlers.GcsService", return_value=gcs),
        patch(
            "src.images.nb3_upscale_handlers.MediaRepository",
            return_value=mock_row_repo,
        ),
        patch(
            "src.images.nb3_upscale_handlers._prepare_upscale_png",
            side_effect=_spy_prep,
        ),
        patch(
            "src.images.nb3_upscale_handlers.normalize_to_png"
        ) as mock_reencode,
        patch(
            "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
            return_value="gs://t",
        ),
        patch(
            "src.images.nb3_upscale_handlers.record_lineage_safely",
            new=AsyncMock(),
        ),
    ):
        await _execute_clean_upscale_batch(
            [501],
            [
                _UpscaleInputSpec(
                    _png_bytes((64, 64)), "image/png", 64, 64, True
                )
            ],
            "2K",
            1,
            lambda: _ShortDb(),
        )
    assert active_during_upscale == [0]
    assert active_during_prep == [0]
    assert active_during_upload == [0]
    mock_reencode.assert_not_called()
    assert mock_row_repo.update.call_args.args[1]["has_alpha"] is False

    # start_clean_upscale_job rejects non-image MIME BEFORE gcs_get_bytes & enforces MAX_UPSCALE_BATCH_BYTES.
    vid_item = _media_item(item_id=61, workspace_id=1).model_copy(
        update={"mime_type": MimeTypeEnum.VIDEO_MP4}
    )
    up_svc_repo = AsyncMock(
        db=AsyncMock(), get_by_id=AsyncMock(return_value=vid_item)
    )
    up_gcs = MagicMock(bucket_name="b")
    up_svc = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=up_svc_repo,
        gemini_service=AsyncMock(),
        gcs_service=up_gcs,
        source_asset_repo=AsyncMock(),
    )
    with (
        patch(
            "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
            new=AsyncMock(
                return_value=_ws(
                    1, WorkspaceScopeEnum.PERSONAL, 1, WorkspaceRoleEnum.OWNER
                )
            ),
        ),
        patch(
            "src.images.nb3_upscale_handlers.gw.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.nb3_upscale_handlers.gw.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(1, 1, None)),
        ),
    ):
        with pytest.raises(HTTPException) as exc_mime:
            await up_svc.start_clean_upscale_job(
                CleanUpscaleDto(
                    workspace_id=1, target_resolution="2K", media_item_ids=[61]
                ),
                editor,
                MagicMock(),
            )
        assert exc_mime.value.status_code == 400
        up_gcs.download_bytes_from_gcs.assert_not_called()

        up_svc_repo.get_by_id = AsyncMock(
            return_value=_media_item(item_id=62, workspace_id=1)
        )
        up_gcs.download_bytes_from_gcs.return_value = b"0" * (
            MAX_UPSCALE_BATCH_BYTES + 1
        )
        with pytest.raises(HTTPException, match="180MB"):
            await up_svc.start_clean_upscale_job(
                CleanUpscaleDto(
                    workspace_id=1, target_resolution="2K", media_item_ids=[62]
                ),
                editor,
                MagicMock(),
            )

    # upscale_bytes_via_nb3 normalizes JPEG Vertex output back to PNG and returns "image/png".
    j_buf = io.BytesIO()
    PILImage.new("RGB", (128, 128), (9, 8, 7)).save(j_buf, format="JPEG")
    ad_jpg = AsyncMock(
        upscale_images=AsyncMock(
            return_value=[(j_buf.getvalue(), "image/jpeg")]
        )
    )
    up_b, up_m, _ = await upscale_bytes_via_nb3(
        gcs, _png_bytes((64, 64)), "image/png", "x2", adapter=ad_jpg
    )
    assert up_m == "image/png"
    assert PILImage.open(io.BytesIO(up_b)).format == "PNG"


@pytest.mark.anyio
async def test_clean_upscale_vertex_error_formatting_and_502() -> None:
    oauth_prefix = "ya" + "29."
    secret_tok = f"{oauth_prefix}nb3-upscale-secret-token-987654"
    register_redact_token(secret_tok)
    err_404 = NanoBanana3ApiError(
        404,
        "Publisher Model `projects/p/locations/global/publishers/google/models/gemini-nano-banana-3` "
        f"was not found (Bearer {secret_tok})",
    )

    # _execute_clean_upscale_batch persists formatted Vertex 404 copy on upscale failure.
    up_repo = AsyncMock()
    up_repo.db = AsyncMock()
    up_repo.update = AsyncMock(return_value=_media_item(item_id=303))

    class _UpDbCtx:
        async def __aenter__(self):
            return up_repo.db

        async def __aexit__(self, *args):
            return False

    failing_up_adapter = MagicMock(
        model_id="gemini-nano-banana-3", location="global"
    )
    failing_up_adapter.upscale_images = AsyncMock(side_effect=err_404)
    spec = _UpscaleInputSpec(
        data=_png_bytes((64, 64)),
        mime_type="image/png",
        width=64,
        height=64,
        has_alpha=False,
        source_asset_id=None,
        media_item_id=None,
        media_index=0,
    )
    with (
        patch("src.images.nb3_upscale_handlers.GcsService"),
        patch(
            "src.images.nb3_upscale_handlers._make_nb3_adapter",
            return_value=failing_up_adapter,
        ),
    ):
        await _execute_clean_upscale_batch(
            [303], [spec], "2K", 1, _UpDbCtx, check_repo=up_repo
        )
    up_fail = up_repo.update.call_args.args[1]
    assert up_fail["status"] == JobStatusEnum.FAILED
    assert (
        "Model 'gemini-nano-banana-3' is not available"
        in up_fail["error_message"]
    )
    assert secret_tok not in up_fail["error_message"]

    # ImagenService.upscale_image_for_user converts NB3 Vertex 404 into HTTP 502 with friendly detail.
    user = _user(1)
    img_svc = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=AsyncMock(),
        gemini_service=AsyncMock(),
        gcs_service=MagicMock(bucket_name="test-bucket"),
        source_asset_repo=AsyncMock(),
    )
    with patch(
        "src.images.imagen_service.upscale_bytes_via_nb3",
        new=AsyncMock(side_effect=err_404),
    ):
        with pytest.raises(HTTPException) as exc_502:
            await img_svc.upscale_image_for_user(
                UpscaleImagenDto(
                    user_image=_b64(_png_bytes((64, 64))),
                    upscale_factor="x2",
                    mime_type=MimeTypeEnum.IMAGE_PNG,
                    generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                ),
                user,
            )
    assert exc_502.value.status_code == 502
    assert (
        "Model 'gemini-nano-banana-3' is not available" in exc_502.value.detail
    )
    assert secret_tok not in exc_502.value.detail


@pytest.mark.anyio
async def test_clean_upscale_source_media_items_original_uri_and_aspect_ratio() -> (
    None
):
    from pydantic import ValidationError
    from src.common.schema.media_item_model import (
        AssetRoleEnum,
        SourceMediaItemLink,
    )
    from src.images.nb3_upscale_handlers import _deduce_aspect_ratio

    # Preset and custom aspect ratio deduction.
    assert _deduce_aspect_ratio(1024, 1024) == AspectRatioEnum.RATIO_1_1
    assert _deduce_aspect_ratio(1920, 1080) == AspectRatioEnum.RATIO_16_9
    assert _deduce_aspect_ratio(1000, 613) == AspectRatioEnum.OTHER
    assert _deduce_aspect_ratio(0, 100) == AspectRatioEnum.OTHER

    # DTO rejects non-positive media_item_id and >14 mixed items.
    with pytest.raises(ValidationError):
        CleanUpscaleDto(
            workspace_id=1,
            target_resolution="2K",
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=0,
                    media_index=0,
                    role=AssetRoleEnum.INPUT,
                )
            ],
        )
    with pytest.raises(ValidationError):
        CleanUpscaleDto(
            workspace_id=1,
            target_resolution="2K",
            media_item_ids=list(range(1, 10)),
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=i,
                    media_index=0,
                    role=AssetRoleEnum.INPUT,
                )
                for i in range(10, 16)
            ],
        )

    user = _user(1)
    personal_ws = _ws(
        1, WorkspaceScopeEnum.PERSONAL, 1, WorkspaceRoleEnum.OWNER
    )
    multi_item = _media_item(item_id=77, workspace_id=1).model_copy(
        update={
            "folder_id": 44,
            "gcs_uris": [
                "gs://test-bucket/slide0.png",
                "gs://test-bucket/slide1.png",
            ],
            "titles": ["Slide 0 Title", "Slide 1 Title"],
            "descriptions": ["Slide 0 Desc", "Slide 1 Desc"],
        }
    )
    created_rows: list[MediaItemModel] = []

    async def _create_row(item: MediaItemModel) -> MediaItemModel:
        item.id = 801 + len(created_rows)
        created_rows.append(item)
        return item

    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    media_repo.get_by_id = AsyncMock(return_value=multi_item)
    media_repo.create = AsyncMock(side_effect=_create_row)

    gcs = MagicMock(bucket_name="test-bucket")
    gcs.download_bytes_from_gcs.return_value = _png_bytes((640, 360))
    sa_repo = AsyncMock()
    svc = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=media_repo,
        gemini_service=AsyncMock(),
        gcs_service=gcs,
        source_asset_repo=sa_repo,
    )
    executor = MagicMock()

    # Unauthorized source_media_items fails closed (403) via real ensure_can_reference_inputs
    # BEFORE any GCS read.
    db_res_403 = MagicMock()
    db_res_403.all.return_value = [(999,)]
    media_repo.db.execute = AsyncMock(return_value=db_res_403)

    async def _authorize_ws(ws_id: int, _caller: UserModel) -> WorkspaceModel:
        if ws_id == 1:
            return personal_ws
        raise HTTPException(403, detail="Forbidden")

    with patch(
        "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
        new=AsyncMock(side_effect=_authorize_ws),
    ) as mock_ws_auth:
        with pytest.raises(HTTPException) as exc_403:
            await svc.start_clean_upscale_job(
                CleanUpscaleDto(
                    workspace_id=1,
                    target_resolution="2K",
                    source_media_items=[
                        SourceMediaItemLink(
                            media_item_id=78,
                            media_index=1,
                            role=AssetRoleEnum.INPUT,
                        )
                    ],
                ),
                user,
                executor,
            )
    assert exc_403.value.status_code == 403
    media_repo.db.execute.assert_awaited_once()
    mock_ws_auth.assert_awaited_once_with(999, user)
    gcs.download_bytes_from_gcs.assert_not_called()

    # Valid media_index=1 downloads slide1, slices slide1 title/description, preserves
    # original_gcs_uris, deduces 16:9, inherits folder_id=44 via parent_it, and sets
    # explicit_parent=77.
    with (
        patch(
            "src.images.nb3_upscale_handlers.gw.ensure_can_reference_inputs",
            new=AsyncMock(),
        ) as mock_auth,
        patch(
            "src.images.nb3_upscale_handlers.gw.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(1, 1, None)),
        ),
        patch(
            "src.galleries.revision_lineage.resolve_revision_lineage",
            new=AsyncMock(return_value=RevisionLineage(77, 77, 2, None)),
        ) as mock_lin,
    ):
        resp = await svc.start_clean_upscale_job(
            CleanUpscaleDto(
                workspace_id=1,
                target_resolution="2K",
                source_media_items=[
                    SourceMediaItemLink(
                        media_item_id=77,
                        media_index=1,
                        role=AssetRoleEnum.INPUT,
                    )
                ],
            ),
            user,
            executor,
        )
    assert len(resp.items) == 1
    assert mock_auth.await_args.kwargs["media_item_ids"] == [77]
    assert mock_lin.await_args.kwargs["explicit_parent_id"] == 77
    gcs.download_bytes_from_gcs.assert_called_once_with(
        "gs://test-bucket/slide1.png"
    )
    assert created_rows[0].aspect_ratio == AspectRatioEnum.RATIO_16_9
    assert created_rows[0].original_gcs_uris == ["gs://test-bucket/slide1.png"]
    assert created_rows[0].titles == ["Slide 1 Title"]
    assert created_rows[0].descriptions == ["Slide 1 Desc"]
    assert created_rows[0].folder_id == 44
    submitted_specs = executor.submit.call_args.kwargs["specs"]
    assert submitted_specs[0].media_index == 1
    assert submitted_specs[0].original_gcs_uri == "gs://test-bucket/slide1.png"

    # Cross-workspace source_media_items must NOT inherit shared workspace folder_id.
    shared_item = _media_item(item_id=79, workspace_id=55).model_copy(
        update={
            "folder_id": 88,
            "gcs_uris": ["gs://test-bucket/shared0.png"],
        }
    )
    media_repo.get_by_id = AsyncMock(return_value=shared_item)
    with (
        patch(
            "src.images.nb3_upscale_handlers.gw.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.nb3_upscale_handlers.gw.resolve_generation_context",
            new=AsyncMock(
                return_value=GenerationContext(
                    output_workspace_id=1,
                    brand_workspace_id=55,
                    resolved_folder_id=None,
                )
            ),
        ),
        patch(
            "src.galleries.revision_lineage.resolve_revision_lineage",
            new=AsyncMock(return_value=RevisionLineage(None, None, 1, None)),
        ),
    ):
        await svc.start_clean_upscale_job(
            CleanUpscaleDto(
                workspace_id=55,
                target_resolution="2K",
                source_media_items=[
                    SourceMediaItemLink(
                        media_item_id=79,
                        media_index=0,
                        role=AssetRoleEnum.INPUT,
                    )
                ],
            ),
            user,
            executor,
        )
    assert created_rows[-1].folder_id is None

    # source_asset_ids preserves original_gcs_uris on placeholder and worker update.
    sa_obj = MagicMock(
        id=91,
        gcs_uri="gs://test-bucket/source-asset.png",
        mime_type=MimeTypeEnum.IMAGE_PNG,
        titles=["Asset Title"],
        descriptions=["Asset Desc"],
        original_filename="source-asset.png",
        deleted_at=None,
    )
    sa_repo.get_by_id = AsyncMock(return_value=sa_obj)
    with (
        patch(
            "src.images.nb3_upscale_handlers.gw.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.nb3_upscale_handlers.gw.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(1, 1, None)),
        ),
        patch(
            "src.galleries.revision_lineage.resolve_revision_lineage",
            new=AsyncMock(return_value=RevisionLineage(None, None, 1, None)),
        ),
    ):
        await svc.start_clean_upscale_job(
            CleanUpscaleDto(
                workspace_id=1,
                target_resolution="2K",
                source_asset_ids=[91],
            ),
            user,
            executor,
        )
    assert created_rows[-1].original_gcs_uris == [
        "gs://test-bucket/source-asset.png"
    ]
    sa_specs = executor.submit.call_args.kwargs["specs"]
    assert sa_specs[0].original_gcs_uri == "gs://test-bucket/source-asset.png"

    # Out-of-range media_index fails closed with 400 BEFORE downloading.
    media_repo.get_by_id = AsyncMock(return_value=multi_item)
    gcs.download_bytes_from_gcs.reset_mock()
    with (
        patch(
            "src.images.nb3_upscale_handlers.gw.ensure_can_reference_inputs",
            new=AsyncMock(),
        ),
        patch(
            "src.images.nb3_upscale_handlers.gw.resolve_generation_context",
            new=AsyncMock(return_value=GenerationContext(1, 1, None)),
        ),
    ):
        with pytest.raises(HTTPException) as exc_oob:
            await svc.start_clean_upscale_job(
                CleanUpscaleDto(
                    workspace_id=1,
                    target_resolution="2K",
                    source_media_items=[
                        SourceMediaItemLink(
                            media_item_id=77,
                            media_index=5,
                            role=AssetRoleEnum.INPUT,
                        )
                    ],
                ),
                user,
                executor,
            )
    assert exc_oob.value.status_code == 400
    assert "out of range" in exc_oob.value.detail
    gcs.download_bytes_from_gcs.assert_not_called()

    # Background worker preserves original_gcs_uris on completion update.
    row_repo = AsyncMock()
    row_repo.db = AsyncMock()
    row_repo.update = AsyncMock(return_value=_media_item(item_id=801))

    class _RowDbCtx:
        async def __aenter__(self):
            return row_repo.db

        async def __aexit__(self, *args):
            return False

    ok_adapter = MagicMock(model_id="gemini-nano-banana-3", location="global")
    ok_adapter.upscale_images = AsyncMock(
        return_value=[(_png_bytes((1280, 720)), "image/png")]
    )
    with (
        patch("src.images.nb3_upscale_handlers.GcsService"),
        patch(
            "src.images.nb3_upscale_handlers._make_nb3_adapter",
            return_value=ok_adapter,
        ),
        patch(
            "src.images.nb3_upscale_handlers.upload_bytes_and_thumb",
            return_value=("gs://b/up.png", "gs://b/thumb.png"),
        ),
        patch(
            "src.images.nb3_upscale_handlers.MediaRepository",
            return_value=row_repo,
        ),
        patch(
            "src.images.nb3_upscale_handlers.record_lineage_safely",
            new=AsyncMock(),
        ),
    ):
        await _execute_clean_upscale_batch(
            [801], submitted_specs, "2K", 1, _RowDbCtx
        )
    upd_payload = row_repo.update.call_args.args[1]
    assert upd_payload["status"] == JobStatusEnum.COMPLETED
    assert upd_payload["original_gcs_uris"] == ["gs://test-bucket/slide1.png"]
    assert upd_payload["source_media_items"][0]["media_index"] == 1
