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
"""Contract tests for API-boundary GCS URI validation and authorization."""

from __future__ import annotations

import base64
import io
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image as PILImage
import pytest

from src.auth.auth_guard import get_current_user
from src.brand_guidelines.brand_guideline_controller import (
    router as brand_guidelines_router,
)
from src.brand_guidelines.brand_guideline_service import BrandGuidelineService
from src.common.base_dto import MimeTypeEnum
from src.config.config_service import config_service
from src.images.imagen_controller import router as images_router
from src.images.imagen_service import ImagenService
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    SourceAssetModel,
)
from src.source_assets.source_asset_controller import (
    router as source_assets_router,
)
from src.source_assets.source_asset_service import SourceAssetService
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.schema.workspace_model import WorkspaceModel
from src.workspaces.workspace_auth_guard import WorkspaceAuth


def _dummy_png_bytes() -> bytes:
    img = PILImage.new("RGB", (64, 64), color="blue")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _malicious_gcs_uri_templates() -> list[str]:
    return [
        "gs://other-bucket/a.png",
        "gs://{bucket}-evil/a.png",
        "gs://{bucket}/dir/../a.png",
        "gs://{bucket}/dir\\a.png",
        "gs://{bucket}/a\x00.png",
        "gs://{bucket}/a\x7f.png",
        "gs://{bucket}/a\n.png",
        "gs://{bucket}/a\tb.png",
        "gs://{bucket}/a\x85.png",
        "gs://{bucket}/a\u202fb.png",
        "gs://{bucket}/a\u00a0b.png",
        " gs://{bucket}/a.png",
        "gs://{bucket}/a.png ",
        "gs://{bucket}/a.png?alt=media",
        "gs://{bucket}/a.png#frag",
        "gs://{bucket}/dir//a.png",
        "gs://{bucket}/dir/",
        "gs://{bucket}/",
        "gs://{bucket}",
        "gs:///a.png",
        "https://example.com/a.png",
        "GS://{bucket}/a.png",
    ]


