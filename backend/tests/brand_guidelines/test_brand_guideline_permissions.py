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
"""Permission tests for BrandGuidelineService workspace scope & role parity."""

from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from src.auth.auth_guard import get_current_user
from src.brand_guidelines.brand_guideline_controller import router
from src.brand_guidelines.brand_guideline_service import BrandGuidelineService
from src.brand_guidelines.dto.generate_upload_url_dto import (
    GenerateUploadUrlDto,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandGuidelineModel,
)
from src.common.schema.media_item_model import JobStatusEnum
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.schema.workspace_model import (
    WorkspaceModel,
    WorkspaceRoleEnum,
    WorkspaceScopeEnum,
)


def _service() -> BrandGuidelineService:
    with patch(
        "src.brand_guidelines.brand_guideline_service.BrandGuidelineService._split_and_upload_pdf"
    ):
        gcs_service = MagicMock()
        gcs_service.bucket_name = "genmedia-bucket"
        return BrandGuidelineService(
            repo=AsyncMock(),
            gcs_service=gcs_service,
            gemini_service=MagicMock(),
            workspace_repo=AsyncMock(),
            iam_signer_credentials=MagicMock(),
        )


def _mock_valid_finalize_deps(service: BrandGuidelineService) -> MagicMock:
    service.repo.query.return_value = MagicMock(data=[])
    service.repo.create.side_effect = lambda model: BrandGuidelineModel(
        id=77,
        name=model.name,
        workspace_id=model.workspace_id,
        status=JobStatusEnum.PROCESSING,
        source_pdf_gcs_uris=model.source_pdf_gcs_uris,
    )
    service.iam_signer_credentials.generate_presigned_url.return_value = (
        "https://signed.example/object"
    )
    return MagicMock()


@pytest.mark.anyio
async def test_brand_guidelines_reject_personal_workspace_400():
    service = _service()
    user = UserModel(
        id=1, email="a@test.com", name="A", roles=[UserRoleEnum.USER]
    )
    personal = WorkspaceModel(
        id=9,
        name="My Workspace",
        owner_id=1,
        scope=WorkspaceScopeEnum.PERSONAL,
        current_user_role=WorkspaceRoleEnum.OWNER,
    )

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=personal),
    ):
        with pytest.raises(HTTPException) as exc:
            await service._authorize_workspace_read(9, user)
        assert exc.value.status_code == 400


@pytest.mark.anyio
async def test_brand_guidelines_manage_allows_private_admin_and_blocks_editor_viewer():
    service = _service()
    member = UserModel(
        id=2, email="m@test.com", name="M", roles=[UserRoleEnum.USER]
    )

    ws_admin = WorkspaceModel(
        id=5,
        name="Team",
        owner_id=1,
        scope=WorkspaceScopeEnum.PRIVATE,
        current_user_role=WorkspaceRoleEnum.ADMIN,
    )
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=ws_admin),
    ):
        allowed = await service._authorize_workspace_manage(5, member)
        assert allowed.id == 5

    for blocked_role in (WorkspaceRoleEnum.EDITOR, WorkspaceRoleEnum.VIEWER):
        ws_blocked = WorkspaceModel(
            id=5,
            name="Team",
            owner_id=1,
            scope=WorkspaceScopeEnum.PRIVATE,
            current_user_role=blocked_role,
        )
        with patch(
            "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
            new=AsyncMock(return_value=ws_blocked),
        ):
            with pytest.raises(HTTPException) as exc:
                await service._authorize_workspace_manage(5, member)
            assert exc.value.status_code == 403


