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
"""Behavioral tests for NB3 gallery filtering, folder moves, and workflows."""

# pylint: disable=protected-access

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from httpx import Response
from PIL import Image as PILImage
from pydantic import ValidationError
import pytest
from sqlalchemy.dialects import postgresql

from src.common.base_dto import GenerationModelEnum
from src.folders.repository.folder_repository import FolderRepository
from src.folders.schema.folder_model import Folder
from src.galleries.dto.gallery_search_dto import GallerySearchDto
from src.galleries.repository.unified_gallery_repository import (
    UnifiedGalleryRepository,
)
from src.images.dto.clean_upscale_dto import CleanUpscaleDto
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.workflows.run_step_entries import _normalize_outputs
from src.workflows.schema.workflow_model import (
    ImageInputs,
    ImageSettings,
    NodeTypes,
    ReferenceMediaOrAsset,
    SourceMediaItemLink,
)
from src.workflows_executor.dto.workflows_executor_dto import ImageStepRequest
from src.workflows_executor.step_errors import StepError
from src.workflows_executor.workflows_executor_service import (
    MAX_INLINE_IMAGE_BYTES,
    WorkflowsExecutorService,
)


def _png_bytes(width: int = 160, height: int = 90) -> bytes:
    buf = io.BytesIO()
    PILImage.new("RGB", (width, height), color="teal").save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. NB3 Gallery Search Alias Filter & Cross-Workspace Folder Moves
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_gallery_nb3_alias_filter():
    # DTO normalizes whitespace/case -> GEMINI_NANO_BANANA_3 and repo filters IN aliases.
    dto = GallerySearchDto(workspace_id=10, model="  GEMINI-NANO-BANANA-3  ")
    assert dto.model == GenerationModelEnum.GEMINI_NANO_BANANA_3

    repo = UnifiedGalleryRepository(db=AsyncMock())
    keys_stmt = repo._build_filtered_keys_subquery(dto)
    compiled = str(
        keys_stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "gemini-nano-banana-3" in compiled


@pytest.mark.anyio
async def test_cross_workspace_folder_moves_clear_batch_id():
    """Cross-workspace folder moves clear batch_id; same-workspace moves preserve it."""
    for target_ws_id, expect_clear in ((20, True), (10, False)):
        f_db = AsyncMock()
        f_db.execute = AsyncMock(
            return_value=SimpleNamespace(
                rowcount=1, scalars=lambda: SimpleNamespace(all=lambda: [])
            )
        )
        f_repo = FolderRepository(db=f_db)
        root_folder = Folder(id=1, name="Src", workspace_id=10, user_id=10)
        f_repo.get_folder_by_id = AsyncMock(return_value=root_folder)
        f_repo.get_descendant_ids = AsyncMock(return_value=[1])
        f_repo.get_existing_folder_names = AsyncMock(return_value=[])
        await f_repo.move_folder_to_workspace(
            folder_id=1, target_workspace_id=target_ws_id, commit=False
        )
        update_sqls = [
            str(c.args[0].compile(dialect=postgresql.dialect()))
            for c in f_db.execute.call_args_list
            if "UPDATE media_items"
            in str(c.args[0].compile(dialect=postgresql.dialect()))
        ]
        assert len(update_sqls) == 1
        assert ("batch_id" in update_sqls[0]) is expect_clear

    # FolderRepository.merge_folders (is_copy=False): cross-ws clears direct + child subtree.
    for target_ws_id, expect_clear in ((20, True), (10, False)):
        m_db = AsyncMock()
        src_folder = Folder(id=1, name="A", workspace_id=10, user_id=10)
        dst_folder = Folder(
            id=2, name="A", workspace_id=target_ws_id, user_id=10
        )
        child_folder = Folder(
            id=3, name="Sub", workspace_id=10, parent_id=1, user_id=10
        )
        media_item = SimpleNamespace(id=50)
        exec_returns = [
            SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: [media_item])
            ),
            SimpleNamespace(rowcount=1),  # update(MediaItem)
            SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [])),
            SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: [child_folder])
            ),
            SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [])),
            SimpleNamespace(rowcount=1),
            SimpleNamespace(rowcount=1),
            SimpleNamespace(rowcount=1),
        ]
        m_db.execute = AsyncMock(side_effect=exec_returns)
        m_repo = FolderRepository(db=m_db)
        m_repo.get_folder_by_id = AsyncMock(
            side_effect=lambda fid: src_folder if fid == 1 else dst_folder
        )
        m_repo.get_descendant_ids = AsyncMock(return_value=[3])
        await m_repo.merge_folders(
            source_folder_id=1,
            target_folder_id=2,
            target_workspace_id=target_ws_id,
            is_copy=False,
            commit=False,
        )
        media_updates = [
            str(c.args[0].compile(dialect=postgresql.dialect()))
            for c in m_db.execute.call_args_list
            if "UPDATE media_items"
            in str(c.args[0].compile(dialect=postgresql.dialect()))
        ]
        assert len(media_updates) == (2 if expect_clear else 1)
        for sql in media_updates:
            assert ("batch_id" in sql) is expect_clear


