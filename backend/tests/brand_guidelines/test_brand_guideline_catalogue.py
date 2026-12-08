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


def test_manual_and_update_brand_guideline_dto_validation():
    from src.brand_guidelines.dto.brand_guideline_editor_dto import (
        CreateManualBrandGuidelineDto,
        UpdateBrandGuidelineDto,
    )

    manual = CreateManualBrandGuidelineDto(
        workspace_id=5,
        name="  Summer Kit  ",
        description="  Launch palette  ",
        category="  Campaign ",
        tags=["  summer ", "summer", ""],
        color_palette=["#abc", "#112233", "#AABBCC"],
        visual_style_summary="  Bright sunlight  ",
    )
    assert manual.name == "Summer Kit"
    assert manual.description == "Launch palette"
    assert manual.category == "Campaign"
    assert manual.tags == ["summer"]
    assert manual.color_palette == ["#AABBCC", "#112233"]
    assert manual.visual_style_summary == "Bright sunlight"
    assert manual.tone_of_voice_summary is None

    # Rejects invalid hex color
    with pytest.raises(ValidationError, match="Invalid hex color"):
        CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Bad Colors",
            color_palette=["not-a-color"],
            visual_style_summary="Clean.",
        )

    # Rejects manual kit with neither visual nor tone summary
    with pytest.raises(ValidationError, match="Provide at least"):
        CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Blank Kit",
            color_palette=["#FFFFFF"],
        )

    # Rejects empty PATCH payload and null non-nullable fields
    with pytest.raises(ValidationError, match="At least one field"):
        UpdateBrandGuidelineDto()

    with pytest.raises(ValidationError, match="name cannot be null"):
        UpdateBrandGuidelineDto(name=None)

    with pytest.raises(ValidationError, match="color_palette cannot be null"):
        UpdateBrandGuidelineDto(color_palette=None)

    patch_dto = UpdateBrandGuidelineDto(
        name="  Renamed  ",
        description="   ",
        color_palette=["#0f0"],
    )
    assert patch_dto.name == "Renamed"
    assert patch_dto.description is None
    assert patch_dto.color_palette == ["#00FF00"]
    assert patch_dto.model_fields_set == {
        "name",
        "description",
        "color_palette",
    }


@pytest.mark.anyio
async def test_create_manual_guideline_service_auth_and_default_promotion():
    from src.brand_guidelines.dto.brand_guideline_editor_dto import (
        CreateManualBrandGuidelineDto,
    )

    service, repo, _, _ = _service()
    admin = _user(2)
    editor = _user(3)

    dto = CreateManualBrandGuidelineDto(
        workspace_id=5,
        name="Manual Core",
        color_palette=["#1A73E8"],
        visual_style_summary="Bold geometric studio lighting.",
        is_default=True,
    )

    # Non-manager rejected with 403
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(
            return_value=_workspace(5, role=WorkspaceRoleEnum.EDITOR)
        ),
    ):
        with pytest.raises(HTTPException) as exc_editor:
            await service.create_manual_guideline(dto, editor)
    assert exc_editor.value.status_code == 403

    # Personal workspace rejected with 400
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
        with pytest.raises(HTTPException) as exc_personal:
            await service.create_manual_guideline(
                dto.model_copy(update={"workspace_id": 9}), admin
            )
    assert exc_personal.value.status_code == 400

    # Global manual kit requires system admin
    global_dto = dto.model_copy(update={"workspace_id": None})
    with pytest.raises(HTTPException) as exc_global:
        await service.create_manual_guideline(global_dto, admin)
    assert exc_global.value.status_code == 403

    # Manager succeeds: created immediately as COMPLETED, promoted atomically via set_default
    created_model = _guideline(
        88,
        ws_id=5,
        is_default=False,
        status=JobStatusEnum.COMPLETED,
    ).model_copy(
        update={
            "name": "Manual Core",
            "source_pdf_gcs_uris": [],
            "color_palette": ["#1A73E8"],
        }
    )
    promoted_model = created_model.model_copy(update={"is_default": True})
    repo.create = AsyncMock(return_value=created_model)
    repo.set_default = AsyncMock(return_value=promoted_model)
    repo.set_default_if_none = AsyncMock()

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        result = await service.create_manual_guideline(dto, admin)

    assert result.id == 88
    assert result.status == JobStatusEnum.COMPLETED
    assert result.source_pdf_gcs_uris == []
    assert result.is_default is True
    repo.set_default.assert_awaited_once_with(5, 88)
    repo.set_default_if_none.assert_not_called()

    # When is_default is omitted (None), falls back to set_default_if_none
    auto_dto = dto.model_copy(update={"is_default": None})
    repo.set_default.reset_mock()
    repo.set_default_if_none = AsyncMock(return_value=promoted_model)
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        await service.create_manual_guideline(auto_dto, admin)
    repo.set_default.assert_not_called()
    repo.set_default_if_none.assert_awaited_once_with(5, 88)