@pytest.mark.anyio
@pytest.mark.parametrize(
    "malicious_uri",
    [
        "gs://other-bucket/brand-guidelines/5/uploads/uuid-1/secret.pdf",
        "gs://genmedia-bucket/brand-guidelines/999/uploads/uuid-1/secret.pdf",
        "gs://genmedia-bucket/brand-guidelines/global/uploads/uuid-1/secret.pdf",
        "gs://genmedia-bucket/brand-guidelines/5/processed.pdf",
        "gs://genmedia-bucket/source_assets/1/uploads/uuid-1/secret.png",
        "gs://genmedia-bucket/brand-guidelines/5/uploads/../999/secret.pdf",
        "gs://genmedia-bucket/brand-guidelines/5/uploads/./secret.pdf",
        "gs://genmedia-bucket/brand-guidelines/5/uploads/file.pdf",
        "gs://genmedia-bucket/brand-guidelines/5/uploads//file.pdf",
        "gs://genmedia-bucket/brand-guidelines/5/uploads/uuid-1/",
        "gs://genmedia-bucket/brand-guidelines/5/uploads/uuid-1\\secret.pdf",
        "https://storage.googleapis.com/genmedia-bucket/brand-guidelines/5/uploads/u/a.pdf",
    ],
)
async def test_finalize_upload_rejects_untrusted_gcs_uri_for_workspace(
    malicious_uri: str,
):
    service = _service()
    executor = _mock_valid_finalize_deps(service)
    owner = UserModel(
        id=1, email="owner@test.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    ws_owned = WorkspaceModel(
        id=5,
        name="Team",
        owner_id=1,
        scope=WorkspaceScopeEnum.PRIVATE,
        current_user_role=WorkspaceRoleEnum.OWNER,
    )

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=ws_owned),
    ):
        with pytest.raises(HTTPException) as exc:
            await service.start_brand_guideline_processing_job(
                name="Test Brand",
                workspace_id=5,
                gcs_uri=malicious_uri,
                original_filename="brand.pdf",
                current_user=owner,
                executor=executor,
            )

    assert exc.value.status_code == 400
    service.repo.query.assert_not_awaited()
    service.repo.delete.assert_not_awaited()
    service.repo.create.assert_not_awaited()
    executor.submit.assert_not_called()
    service.iam_signer_credentials.generate_presigned_url.assert_not_called()


@pytest.mark.anyio
async def test_finalize_upload_accepts_valid_workspace_and_global_uris():
    service = _service()
    executor = _mock_valid_finalize_deps(service)
    owner = UserModel(
        id=1, email="owner@test.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    admin = UserModel(
        id=2, email="admin@test.com", name="Admin", roles=[UserRoleEnum.ADMIN]
    )
    ws_owned = WorkspaceModel(
        id=5,
        name="Team",
        owner_id=1,
        scope=WorkspaceScopeEnum.PRIVATE,
        current_user_role=WorkspaceRoleEnum.OWNER,
    )

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=ws_owned),
    ):
        res_ws = await service.start_brand_guideline_processing_job(
            name="Team Brand",
            workspace_id=5,
            gcs_uri="gs://genmedia-bucket/brand-guidelines/5/uploads/abc-123/brand.pdf",
            original_filename="brand.pdf",
            current_user=owner,
            executor=executor,
        )
    assert res_ws.id == 77
    assert res_ws.presigned_source_pdf_urls == ["https://signed.example/object"]

    res_global = await service.start_brand_guideline_processing_job(
        name="Global Brand",
        workspace_id=None,
        gcs_uri="gs://genmedia-bucket/brand-guidelines/global/uploads/def-456/global.pdf",
        original_filename="global.pdf",
        current_user=admin,
        executor=executor,
    )
    assert res_global.id == 77
    assert executor.submit.call_count == 2


@pytest.mark.anyio
async def test_finalize_upload_global_rejects_workspace_or_other_bucket_uri():
    service = _service()
    executor = _mock_valid_finalize_deps(service)
    admin = UserModel(
        id=2, email="admin@test.com", name="Admin", roles=[UserRoleEnum.ADMIN]
    )

    for bad_uri in (
        "gs://other-bucket/brand-guidelines/global/uploads/u/brand.pdf",
        "gs://genmedia-bucket/brand-guidelines/5/uploads/u/brand.pdf",
        "gs://genmedia-bucket/brand-guidelines/global/processed.pdf",
    ):
        with pytest.raises(HTTPException) as exc:
            await service.start_brand_guideline_processing_job(
                name="Global Brand",
                workspace_id=None,
                gcs_uri=bad_uri,
                original_filename="brand.pdf",
                current_user=admin,
                executor=executor,
            )
        assert exc.value.status_code == 400
    service.repo.create.assert_not_awaited()
    executor.submit.assert_not_called()