# ---------------------------------------------------------------------------
# 2. Workflows NB3 Parity & Relative Legacy Upscale Mapping
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_workflow_nb3_parity_and_relative_legacy_upscale():
    with (
        patch(
            "src.workflows_executor.workflows_executor_service.RestClient"
        ) as mock_rc_cls,
        patch(
            "src.workflows_executor.workflows_executor_service.GenAIModelSetup.init"
        ),
    ):
        mock_rc = AsyncMock()
        mock_rc_cls.return_value = mock_rc
        exec_svc = WorkflowsExecutorService()

    default_cfg = ImageSettings()
    assert default_cfg.resolution == "1K"
    assert default_cfg.upscale_factor == "x2"

    # Case 1: NB3 edit with transparency, PNG format, thinking level, and grounding toggles.
    edit_req = ImageStepRequest(
        workspace_id=1,
        inputs=ImageInputs(
            prompt="Edit banner",
            input_images=[10],
        ),
        config=ImageSettings(
            mode="edit_image",
            model="  GEMINI-NANO-BANANA-3  ",
            resolution="4K",
            background="transparent",
            output_format="image/PNG",
            thinking_level="high",
            ultra_high_reference_detail=True,
            google_search=True,
            image_search=True,
            url_context=True,
        ),
    )
    mock_rc.post.return_value = Response(200, json={"id": 901})
    with patch.object(
        exec_svc, "_poll_job_status", AsyncMock(return_value=True)
    ):
        edit_out = await exec_svc.execute_image(edit_req)
    assert edit_out == {"generated_image": 901}
    sent_edit = mock_rc.post.call_args.kwargs["json"]
    CreateImagenDto.model_validate(sent_edit)
    assert sent_edit["generation_model"] == "gemini-nano-banana-3"
    assert sent_edit["resolution"] == "4K"
    assert sent_edit["background"] == "TRANSPARENT"
    assert sent_edit["output_format"] == "image/png"
    assert sent_edit["thinking_level"] == "HIGH"
    assert sent_edit["ultra_high_reference_detail"] is True
    assert sent_edit["google_search"] is True
    assert sent_edit["image_search"] is True
    assert sent_edit["url_context"] is True

    # Case 2: Case-insensitive PNG output format + MEDIUM thinking level on 2K generation.
    mock_rc.post.reset_mock()
    gen_req = ImageStepRequest(
        workspace_id=1,
        inputs=ImageInputs(prompt="Editorial product shot"),
        config=ImageSettings(
            mode="generate_image",
            model="gemini-nano-banana-3",
            resolution="2K",
            thinking_level="medium",
            output_format="png",
        ),
    )
    with patch.object(
        exec_svc, "_poll_job_status", AsyncMock(return_value=True)
    ):
        await exec_svc.execute_image(gen_req)
    sent_gen = mock_rc.post.call_args.kwargs["json"]
    CreateImagenDto.model_validate(sent_gen)
    assert sent_gen["thinking_level"] == "MEDIUM"
    assert sent_gen["resolution"] == "2K"
    assert sent_gen["output_format"] == "image/png"

    # Case 3: Native 8K generation + JPEG format.
    mock_rc.post.reset_mock()
    hd_req = ImageStepRequest(
        workspace_id=1,
        inputs=ImageInputs(prompt="8K studio render"),
        config=ImageSettings(
            mode="generate_image",
            model="gemini-nano-banana-3",
            resolution="8K",
            output_format="jpeg",
        ),
    )
    with patch.object(
        exec_svc, "_poll_job_status", AsyncMock(return_value=True)
    ):
        await exec_svc.execute_image(hd_req)
    sent_8k = mock_rc.post.call_args.kwargs["json"]
    CreateImagenDto.model_validate(sent_8k)
    assert sent_8k["resolution"] == "8K"
    assert sent_8k["output_format"] == "image/jpeg"

    # Case 4 & 5: Legacy upscale_factor maps to NB3 tiers relative to input dims.
    mock_rc.post.reset_mock()
    mock_rc.post.return_value = Response(
        200, json={"batch_id": "up-1", "items": [{"id": 902}]}
    )
    mock_rc.get.side_effect = [
        Response(
            200,
            json={
                "id": 55,
                "mimeType": "image/png",
                "presignedUrls": ["https://signed.example/in.png"],
            },
        ),
        Response(200, content=_png_bytes(1400, 900)),
        Response(
            200,
            json={
                "id": 55,
                "mimeType": "image/png",
                "presignedUrls": ["https://signed.example/in.png"],
            },
        ),
        Response(200, content=_png_bytes(2560, 1440)),
    ]
    fake_guard = AsyncMock()
    fake_guard.begin = AsyncMock(return_value=None)

    async def _run_job(create_fn, _poll_fn):
        return await create_fn()

    fake_guard.run_job = AsyncMock(side_effect=_run_job)
    fake_guard.complete = AsyncMock()
    legacy_up_req = ImageStepRequest(
        workspace_id=1,
        inputs=ImageInputs(
            input_image=ReferenceMediaOrAsset(
                previewUrl="",
                sourceMediaItem=SourceMediaItemLink(
                    mediaItemId=55, mediaIndex=0, role="input"
                ),
            )
        ),
        config=ImageSettings(mode="upscale_image", upscale_factor="x4"),
    )
    up_out = await exec_svc.execute_image(legacy_up_req, guard=fake_guard)
    assert up_out == {
        "generated_image": 902,
        "legacy_upscale_migrated": True,
        "resolved_upscale_tier": "4K",
    }
    assert mock_rc.post.call_args.args[0].endswith("/api/images/clean-upscale")
    sent_up1 = mock_rc.post.call_args.kwargs["json"]
    CleanUpscaleDto.model_validate(sent_up1)
    assert sent_up1["target_resolution"] == "4K"
    recorded_inputs = fake_guard.complete.call_args.kwargs["step_inputs"]
    assert recorded_inputs["legacy_upscale_migrated"] is True
    assert recorded_inputs["resolved_upscale_tier"] == "4K"

    # Larger input (2560x1440) with x4 maps directly to 8K tier.
    up_out_8k = await exec_svc.execute_image(legacy_up_req, guard=fake_guard)
    assert up_out_8k["resolved_upscale_tier"] == "8K"
    CleanUpscaleDto.model_validate(mock_rc.post.call_args.kwargs["json"])

    # Case 6: Explicit upscale_resolution routes directly without migration
    # metadata or redundant HTTP byte downloads (GCS fetch + bounds checks
    # are owned by /api/images/clean-upscale).
    mock_rc.post.reset_mock()
    mock_rc.get.reset_mock()
    mock_rc.get.side_effect = None
    explicit_up_req = ImageStepRequest(
        workspace_id=1,
        inputs=ImageInputs(input_image=55),
        config=ImageSettings(mode="upscale_image", upscale_resolution="4K"),
    )
    with patch.object(
        exec_svc, "_poll_job_status", AsyncMock(return_value=True)
    ):
        explicit_out = await exec_svc.execute_image(explicit_up_req)
    assert explicit_out == {"generated_image": 902}
    mock_rc.get.assert_not_called()
    sent_exp = mock_rc.post.call_args.kwargs["json"]
    CleanUpscaleDto.model_validate(sent_exp)
    assert sent_exp["target_resolution"] == "4K"
    assert sent_exp["media_item_ids"] == [55]

    # Case 6b: Explicit upscale_resolution with source_asset_id also skips
    # HTTP byte downloads and forwards source_asset_ids directly.
    mock_rc.post.reset_mock()
    mock_rc.get.reset_mock()
    explicit_asset_req = ImageStepRequest(
        workspace_id=1,
        inputs=ImageInputs(
            input_image=ReferenceMediaOrAsset(previewUrl="", sourceAssetId=77)
        ),
        config=ImageSettings(mode="upscale_image", upscale_resolution="8K"),
    )
    with patch.object(
        exec_svc, "_poll_job_status", AsyncMock(return_value=True)
    ):
        explicit_asset_out = await exec_svc.execute_image(explicit_asset_req)
    assert explicit_asset_out == {"generated_image": 902}
    mock_rc.get.assert_not_called()
    sent_exp_asset = mock_rc.post.call_args.kwargs["json"]
    CleanUpscaleDto.model_validate(sent_exp_asset)
    assert sent_exp_asset["target_resolution"] == "8K"
    assert sent_exp_asset["source_asset_ids"] == [77]