@pytest.mark.anyio
async def test_update_guideline_service_guards_and_partial_patch():
    from src.brand_guidelines.dto.brand_guideline_editor_dto import (
        UpdateBrandGuidelineDto,
    )

    service, repo, _, signer = _service()
    admin = _user(2)
    editor = _user(3)

    # Not found -> 404
    repo.get_by_id = AsyncMock(return_value=None)
    with pytest.raises(HTTPException) as exc_404:
        await service.update_guideline(
            999, UpdateBrandGuidelineDto(name="New Name"), admin
        )
    assert exc_404.value.status_code == 404

    # Non-completed kit cannot be edited -> 400
    processing = _guideline(12, ws_id=5, status=JobStatusEnum.PROCESSING)
    repo.get_by_id = AsyncMock(return_value=processing)
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        with pytest.raises(HTTPException) as exc_proc:
            await service.update_guideline(
                12, UpdateBrandGuidelineDto(name="New Name"), admin
            )
    assert exc_proc.value.status_code == 400

    # Non-manager rejected -> 403
    completed = _guideline(15, ws_id=5).model_copy(
        update={
            "visual_style_summary": "Original visual",
            "tone_of_voice_summary": "Original tone",
            "source_pdf_gcs_uris": ["gs://bucket/original.pdf"],
        }
    )
    repo.get_by_id = AsyncMock(return_value=completed)
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(
            return_value=_workspace(5, role=WorkspaceRoleEnum.EDITOR)
        ),
    ):
        with pytest.raises(HTTPException) as exc_403:
            await service.update_guideline(
                15, UpdateBrandGuidelineDto(name="Blocked"), editor
            )
    assert exc_403.value.status_code == 403

    # Clearing both summaries rejected -> 400
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        with pytest.raises(HTTPException) as exc_empty:
            await service.update_guideline(
                15,
                UpdateBrandGuidelineDto(
                    visual_style_summary="",
                    tone_of_voice_summary="",
                ),
                admin,
            )
    assert exc_empty.value.status_code == 400

    # Partial PATCH updates only provided fields and preserves PDF presigned URLs
    updated_kit = completed.model_copy(
        update={"name": "Refined Brand", "color_palette": ["#112233"]}
    )
    repo.update = AsyncMock(return_value=updated_kit)
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=_workspace(5, role=WorkspaceRoleEnum.ADMIN)),
    ):
        result = await service.update_guideline(
            15,
            UpdateBrandGuidelineDto(
                name="Refined Brand",
                color_palette=["#123"],
            ),
            admin,
        )

    repo.update.assert_awaited_once_with(
        15,
        {"name": "Refined Brand", "color_palette": ["#112233"]},
    )
    assert result.name == "Refined Brand"
    assert result.presigned_source_pdf_urls == ["https://signed/url.pdf"]
    signer.generate_presigned_url.assert_called_once_with(
        "gs://bucket/original.pdf"
    )