@pytest.mark.parametrize("bad_uri_template", _malicious_gcs_uri_templates())
def test_brand_guidelines_finalize_rejects_unvalidated_gcs_uri_before_side_effects(
    bad_uri_template: str,
) -> None:
    bad_uri = bad_uri_template.format(bucket=config_service.GENMEDIA_BUCKET)
    user = UserModel(
        id=1, email="owner@example.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    mock_service = MagicMock(spec=BrandGuidelineService)
    mock_service.start_brand_guideline_processing_job = AsyncMock()

    app = FastAPI()
    app.state.executor = MagicMock()
    app.include_router(brand_guidelines_router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[BrandGuidelineService] = lambda: mock_service

    client = TestClient(app)
    with patch(
        "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
        new=AsyncMock(),
    ) as mock_ws_auth:
        resp = client.post(
            "/api/brand-guidelines/finalize-upload",
            json={
                "name": "Brand Book",
                "workspace_id": 5,
                "gcs_uri": bad_uri,
                "original_filename": "brand.pdf",
            },
        )

    assert resp.status_code == 422
    assert any("gcs_uri" in err.get("loc", ()) for err in resp.json()["detail"])
    mock_service.start_brand_guideline_processing_job.assert_not_called()
    mock_ws_auth.assert_not_awaited()
    app.state.executor.submit.assert_not_called()


@pytest.mark.parametrize("bad_uri_template", _malicious_gcs_uri_templates())
def test_source_assets_finalize_rejects_unvalidated_gcs_uri_before_side_effects(
    bad_uri_template: str,
) -> None:
    bad_uri = bad_uri_template.format(bucket=config_service.GENMEDIA_BUCKET)
    user = UserModel(
        id=1, email="owner@example.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    mock_service = MagicMock(spec=SourceAssetService)
    mock_service.finalize_direct_upload = AsyncMock()
    mock_ws_auth = AsyncMock()

    app = FastAPI()
    app.include_router(source_assets_router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[SourceAssetService] = lambda: mock_service
    app.dependency_overrides[WorkspaceAuth] = lambda: mock_ws_auth

    client = TestClient(app)
    resp = client.post(
        "/api/source_assets/finalize-upload",
        json={
            "workspaceId": 1,
            "gcsUri": bad_uri,
            "filename": "asset.png",
            "mimeType": "image/png",
            "size": 1024,
        },
    )

    assert resp.status_code == 422
    assert any("gcsUri" in err.get("loc", ()) for err in resp.json()["detail"])
    mock_service.finalize_direct_upload.assert_not_called()
    mock_ws_auth.authorize_write.assert_not_called()


@pytest.mark.parametrize(
    "bad_user_image_template",
    _malicious_gcs_uri_templates()
    + [
        "   ",
        "file:///etc/passwd",
        "s3://bucket/a.png",
        "javascript:alert(1)",
        "blob:https://example.com/123",
        "http://example.com/a.png",
    ],
)
def test_upscale_image_rejects_unvalidated_gcs_uri_before_gcs_iam_or_vertex(
    bad_user_image_template: str,
) -> None:
    bad_user_image = bad_user_image_template.format(
        bucket=config_service.GENMEDIA_BUCKET
    )
    user = UserModel(
        id=1, email="owner@example.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    gcs_service = MagicMock(bucket_name=config_service.GENMEDIA_BUCKET)
    iam_signer = MagicMock()
    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    real_service = ImagenService(
        iam_signer_credentials=iam_signer,
        media_repo=media_repo,
        gemini_service=AsyncMock(),
        gcs_service=gcs_service,
        source_asset_repo=AsyncMock(),
    )

    app = FastAPI()
    app.include_router(images_router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[ImagenService] = lambda: real_service

    client = TestClient(app)
    with (
        patch("src.images.imagen_service.gemini_generate_image") as mock_gem,
        patch(
            "src.images.imagen_service.GenAIModelSetup.get_global_client"
        ) as mock_client,
        patch(
            "src.images.imagen_service.upscale_bytes_via_nb3", new=AsyncMock()
        ) as mock_nb3,
    ):
        resp = client.post(
            "/api/images/upscale-image",
            json={"user_image": bad_user_image, "upscale_factor": "x2"},
        )

    assert resp.status_code == 422
    assert any(
        "user_image" in err.get("loc", ()) for err in resp.json()["detail"]
    )
    gcs_service.download_bytes_from_gcs.assert_not_called()
    gcs_service.store_to_gcs.assert_not_called()
    iam_signer.generate_presigned_url.assert_not_called()
    mock_gem.assert_not_called()
    mock_client.assert_not_called()
    mock_nb3.assert_not_called()
    media_repo.db.execute.assert_not_called()


def test_upscale_image_dto_boundary_and_real_base64_service_behavior() -> None:
    user = UserModel(
        id=1, email="owner@example.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    mock_service = AsyncMock(spec=ImagenService)
    mock_service.upscale_image_for_user = AsyncMock(return_value=None)

    app = FastAPI()
    app.include_router(images_router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[ImagenService] = lambda: mock_service

    client = TestClient(app)
    raw_b64 = base64.b64encode(_dummy_png_bytes()).decode("ascii")
    for payload_img in (raw_b64, f"data:image/png;base64,{raw_b64}"):
        resp = client.post(
            "/api/images/upscale-image",
            json={"user_image": payload_img, "upscale_factor": "x2"},
        )
        assert resp.status_code == 200
        forwarded_dto = mock_service.upscale_image_for_user.call_args.kwargs[
            "request_dto"
        ]
        assert forwarded_dto.user_image == payload_img
    assert mock_service.upscale_image_for_user.await_count == 2


@pytest.mark.anyio
async def test_upscale_image_real_service_decodes_raw_base64_and_rejects_data_uri() -> (
    None
):
    gcs_service = MagicMock(bucket_name=config_service.GENMEDIA_BUCKET)
    gcs_service.store_to_gcs.return_value = (
        f"gs://{config_service.GENMEDIA_BUCKET}/upscaled.png"
    )
    real_service = ImagenService(
        iam_signer_credentials=MagicMock(),
        media_repo=AsyncMock(),
        gemini_service=AsyncMock(),
        gcs_service=gcs_service,
        source_asset_repo=AsyncMock(),
    )
    user = UserModel(
        id=1, email="owner@example.com", name="Owner", roles=[UserRoleEnum.USER]
    )
    raw_b64 = base64.b64encode(_dummy_png_bytes()).decode("ascii")

    app = FastAPI()
    app.include_router(images_router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[ImagenService] = lambda: real_service
    client = TestClient(app)

    gcs_service.download_bytes_from_gcs.return_value = _dummy_png_bytes()
    mock_gen = MagicMock()
    mock_gen.image.gcs_uri = (
        f"gs://{config_service.GENMEDIA_BUCKET}/gemini_images/raw.png"
    )
    with (
        patch(
            "src.images.imagen_service.GenAIModelSetup.get_global_client",
        ),
        patch(
            "src.images.imagen_service.gemini_generate_image",
            return_value=(mock_gen, None),
        ),
    ):
        resp_raw = client.post(
            "/api/images/upscale-image",
            json={"user_image": raw_b64, "upscale_factor": "x2"},
        )
    assert resp_raw.status_code == 200

    with pytest.raises(ValueError, match="Invalid base64 image payload."):
        await real_service.upscale_image_for_user(
            request_dto=mock_dto(f"data:image/png;base64,{raw_b64}"),
            user=user,
        )


def mock_dto(user_image: str):
    from src.images.dto.upscale_imagen_dto import UpscaleImagenDto

    return UpscaleImagenDto(user_image=user_image, upscale_factor="x2")


def _build_source_asset_service() -> tuple[SourceAssetService, dict]:
    repo = AsyncMock()
    repo.db = AsyncMock()
    repo.find_by_hash = AsyncMock(return_value=None)
    gcs_service = MagicMock(bucket_name=config_service.GENMEDIA_BUCKET)
    gcs_service.download_bytes_from_gcs.return_value = _dummy_png_bytes()
    gcs_service.store_to_gcs.return_value = (
        f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/1/out.png"
    )
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.return_value = "https://signed.url"
    service = SourceAssetService(
        repo=repo,
        user_repo=AsyncMock(),
        gcs_service=gcs_service,
        iam_signer=iam_signer,
        imagen_service=AsyncMock(),
        gemini_service=AsyncMock(),
        tags_repo=AsyncMock(),
    )
    return service, {"repo": repo, "gcs_service": gcs_service}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("bad_uri_template", "expect_db_lookup"),
    [
        ("gs://other-bucket/source_assets/1/in.png", False),
        ("gs://{bucket}-evil/source_assets/1/in.png", False),
        ("gs://{bucket}/source_assets/1/../2/in.png", False),
        ("gs://{bucket}/source_assets/1/in\x00.png", False),
        ("gs://{bucket}/source_assets/1/in\x7f.png", False),
        ("gs://{bucket}/source_assets/2/other_user.png", True),
        ("gs://{bucket}/source_assets/10/other_user.png", True),
        ("gs://{bucket}/untracked/secret.png", True),
    ],
)
async def test_create_from_gcs_uri_rejects_unauthorized_or_invalid_uniformly(
    bad_uri_template: str,
    expect_db_lookup: bool,
) -> None:
    bad_uri = bad_uri_template.format(bucket=config_service.GENMEDIA_BUCKET)
    user = UserModel(
        id=1,
        email="caller@example.com",
        name="Caller",
        roles=[UserRoleEnum.USER],
    )
    service, deps = _build_source_asset_service()

    empty_res_1 = MagicMock()
    empty_res_1.all.return_value = []
    empty_res_2 = MagicMock()
    empty_res_2.all.return_value = []
    deps["repo"].db.execute = AsyncMock(side_effect=[empty_res_1, empty_res_2])

    with pytest.raises(HTTPException) as exc:
        await service.create_from_gcs_uri(
            user=user, workspace_id=10, gcs_uri=bad_uri
        )

    assert exc.value.status_code == 403
    assert exc.value.detail == "Not authorized to access the requested GCS URI."
    deps["gcs_service"].download_bytes_from_gcs.assert_not_called()
    if expect_db_lookup:
        assert deps["repo"].db.execute.await_count == 2
    else:
        deps["repo"].db.execute.assert_not_called()


@pytest.mark.anyio
async def test_create_from_gcs_uri_rejects_cross_workspace_and_none_user_id() -> (
    None
):
    bucket = config_service.GENMEDIA_BUCKET
    user = UserModel(
        id=1,
        email="caller@example.com",
        name="Caller",
        roles=[UserRoleEnum.USER],
    )
    service, deps = _build_source_asset_service()

    asset_res = MagicMock()
    asset_res.all.return_value = [(999, AssetScopeEnum.PRIVATE)]
    media_res = MagicMock()
    media_res.all.return_value = []
    deps["repo"].db.execute = AsyncMock(side_effect=[asset_res, media_res])

    with (
        patch(
            "src.source_assets.source_asset_service.WorkspaceAuth.authorize",
            new=AsyncMock(
                side_effect=HTTPException(status_code=403, detail="Forbidden")
            ),
        ) as mock_auth,
        pytest.raises(HTTPException) as exc,
    ):
        await service.create_from_gcs_uri(
            user=user,
            workspace_id=10,
            gcs_uri=f"gs://{bucket}/private/ws999.png",
        )

    assert exc.value.status_code == 403
    assert exc.value.detail == "Not authorized to access the requested GCS URI."
    mock_auth.assert_awaited_once_with(999, user)
    deps["gcs_service"].download_bytes_from_gcs.assert_not_called()

    # user.id=None must not match source_assets/None/ prefix
    none_user = UserModel.model_construct(
        id=None,
        email="caller@example.com",
        name="NoId",
        roles=[UserRoleEnum.USER],
    )
    empty_res_1 = MagicMock()
    empty_res_1.all.return_value = []
    empty_res_2 = MagicMock()
    empty_res_2.all.return_value = []
    deps["repo"].db.execute = AsyncMock(side_effect=[empty_res_1, empty_res_2])
    with pytest.raises(HTTPException) as exc_none:
        await service.create_from_gcs_uri(
            user=none_user,
            workspace_id=10,
            gcs_uri=f"gs://{bucket}/source_assets/None/secret.png",
        )
    assert exc_none.value.status_code == 403


@pytest.mark.anyio
async def test_create_from_gcs_uri_allows_prefix_system_source_asset_and_fallback() -> (
    None
):
    user = UserModel(
        id=1,
        email="caller@example.com",
        name="Caller",
        roles=[UserRoleEnum.USER],
    )
    bucket = config_service.GENMEDIA_BUCKET

    # 1. Caller's own prefix succeeds (including spaces in real-world filenames)
    service, deps = _build_source_asset_service()
    deps["repo"].create.return_value = SourceAssetModel(
        id=70,
        workspace_id=10,
        user_id=1,
        gcs_uri=f"gs://{bucket}/source_assets/1/out.png",
        original_filename="Screenshot 2026.png",
        file_hash="h70",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    own_uri = f"gs://{bucket}/source_assets/1/uploads/uuid/Screenshot 2026.png"
    res_own = await service.create_from_gcs_uri(
        user=user, workspace_id=10, gcs_uri=own_uri
    )
    assert res_own.id == 70
    deps["gcs_service"].download_bytes_from_gcs.assert_called_once_with(own_uri)

    # 2. SYSTEM SourceAsset allowed without workspace membership
    service_sys, deps_sys = _build_source_asset_service()
    sys_asset_res = MagicMock()
    sys_asset_res.all.return_value = [(999, AssetScopeEnum.SYSTEM)]
    deps_sys["repo"].db.execute = AsyncMock(return_value=sys_asset_res)
    deps_sys["repo"].create.return_value = SourceAssetModel(
        id=71,
        workspace_id=10,
        user_id=1,
        gcs_uri=f"gs://{bucket}/source_assets/1/out.png",
        original_filename="sys.png",
        file_hash="h71",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    sys_uri = f"gs://{bucket}/system/sys.png"
    res_sys = await service_sys.create_from_gcs_uri(
        user=user, workspace_id=10, gcs_uri=sys_uri
    )
    assert res_sys.id == 71

    # 3. Workspace-authorized SourceAsset + multi-record fallback (ws 11 fails, ws 22 passes)
    service_fb, deps_fb = _build_source_asset_service()
    fb_asset_res = MagicMock()
    fb_asset_res.all.return_value = [(11, AssetScopeEnum.PRIVATE)]
    fb_media_res = MagicMock()
    fb_media_res.all.return_value = [(22,)]
    deps_fb["repo"].db.execute = AsyncMock(
        side_effect=[fb_asset_res, fb_media_res]
    )
    deps_fb["repo"].create.return_value = SourceAssetModel(
        id=72,
        workspace_id=10,
        user_id=1,
        gcs_uri=f"gs://{bucket}/source_assets/1/out.png",
        original_filename="shared.png",
        file_hash="h72",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    shared_uri = f"gs://{bucket}/generated_images/shared.png"

    async def _auth_side_effect(ws_id: int, _u: UserModel) -> WorkspaceModel:
        if ws_id == 11:
            raise HTTPException(status_code=403, detail="Forbidden")
        return MagicMock(spec=WorkspaceModel)

    with patch(
        "src.source_assets.source_asset_service.WorkspaceAuth.authorize",
        new=AsyncMock(side_effect=_auth_side_effect),
    ) as mock_auth:
        res_fb = await service_fb.create_from_gcs_uri(
            user=user, workspace_id=10, gcs_uri=shared_uri
        )
    assert res_fb.id == 72
    assert mock_auth.await_count == 2
    deps_fb["gcs_service"].download_bytes_from_gcs.assert_called_once_with(
        shared_uri
    )

    # 4. DB-tracked legacy URIs with U+202F or # succeed via strict=False once authorized
    for legacy_uri in (
        f"gs://{bucket}/source_assets/99/Screenshot at 10.30.00\u202fAM.png",
        f"gs://{bucket}/source_assets/99/Logo #2.png",
    ):
        svc_legacy, deps_legacy = _build_source_asset_service()
        leg_asset_res = MagicMock()
        leg_asset_res.all.return_value = [(22, AssetScopeEnum.PRIVATE)]
        leg_media_res = MagicMock()
        leg_media_res.all.return_value = []
        deps_legacy["repo"].db.execute = AsyncMock(
            side_effect=[leg_asset_res, leg_media_res]
        )
        deps_legacy["repo"].create.return_value = SourceAssetModel(
            id=73,
            workspace_id=10,
            user_id=1,
            gcs_uri=f"gs://{bucket}/source_assets/1/out.png",
            original_filename="legacy.png",
            file_hash="h73",
            mime_type=MimeTypeEnum.IMAGE_PNG,
        )
        with patch(
            "src.source_assets.source_asset_service.WorkspaceAuth.authorize",
            new=AsyncMock(return_value=MagicMock(spec=WorkspaceModel)),
        ):
            res_leg = await svc_legacy.create_from_gcs_uri(
                user=user, workspace_id=10, gcs_uri=legacy_uri
            )
        assert res_leg.id == 73
