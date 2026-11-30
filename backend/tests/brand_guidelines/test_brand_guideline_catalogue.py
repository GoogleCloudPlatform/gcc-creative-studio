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
"""Unit, worker-lifecycle, DTO, and controller tests for Brand Guidelines Catalogue."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.auth.auth_guard import get_current_user
from src.brand_guidelines.brand_guideline_controller import router
from src.brand_guidelines.brand_guideline_service import (
    BrandGuidelineService,
    _finalize_processed_guideline,
)
from src.brand_guidelines.dto.brand_guideline_response_dto import (
    BrandGuidelineResponseDto,
)
from src.brand_guidelines.dto.finalize_upload_dto import FinalizeUploadDto
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandGuidelineModel,
)
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.schema.media_item_model import JobStatusEnum
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.users.user_model import UserModel, UserRoleEnum
from src.videos.dto.create_veo_dto import CreateVeoDto
from src.workspaces.schema.workspace_model import (
    WorkspaceModel,
    WorkspaceRoleEnum,
    WorkspaceScopeEnum,
)


def _user(user_id: int = 2, roles=None) -> UserModel:
    return UserModel(
        id=user_id,
        email=f"u{user_id}@test.com",
        name=f"User {user_id}",
        roles=roles or [UserRoleEnum.USER],
    )


def _workspace(
    ws_id: int = 5,
    scope: WorkspaceScopeEnum = WorkspaceScopeEnum.PRIVATE,
    role: WorkspaceRoleEnum = WorkspaceRoleEnum.ADMIN,
) -> WorkspaceModel:
    return WorkspaceModel(
        id=ws_id,
        name=f"Team {ws_id}",
        owner_id=1,
        scope=scope,
        current_user_role=role,
    )


def _guideline(
    gid: int = 10,
    ws_id: int | None = 5,
    *,
    is_default: bool = False,
    status: JobStatusEnum = JobStatusEnum.COMPLETED,
) -> BrandGuidelineModel:
    return BrandGuidelineModel(
        id=gid,
        name=f"Kit {gid}",
        workspace_id=ws_id,
        is_default=is_default,
        status=status,
        source_pdf_gcs_uris=[f"gs://bucket/kit-{gid}.pdf"],
        color_palette=["#112233"],
        visual_style_summary="Clean studio minimalism",
        tone_of_voice_summary="Crisp executive voice",
    )


def _service() -> tuple[BrandGuidelineService, AsyncMock, MagicMock, MagicMock]:
    repo = AsyncMock()
    gcs = MagicMock()
    gcs.bucket_name = "bucket"
    signer = MagicMock()
    signer.generate_presigned_url.return_value = "https://signed/url.pdf"
    service = BrandGuidelineService(
        repo=repo,
        gcs_service=gcs,
        gemini_service=MagicMock(),
        workspace_repo=AsyncMock(),
        iam_signer_credentials=signer,
    )
    return service, repo, gcs, signer


@pytest.mark.anyio
async def test_upload_creates_non_default_placeholder_and_defers_default_and_replace_to_worker():
    service, repo, gcs, _ = _service()
    admin = _user(2)
    executor = MagicMock()

    old_kit = _guideline(10, ws_id=5, is_default=True)
    repo.get_by_id = AsyncMock(return_value=old_kit)
    repo.create = AsyncMock(
        side_effect=lambda m: m.model_copy(update={"id": 11})
    )

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        created = await service.start_brand_guideline_processing_job(
            name="Core Brand v2",
            workspace_id=5,
            gcs_uri="gs://bucket/brand-guidelines/5/uploads/u1/core-v2.pdf",
            original_filename="core-v2.pdf",
            current_user=admin,
            executor=executor,
            category="Core Brand",
            description="Master identity",
            tags=["core", " core ", ""],
            is_default=True,
            replace_guideline_id=10,
        )

    # Placeholder stays is_default=False while PROCESSING; old kit is untouched until COMPLETED.
    assert created.is_default is False
    assert created.category == "Core Brand"
    assert created.description == "Master identity"
    assert created.tags == ["core"]
    assert created.created_by == 2
    repo.clear_default_for_workspace.assert_not_awaited()
    repo.delete.assert_not_awaited()
    gcs.delete_blob_from_uri.assert_not_called()

    submit_kwargs = executor.submit.call_args.kwargs
    assert submit_kwargs["is_default_preference"] is True
    assert submit_kwargs["replace_guideline_id"] == 10

    # Replacing a guideline from another workspace still fails fast with 404.
    repo.get_by_id = AsyncMock(return_value=_guideline(99, ws_id=77))
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        with pytest.raises(HTTPException) as exc:
            await service.start_brand_guideline_processing_job(
                name="Foreign Replace",
                workspace_id=5,
                gcs_uri="gs://bucket/brand-guidelines/5/uploads/u2/x.pdf",
                original_filename="x.pdf",
                current_user=admin,
                executor=executor,
                replace_guideline_id=99,
            )
    assert exc.value.status_code == 404


@pytest.mark.anyio
async def test_finalize_processed_guideline_defers_default_and_deletes_replaced_kit_on_completion():
    repo = AsyncMock()
    gcs = MagicMock()
    update_data = {"status": JobStatusEnum.COMPLETED}

    # Case 1: First kit (is_default_preference=None, no replacement) -> set_default_if_none.
    await _finalize_processed_guideline(
        repo=repo,
        gcs_service=gcs,
        guideline_id=1,
        workspace_id=5,
        update_data=update_data,
        is_default_preference=None,
        replace_guideline_id=None,
    )
    repo.update.assert_awaited_once_with(1, update_data)
    repo.set_default_if_none.assert_awaited_once_with(5, 1)
    repo.set_default.assert_not_awaited()
    repo.delete.assert_not_awaited()

    # Case 2: Replacing an existing default kit with is_default_preference=None -> inherits default & deletes old kit.
    repo.reset_mock()
    gcs.reset_mock()
    old_default = _guideline(10, ws_id=5, is_default=True)
    repo.get_by_id = AsyncMock(return_value=old_default)
    await _finalize_processed_guideline(
        repo=repo,
        gcs_service=gcs,
        guideline_id=11,
        workspace_id=5,
        update_data=update_data,
        is_default_preference=None,
        replace_guideline_id=10,
    )
    repo.set_default.assert_awaited_once_with(5, 11)
    repo.delete.assert_awaited_once_with(10)
    gcs.delete_blob_from_uri.assert_called_once_with("gs://bucket/kit-10.pdf")

    # Case 3: Replacing default kit with explicit is_default_preference=False -> does NOT set default, still deletes old kit.
    repo.reset_mock()
    gcs.reset_mock()
    repo.get_by_id = AsyncMock(return_value=old_default)
    await _finalize_processed_guideline(
        repo=repo,
        gcs_service=gcs,
        guideline_id=12,
        workspace_id=5,
        update_data=update_data,
        is_default_preference=False,
        replace_guideline_id=10,
    )
    repo.set_default.assert_not_awaited()
    repo.set_default_if_none.assert_not_awaited()
    repo.delete.assert_awaited_once_with(10)


@pytest.mark.anyio
async def test_list_guidelines_for_workspace_skips_presigned_urls_and_enforces_scope():
    service, repo, _, signer = _service()
    viewer = _user(3)

    repo.query = AsyncMock(
        return_value=PaginationResponseDto[BrandGuidelineModel](
            count=2,
            page=1,
            page_size=24,
            total_pages=1,
            data=[
                _guideline(1, ws_id=5, is_default=True),
                _guideline(2, ws_id=5, is_default=False),
            ],
        )
    )

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(
            return_value=_workspace(5, role=WorkspaceRoleEnum.VIEWER)
        ),
    ):
        res = await service.list_guidelines_for_workspace(
            workspace_id=5, current_user=viewer, q="kit"
        )

    assert res.count == 2
    assert len(res.data or []) == 2
    assert res.data[0].presigned_source_pdf_urls == []
    signer.generate_presigned_url.assert_not_called()

    # Personal workspace rejected with 400.
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(
            return_value=_workspace(
                9,
                scope=WorkspaceScopeEnum.PERSONAL,
                role=WorkspaceRoleEnum.OWNER,
            )
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await service.list_guidelines_for_workspace(
                workspace_id=9, current_user=viewer
            )
    assert exc.value.status_code == 400


@pytest.mark.anyio
async def test_set_default_guideline_permissions_and_status_guards():
    service, repo, _, _ = _service()
    admin = _user(2)
    editor = _user(3)

    repo.get_by_id = AsyncMock(return_value=None)
    with pytest.raises(HTTPException) as exc_nf:
        await service.set_default_guideline(999, admin)
    assert exc_nf.value.status_code == 404

    repo.get_by_id = AsyncMock(return_value=_guideline(1, ws_id=None))
    with pytest.raises(HTTPException) as exc_global:
        await service.set_default_guideline(1, admin)
    assert exc_global.value.status_code == 400

    repo.get_by_id = AsyncMock(return_value=_guideline(2, ws_id=5))
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(
            return_value=_workspace(5, role=WorkspaceRoleEnum.EDITOR)
        ),
    ):
        with pytest.raises(HTTPException) as exc_editor:
            await service.set_default_guideline(2, editor)
    assert exc_editor.value.status_code == 403

    repo.get_by_id = AsyncMock(
        return_value=_guideline(3, ws_id=5, status=JobStatusEnum.PROCESSING)
    )
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        with pytest.raises(HTTPException) as exc_proc:
            await service.set_default_guideline(3, admin)
    assert exc_proc.value.status_code == 400

    completed = _guideline(4, ws_id=5, is_default=False)
    updated = completed.model_copy(update={"is_default": True})
    repo.get_by_id = AsyncMock(return_value=completed)
    repo.set_default = AsyncMock(return_value=updated)
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        result = await service.set_default_guideline(4, admin)
    assert result.is_default is True
    repo.set_default.assert_awaited_once_with(5, 4)


@pytest.mark.anyio
async def test_delete_default_guideline_promotes_next_remaining_kit():
    service, repo, _, _ = _service()
    admin = _user(2)

    default_kit = _guideline(10, ws_id=5, is_default=True)
    repo.get_by_id = AsyncMock(return_value=default_kit)
    repo.delete = AsyncMock()
    repo.promote_latest_default = AsyncMock()

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        await service.delete_guideline(10, admin)

    repo.delete.assert_awaited_once_with(10)
    repo.promote_latest_default.assert_awaited_once_with(5)


def test_dto_validation_for_tags_and_contradictory_brand_guideline_flags():
    # Per-tag max length enforced on FinalizeUploadDto.
    with pytest.raises(ValidationError):
        FinalizeUploadDto(
            name="Valid Name",
            workspace_id=5,
            gcs_uri="gs://b/file.pdf",
            original_filename="file.pdf",
            tags=["x" * 51],
        )

    # brand_guideline_id with use_brand_guidelines=False rejected on both Imagen & Veo DTOs.
    with pytest.raises(ValidationError):
        CreateImagenDto(
            prompt="hello",
            generation_model="gemini-3.1-flash-image",
            workspace_id=1,
            use_brand_guidelines=False,
            brand_guideline_id=42,
        )

    with pytest.raises(ValidationError):
        CreateVeoDto(
            prompt="hello",
            generation_model="veo-3.1-generate-001",
            workspace_id=1,
            use_brand_guidelines=False,
            brand_guideline_id=42,
        )


def test_brand_guideline_controller_catalogue_and_set_default_routes():
    app = FastAPI()
    app.include_router(router)
    app.state.executor = MagicMock()

    mock_service = AsyncMock()
    kit_dto = BrandGuidelineResponseDto(
        **_guideline(42, ws_id=5, is_default=True).model_dump(),
        presigned_source_pdf_urls=[],
    )
    mock_service.list_guidelines_for_workspace.return_value = (
        PaginationResponseDto[BrandGuidelineResponseDto](
            data=[kit_dto],
            count=1,
            page=1,
            page_size=24,
            total_pages=1,
        )
    )
    mock_service.set_default_guideline.return_value = kit_dto

    caller = _user(2)
    app.dependency_overrides[get_current_user] = lambda: caller
    app.dependency_overrides[BrandGuidelineService] = lambda: mock_service

    client = TestClient(app)

    cat_res = client.get(
        "/api/brand-guidelines/workspace/5/catalogue?q=kit&category=Core&status=completed&limit=10&offset=0"
    )
    assert cat_res.status_code == 200
    body = cat_res.json()
    assert body["count"] == 1
    assert body["data"][0]["id"] == 42
    mock_service.list_guidelines_for_workspace.assert_awaited_once_with(
        workspace_id=5,
        current_user=caller,
        q="kit",
        category="Core",
        status_filter=JobStatusEnum.COMPLETED,
        limit=10,
        offset=0,
    )

    def_res = client.post("/api/brand-guidelines/42/set-default")
    assert def_res.status_code == 200
    assert def_res.json()["isDefault"] is True
    mock_service.set_default_guideline.assert_awaited_once_with(
        guideline_id=42, current_user=caller
    )


@pytest.mark.anyio
async def test_finalize_and_failure_handlers_strip_nul_bytes_and_rollback():
    import logging

    from src.brand_guidelines.brand_guideline_service import (
        _mark_guideline_failed,
    )

    repo = AsyncMock()
    gcs = MagicMock()
    repo.update = AsyncMock()
    repo.set_default_if_none = AsyncMock()

    await _finalize_processed_guideline(
        repo=repo,
        gcs_service=gcs,
        guideline_id=3,
        workspace_id=1,
        update_data={
            "status": JobStatusEnum.COMPLETED,
            "guideline_text": "IKEA\x00 Brand\x00 OCR",
            "tone_of_voice_summary": "Witty\x00 neighbor",
            "visual_style_summary": "Clean\x00 Swedish design",
            "color_palette": ["#0058A3\x00", "#FFDB00"],
        },
        is_default_preference=None,
    )

    repo.update.assert_awaited_once_with(
        3,
        {
            "status": JobStatusEnum.COMPLETED,
            "guideline_text": "IKEA Brand OCR",
            "tone_of_voice_summary": "Witty neighbor",
            "visual_style_summary": "Clean Swedish design",
            "color_palette": ["#0058A3", "#FFDB00"],
        },
    )

    # On failure, worker rolls back the broken session before marking FAILED and strips NUL bytes
    call_order: list[str] = []
    db = MagicMock()

    async def _rollback():
        call_order.append("rollback")

    async def _update(gid, data):
        call_order.append(f"update:{gid}:{data['status'].value}")
        assert "\x00" not in data["error_message"]

    db.rollback = AsyncMock(side_effect=_rollback)
    repo.update = AsyncMock(side_effect=_update)

    await _mark_guideline_failed(
        repo=repo,
        db=db,
        guideline_id=3,
        error=RuntimeError("bad byte \x00 in SQL"),
        worker_logger=logging.getLogger("test"),
    )

    assert call_order == ["rollback", "update:3:failed"]
