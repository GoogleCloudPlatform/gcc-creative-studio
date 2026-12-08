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

import base64
import io
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from PIL import Image as PILImage
import pytest
from sqlalchemy.dialects import postgresql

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
from src.images.dto.create_imagen_dto import CreateImagenDto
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