# ---------------------------------------------------------------------------
# 3. Workflow Executor Safety & Edge-Case Regression Coverage
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_workflow_executor_safety_guards_and_edge_cases(caplog):
    fake_step = SimpleNamespace(type=NodeTypes.IMAGE)
    norm_out = _normalize_outputs(
        fake_step,
        {
            "generated_image": 99,
            "legacy_upscale_migrated": True,
            "resolved_upscale_tier": "4K",
        },
    )
    assert norm_out == {
        "generated_image": 99,
        "legacy_upscale_migrated": True,
        "resolved_upscale_tier": "4K",
    }

    # ImageSettings output_format case-insensitivity and parked-field rejection.
    assert ImageSettings(output_format="png").output_format == "PNG"
    assert ImageSettings(output_format="jpg").output_format == "JPEG"
    assert ImageSettings(output_format="IMAGE/PNG").output_format == "image/png"
    assert ImageSettings(output_format="auto").output_format == "AUTO"
    assert ImageSettings(google_search=True).google_search is True
    with pytest.raises(ValidationError):
        ImageSettings(thinking_level="XHIGH")
    with pytest.raises(ValidationError):
        ImageSettings(layered_svg=True)
    with pytest.raises(ValidationError):
        ImageSettings(custom_width=1024)

    # Real streaming client enforces 50 MiB limit without reading unbounded body.
    def _huge_stream(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-length": str(MAX_INLINE_IMAGE_BYTES + 1)},
            content=b"0",
        )

    stream_rc = httpx.AsyncClient(transport=httpx.MockTransport(_huge_stream))
    try:
        with patch(
            "src.workflows_executor.workflows_executor_service.GenAIModelSetup.init"
        ):
            stream_svc = WorkflowsExecutorService()
            stream_svc.rest_client = stream_rc
            with pytest.raises(StepError) as oversize_dl:
                await stream_svc._download_url_bytes(
                    "https://signed.example/huge.png", "download"
                )
            assert "50 MiB" in oversize_dl.value.detail
    finally:
        await stream_rc.aclose()

    with (
        patch(
            "src.workflows_executor.workflows_executor_service.RestClient"
        ) as mock_rc_cls,
        patch(
            "src.workflows_executor.workflows_executor_service.GenAIModelSetup.init"
        ),
    ):
        mock_rc = AsyncMock()
        mock_rc_cls.return_value = mock_rc
        exec_svc = WorkflowsExecutorService()

    # Non-image MIME rejected before HTTP download.
    mock_rc.get.side_effect = [
        Response(
            200,
            json={
                "id": 77,
                "mimeType": "video/mp4",
                "presignedUrls": ["https://signed.example/v.mp4"],
            },
        )
    ]
    with pytest.raises(StepError) as bad_media_err:
        await exec_svc._resolve_upscale_source(
            media_item_id=77, source_asset_id=None
        )
    assert "non-image MIME" in bad_media_err.value.detail
    assert mock_rc.get.call_count == 1

    # Logger redacts inline base64 strings; STEP_IN_PROGRESS skips downloads.
    mock_rc.get.reset_mock()
    mock_rc.get.side_effect = [
        Response(
            200,
            json={
                "id": 88,
                "mimeType": "image/png",
                "presignedUrls": [
                    "https://signed.example/0.png",
                    "https://signed.example/1.png",
                ],
            },
        ),
        Response(200, content=_png_bytes(512, 512)),
    ]
    mock_rc.post.return_value = Response(
        200, json={"batch_id": "up-red", "items": [{"id": 910}]}
    )
    inline_ref = ReferenceMediaOrAsset(
        previewUrl="",
        sourceMediaItem=SourceMediaItemLink(
            mediaItemId=88, mediaIndex=1, role="input"
        ),
    )
    with (
        caplog.at_level("INFO"),
        patch.object(
            exec_svc, "_poll_job_status", AsyncMock(return_value=True)
        ),
    ):
        await exec_svc._upscale_image(
            workspace_id=1,
            input_image=inline_ref,
            upscale_resolution="4K",
        )
    assert "<redacted:" in caplog.text
    assert "iVBORw0KGgo" not in caplog.text

    mock_rc.get.reset_mock()
    mock_rc.post.reset_mock()
    resume_guard = AsyncMock()

    async def _skip_create(_create_fn, _poll_fn):
        return 910

    resume_guard.run_job = AsyncMock(side_effect=_skip_create)
    resumed_id = await exec_svc._upscale_image(
        workspace_id=1,
        input_image=inline_ref,
        upscale_resolution="4K",
        guard=resume_guard,
    )
    assert resumed_id == 910
    mock_rc.get.assert_not_called()

    # Already-8K rejected upfront when the executor inspects bytes (legacy
    # factor mapping or inline media_index > 0); out-of-range index rejected.
    mock_rc.get.side_effect = [
        Response(
            200,
            json={
                "id": 55,
                "mimeType": "image/png",
                "presignedUrls": ["https://signed.example/8k.png"],
            },
        ),
        Response(200, content=_png_bytes(8192, 8192)),
    ]
    with pytest.raises(StepError) as already_8k:
        await exec_svc._upscale_image(
            workspace_id=1, input_image=55, upscale_factor="x2"
        )
    assert "already" in already_8k.value.detail
    mock_rc.post.assert_not_called()

    mock_rc.get.side_effect = [
        Response(
            200,
            json={
                "id": 55,
                "mimeType": "image/png",
                "presignedUrls": [
                    "https://signed.example/0.png",
                    "https://signed.example/8k.png",
                ],
            },
        ),
        Response(200, content=_png_bytes(8192, 8192)),
    ]
    inline_8k_ref = ReferenceMediaOrAsset(
        previewUrl="",
        sourceMediaItem=SourceMediaItemLink(
            mediaItemId=55, mediaIndex=1, role="input"
        ),
    )
    with pytest.raises(StepError) as already_8k_inline:
        await exec_svc._upscale_image(
            workspace_id=1, input_image=inline_8k_ref, upscale_resolution="8K"
        )
    assert "already" in already_8k_inline.value.detail
    mock_rc.post.assert_not_called()

    mock_rc.get.side_effect = None
    mock_rc.get.return_value = Response(
        200,
        json={
            "id": 55,
            "mimeType": "image/png",
            "presignedUrls": ["https://signed.example/0.png"],
        },
    )
    bad_idx_ref = ReferenceMediaOrAsset(
        previewUrl="",
        sourceMediaItem=SourceMediaItemLink(
            mediaItemId=55, mediaIndex=2, role="input"
        ),
    )
    with pytest.raises(StepError) as oob_err:
        await exec_svc._upscale_image(
            workspace_id=1, input_image=bad_idx_ref, upscale_resolution="4K"
        )
    assert "out of range" in oob_err.value.detail

    # Negative media_index fails closed even on explicit-resolution fast path.
    mock_rc.post.reset_mock()
    mock_rc.get.reset_mock()
    neg_idx_ref = ReferenceMediaOrAsset(
        previewUrl="",
        sourceMediaItem=SourceMediaItemLink(
            mediaItemId=55, mediaIndex=-1, role="input"
        ),
    )
    with pytest.raises(StepError) as neg_err:
        await exec_svc._upscale_image(
            workspace_id=1, input_image=neg_idx_ref, upscale_resolution="4K"
        )
    assert "out of range" in neg_err.value.detail
    mock_rc.get.assert_not_called()
    mock_rc.post.assert_not_called()

    # media_index > 0 uses inline_images_base64 + parent_media_item_id; mixed
    # [media, asset] ignores asset_id and sends a single media_item_id.
    mock_rc.get.side_effect = [
        Response(
            200,
            json={
                "id": 55,
                "mimeType": "image/png",
                "presignedUrls": [
                    "https://signed.example/0.png",
                    "https://signed.example/1.png",
                ],
            },
        ),
        Response(200, content=_png_bytes(1024, 1024)),
    ]
    mock_rc.post.return_value = Response(
        200, json={"batch_id": "up-idx", "items": [{"id": 915}]}
    )
    idx_ref = ReferenceMediaOrAsset(
        previewUrl="",
        sourceMediaItem=SourceMediaItemLink(
            mediaItemId=55, mediaIndex=1, role="input"
        ),
    )
    with patch.object(
        exec_svc, "_poll_job_status", AsyncMock(return_value=True)
    ):
        out_idx = await exec_svc._upscale_image(
            workspace_id=1, input_image=idx_ref, upscale_resolution="4K"
        )
    assert out_idx == 915
    sent_idx_body = mock_rc.post.call_args.kwargs["json"]
    CleanUpscaleDto.model_validate(sent_idx_body)
    assert sent_idx_body["parent_media_item_id"] == 55
    assert len(sent_idx_body["inline_images_base64"]) == 1
    assert "media_item_ids" not in sent_idx_body

    mock_rc.get.reset_mock()
    mock_rc.get.side_effect = None
    with patch.object(
        exec_svc, "_poll_job_status", AsyncMock(return_value=True)
    ):
        await exec_svc._upscale_image(
            workspace_id=1,
            input_image=[
                ReferenceMediaOrAsset(
                    previewUrl="",
                    sourceMediaItem=SourceMediaItemLink(
                        mediaItemId=55, mediaIndex=0, role="input"
                    ),
                ),
                ReferenceMediaOrAsset(previewUrl="", sourceAssetId=99),
            ],
            upscale_resolution="4K",
        )
    mock_rc.get.assert_not_called()
    sent_mixed = mock_rc.post.call_args.kwargs["json"]
    CleanUpscaleDto.model_validate(sent_mixed)
    assert sent_mixed["media_item_ids"] == [55]
    assert "source_asset_ids" not in sent_mixed