def test_finalize_upload_endpoint_blocks_cross_bucket_confused_deputy(
    mock_user,
):
    ws_owned = WorkspaceModel(
        id=5,
        name="Team",
        owner_id=mock_user.id,
        scope=WorkspaceScopeEnum.PRIVATE,
        current_user_role=WorkspaceRoleEnum.OWNER,
    )
    real_service = _service()
    real_service.repo.query = AsyncMock(return_value=MagicMock(data=[]))
    real_service.repo.create = AsyncMock(
        side_effect=lambda model: BrandGuidelineModel(
            id=88,
            name=model.name,
            workspace_id=model.workspace_id,
            status=JobStatusEnum.PROCESSING,
            source_pdf_gcs_uris=model.source_pdf_gcs_uris,
        )
    )
    real_service.iam_signer_credentials.generate_presigned_url.return_value = (
        "https://signed.example/leaked"
    )

    test_app = FastAPI()
    test_app.include_router(router)
    test_app.state.executor = MagicMock()
    test_app.dependency_overrides[get_current_user] = lambda: mock_user
    test_app.dependency_overrides[BrandGuidelineService] = lambda: real_service
    client = TestClient(test_app)

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=ws_owned),
    ) as mock_ws_auth:
        response = client.post(
            "/api/brand-guidelines/finalize-upload",
            json={
                "name": "Exfil Brand",
                "workspace_id": 5,
                "gcs_uri": "gs://sensitive-other-bucket/secrets/keys.pdf",
                "original_filename": "keys.pdf",
            },
        )

    assert response.status_code == 422
    assert any(
        "gcs_uri" in err.get("loc", ()) for err in response.json()["detail"]
    )
    mock_ws_auth.assert_not_awaited()
    real_service.repo.create.assert_not_awaited()
    real_service.iam_signer_credentials.generate_presigned_url.assert_not_called()
    test_app.state.executor.submit.assert_not_called()


@pytest.mark.anyio
async def test_generate_signed_upload_url_sanitizes_filename_and_rejects_invalid():
    service = _service()
    owner = UserModel(
        id=1, email="owner@test.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    ws_owned = WorkspaceModel(
        id=5,
        name="Team",
        owner_id=1,
        scope=WorkspaceScopeEnum.PRIVATE,
        current_user_role=WorkspaceRoleEnum.OWNER,
    )
    service.iam_signer_credentials.generate_v4_upload_signed_url.return_value = (
        "https://upload.example/put",
        "gs://genmedia-bucket/brand-guidelines/5/uploads/uuid/brand.pdf",
    )

    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(return_value=ws_owned),
    ):
        dto = GenerateUploadUrlDto(
            filename="../../nested\\dir/brand?v=1#top.pdf",
            content_type="application/pdf",
            size=1024,
            workspace_id=5,
        )
        resp = await service.generate_signed_upload_url(dto, owner)
        assert resp.upload_url == "https://upload.example/put"
        blob_arg = service.iam_signer_credentials.generate_v4_upload_signed_url.call_args.args[
            0
        ]
        assert blob_arg.startswith("brand-guidelines/5/uploads/")
        assert blob_arg.endswith("/brandv=1top.pdf")
        assert "?" not in blob_arg
        assert "#" not in blob_arg
        assert ".." not in blob_arg

        # Real-world macOS/space filenames stay valid at finalize-upload boundary
        space_name = BrandGuidelineService._sanitize_upload_filename(
            "Acme Brand Guide 2026 at 10.30.00\u202fAM.pdf"
        )
        assert space_name == "Acme Brand Guide 2026 at 10.30.00 AM.pdf"
        service._validate_upload_gcs_uri(
            "gs://genmedia-bucket/brand-guidelines/5/uploads/uuid-1/"
            + space_name,
            5,
        )

        for bad_uri in (
            "gs://genmedia-bucket/brand-guidelines/5/uploads/uuid-1/a?b.pdf",
            "gs://genmedia-bucket/brand-guidelines/5/uploads/uuid-1/a#b.pdf",
            "gs://genmedia-bucket/brand-guidelines/5/uploads/uuid-1/a\x7f.pdf",
        ):
            with pytest.raises(HTTPException) as uri_exc:
                service._validate_upload_gcs_uri(bad_uri, 5)
            assert uri_exc.value.status_code == 400

        for bad_name in (
            "",
            "   ",
            ".",
            "..",
            "../..",
            "a\x7f.pdf",
            "a\tb.pdf",
            "?#",
        ):
            with pytest.raises(HTTPException) as exc:
                await service.generate_signed_upload_url(
                    GenerateUploadUrlDto(
                        filename=bad_name,
                        content_type="application/pdf",
                        size=1024,
                        workspace_id=5,
                    ),
                    owner,
                )
            assert exc.value.status_code == 400