def test_brand_guideline_controller_manual_and_patch_routes():
    app = FastAPI()
    app.include_router(router)
    app.state.executor = MagicMock()

    mock_service = AsyncMock()
    created_dto = BrandGuidelineResponseDto(
        **_guideline(55, ws_id=5, is_default=True)
        .model_copy(update={"name": "Manual Kit", "source_pdf_gcs_uris": []})
        .model_dump(),
        presigned_source_pdf_urls=[],
    )
    updated_dto = created_dto.model_copy(update={"name": "Edited Kit"})
    mock_service.create_manual_guideline.return_value = created_dto
    mock_service.update_guideline.return_value = updated_dto

    caller = _user(2)
    app.dependency_overrides[get_current_user] = lambda: caller
    app.dependency_overrides[BrandGuidelineService] = lambda: mock_service

    client = TestClient(app)

    create_res = client.post(
        "/api/brand-guidelines/manual",
        json={
            "workspace_id": 5,
            "name": "Manual Kit",
            "color_palette": ["#1a73e8"],
            "visual_style_summary": "Crisp minimalist style.",
            "is_default": True,
        },
    )
    assert create_res.status_code == 201
    assert create_res.json()["id"] == 55
    assert create_res.json()["sourcePdfGcsUris"] == []

    patch_res = client.patch(
        "/api/brand-guidelines/55",
        json={"name": "Edited Kit"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["name"] == "Edited Kit"

    # Extra unknown field rejected by extra="forbid"
    bad_res = client.patch(
        "/api/brand-guidelines/55",
        json={"name": "Edited Kit", "unknown_field": 123},
    )
    assert bad_res.status_code == 422


def test_structured_brand_prompt_engine_dto_validations():
    from pydantic import ValidationError
    from src.brand_guidelines.dto.brand_guideline_editor_dto import (
        CreateManualBrandGuidelineDto,
        UpdateBrandGuidelineDto,
    )
    from src.images.dto.create_imagen_dto import CreateImagenDto

    # CreateManualBrandGuidelineDto accepts per-medium guidance alone (no visual/tone)
    manual = CreateManualBrandGuidelineDto(
        workspace_id=5,
        name="Medium Only Kit",
        brand_donts=["  Neon Colors ", "neon colors", "clutter\x00ed"],
        image_guidance="  Crisp natural light editorial stills. ",
        video_guidance="Slow cinematic push-ins.",
        audio_guidance="Warm acoustic guitar.",
        copy_guidance="Short active sentences.",
    )
    assert manual.brand_donts == ["Neon Colors", "cluttered"]
    assert manual.image_guidance == "Crisp natural light editorial stills."
    assert manual.video_guidance == "Slow cinematic push-ins."
    assert manual.audio_guidance == "Warm acoustic guitar."
    assert manual.copy_guidance == "Short active sentences."

    # Rejects > 30 brand_donts or > 120 chars per item
    with pytest.raises(ValidationError, match="at most 30"):
        CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Too Many Donts",
            image_guidance="Valid",
            brand_donts=[f"rule {i}" for i in range(31)],
        )

    with pytest.raises(ValidationError, match="120 characters"):
        CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Long Dont",
            image_guidance="Valid",
            brand_donts=["x" * 121],
        )

    # Rejects per-medium guidance > 2,500 chars
    with pytest.raises(ValidationError, match="2500"):
        CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Long Guidance",
            image_guidance="a" * 2501,
        )

    # UpdateBrandGuidelineDto rejects null brand_donts
    with pytest.raises(ValidationError, match="brand_donts cannot be null"):
        UpdateBrandGuidelineDto(brand_donts=None)

    # CreateImagenDto rejects apply_brand_style_on_edit=True without use_brand_guidelines
    with pytest.raises(
        ValidationError, match="apply_brand_style_on_edit requires"
    ):
        CreateImagenDto(
            prompt="Restyle background",
            workspace_id=5,
            use_brand_guidelines=False,
            apply_brand_style_on_edit=True,
        )

    valid_edit = CreateImagenDto(
        prompt="Restyle background",
        workspace_id=5,
        use_brand_guidelines=True,
        apply_brand_style_on_edit=True,
    )
    assert valid_edit.apply_brand_style_on_edit is True