@pytest.mark.anyio
async def test_finalize_upload_fails_closed_when_bucket_unconfigured():
    service = _service()
    service.gcs_service.bucket_name = ""
    executor = _mock_valid_finalize_deps(service)
    admin = UserModel(
        id=2, email="admin@test.com", name="Admin", roles=[UserRoleEnum.ADMIN]
    )

    with pytest.raises(HTTPException) as exc:
        await service.start_brand_guideline_processing_job(
            name="Global Brand",
            workspace_id=None,
            gcs_uri="gs:///brand-guidelines/global/uploads/u/brand.pdf",
            original_filename="brand.pdf",
            current_user=admin,
            executor=executor,
        )
    assert exc.value.status_code == 500
    service.repo.create.assert_not_awaited()
    executor.submit.assert_not_called()


@pytest.mark.anyio
async def test_finalize_upload_allows_consecutive_dots_and_unicode_filenames():
    service = _service()
    executor = _mock_valid_finalize_deps(service)
    owner = UserModel(
        id=1, email="owner@test.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    ws_owned = WorkspaceModel(
        id=5,
        name="Team",
        owner_id=1,
        scope=WorkspaceScopeEnum.PRIVATE,
        current_user_role=WorkspaceRoleEnum.OWNER,
    )

    for filename in (
        "Acme..Brand.pdf",
        "Acme Brand (2026) — Café.pdf",
    ):
        service.iam_signer_credentials.generate_v4_upload_signed_url.return_value = (
            "https://upload.example/put",
            f"gs://genmedia-bucket/brand-guidelines/5/uploads/abc-123/{filename}",
        )
        with patch(
            "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
            new=AsyncMock(return_value=ws_owned),
        ):
            url_resp = await service.generate_signed_upload_url(
                GenerateUploadUrlDto(
                    filename=filename,
                    content_type="application/pdf",
                    size=1024,
                    workspace_id=5,
                ),
                owner,
            )
            fin_resp = await service.start_brand_guideline_processing_job(
                name="Team Brand",
                workspace_id=5,
                gcs_uri=url_resp.gcs_uri,
                original_filename=filename,
                current_user=owner,
                executor=executor,
            )
        assert fin_resp.id == 77


@pytest.mark.anyio
async def test_workspace_id_zero_does_not_route_to_global_scope():
    service = _service()
    executor = _mock_valid_finalize_deps(service)
    admin = UserModel(
        id=2, email="admin@test.com", name="Admin", roles=[UserRoleEnum.ADMIN]
    )
    service.workspace_repo.get_by_id.return_value = None

    with pytest.raises(HTTPException) as url_exc:
        await service.generate_signed_upload_url(
            GenerateUploadUrlDto(
                filename="brand.pdf",
                content_type="application/pdf",
                size=1024,
                workspace_id=0,
            ),
            admin,
        )
    assert url_exc.value.status_code == 404

    with pytest.raises(HTTPException) as fin_exc:
        await service.start_brand_guideline_processing_job(
            name="Zero WS Brand",
            workspace_id=0,
            gcs_uri="gs://genmedia-bucket/brand-guidelines/global/uploads/u/brand.pdf",
            original_filename="brand.pdf",
            current_user=admin,
            executor=executor,
        )
    assert fin_exc.value.status_code == 404
    service.repo.create.assert_not_awaited()
    executor.submit.assert_not_called()


@pytest.mark.anyio
async def test_split_and_upload_pdf_sanitizes_filename_and_scopes_workspace():
    gcs_service = MagicMock()
    gcs_service.upload_bytes_to_gcs.return_value = (
        "gs://genmedia-bucket/brand-guidelines/0/out.pdf"
    )

    result = await BrandGuidelineService._split_and_upload_pdf(
        gcs_service=gcs_service,
        file_contents=b"%PDF-1.4 small",
        workspace_id=0,
        original_filename="brand\n.pdf",
    )

    assert result == ["gs://genmedia-bucket/brand-guidelines/0/out.pdf"]
    dest = gcs_service.upload_bytes_to_gcs.call_args.kwargs[
        "destination_blob_name"
    ]
    assert dest.startswith("brand-guidelines/0/")
    assert dest.endswith("-guideline.pdf")

    await BrandGuidelineService._split_and_upload_pdf(
        gcs_service=gcs_service,
        file_contents=b"%PDF-1.4 small",
        workspace_id=None,
        original_filename="../../Acme..Guide.pdf",
    )
    global_dest = gcs_service.upload_bytes_to_gcs.call_args.kwargs[
        "destination_blob_name"
    ]
    assert global_dest.startswith("brand-guidelines/global/")
    assert global_dest.endswith("-Acme..Guide.pdf")
