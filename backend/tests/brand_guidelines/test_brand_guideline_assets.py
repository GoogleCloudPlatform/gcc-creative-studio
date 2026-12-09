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
"""Unit and service tests for Step 7 Dedicated Visual Brand Assets."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from PIL import Image, ImageDraw
from pydantic import ValidationError
import pytest

from src.brand_guidelines.brand_guideline_service import BrandGuidelineService
from src.brand_guidelines.dto.brand_guideline_asset_dto import (
    MAX_ASSET_PDF_UPLOAD_BYTES,
    MAX_BRAND_ASSETS_PER_KIT,
    MAX_PINNED_BRAND_ASSETS,
    BulkDeleteBrandAssetsDto,
    BulkUpdateBrandAssetsDto,
    ExtractBrandAssetsFromPdfDto,
    ExtractPdfAssetsUploadUrlDto,
    ImportBrandAssetDto,
    UpdateBrandAssetDto,
)
from src.brand_guidelines.inheritance import (
    resolve_effective_visual_assets,
)
from src.brand_guidelines.pdf_asset_extractor import (
    CuratedPdfAssetsPayload,
    CuratedPdfAssetSelection,
    ExtractedPdfImageCandidate,
    VectorPdfAssetCrop,
    VectorPdfAssetsPayload,
    build_extracted_asset_filename,
    crop_vector_asset_from_page,
    curate_pdf_candidates_with_gemini,
    extract_candidate_images_from_pdf,
    extract_vector_assets_from_pdf_with_gemini,
    normalize_and_thumbnail_image,
    render_pdf_pages_for_vector_extraction,
    select_vector_asset_pages,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandAssetOriginEnum,
    BrandAssetRoleEnum,
    BrandGuidelineAssetModel,
    BrandGuidelineModel,
)
from src.common.base_dto import AspectRatioEnum, GenerationModelEnum
from src.common.schema.media_item_model import JobStatusEnum
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.multimodal.gemini_service import GeminiService
from src.users.user_model import UserModel, UserRoleEnum
from src.videos.dto.create_veo_dto import CreateVeoDto
from src.workflows.schema.workflow_model import (
    GenerateVideoSettings,
    ImageSettings,
)
from src.workspaces.generation_workspace import ensure_can_use_brand_assets
from src.workspaces.schema.workspace_model import WorkspaceScopeEnum


def _make_png_bytes(
    width: int = 240,
    height: int = 160,
    *,
    with_alpha: bool = False,
) -> bytes:
    mode = "RGBA" if with_alpha else "RGB"
    bg = (20, 80, 200, 0) if with_alpha else (20, 80, 200)
    img = Image.new(mode, (width, height), bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 20, width - 20, height - 20), fill=(240, 180, 20))
    draw.ellipse((40, 30, width - 40, height - 30), fill=(210, 40, 60))
    draw.line((0, 0, width, height), fill=(255, 255, 255), width=8)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_asset(
    asset_id: int,
    guideline_id: int = 10,
    role: BrandAssetRoleEnum = BrandAssetRoleEnum.STYLE_REFERENCE,
    is_primary_logo: bool = False,
    is_pinned: bool = False,
    display_order: int = 0,
    gcs_uri: str | None = None,
    origin: BrandAssetOriginEnum = BrandAssetOriginEnum.UPLOAD,
    filename: str | None = None,
    notes: str | None = None,
) -> BrandGuidelineAssetModel:
    return BrandGuidelineAssetModel(
        id=asset_id,
        guideline_id=guideline_id,
        gcs_uri=gcs_uri
        or f"gs://bucket/brand-guidelines/ws-1/assets/{asset_id}.png",
        thumbnail_gcs_uri=f"gs://bucket/brand-guidelines/ws-1/assets/{asset_id}_thumb.webp",
        original_filename=filename or f"asset-{asset_id}.png",
        mime_type="image/png",
        role=role,
        is_primary_logo=is_primary_logo,
        is_pinned=is_pinned,
        display_order=display_order,
        notes=notes if notes is not None else f"Note {asset_id}",
        origin=origin,
    )


def _make_user(user_id: int = 1, is_admin: bool = False) -> UserModel:
    return UserModel(
        id=user_id,
        email="manager@example.com",
        name="Manager",
        roles=[UserRoleEnum.ADMIN] if is_admin else [UserRoleEnum.USER],
    )


# ---------------------------------------------------------------------------
# 1. Pure PDF extractor & image normalization tests
# ---------------------------------------------------------------------------


def test_normalize_and_thumbnail_image_valid_png_and_rejects_corrupt():
    raw = _make_png_bytes(400, 300, with_alpha=True)
    normalized = normalize_and_thumbnail_image(raw, prefer_png=True)
    assert normalized.image_bytes
    assert normalized.thumbnail_bytes
    assert normalized.mime_type == "image/png"
    assert normalized.extension == "png"
    assert (normalized.width, normalized.height) == (400, 300)
    assert normalized.has_alpha is True

    with pytest.raises(ValueError):
        normalize_and_thumbnail_image(b"not-a-real-image")

    with pytest.raises(ValueError):
        normalize_and_thumbnail_image(b"")


def test_build_extracted_asset_filename_sanitizes_slug():
    name = build_extracted_asset_filename(
        "Primary Wordmark (Dark Mode)!!!", "png"
    )
    assert name == "primary-wordmark-dark-mode.png"
    assert build_extracted_asset_filename("   ", "jpg") == "brand-asset.jpg"


def test_extract_candidate_images_from_pdf_handles_real_pdf_and_invalid_bytes():
    assert extract_candidate_images_from_pdf(b"") == []
    assert extract_candidate_images_from_pdf(b"not-a-pdf") == []

    # Build a 1-page PDF embedding a colorful raster image via Pillow
    img = Image.open(BytesIO(_make_png_bytes(320, 240))).convert("RGB")
    pdf_buf = BytesIO()
    img.save(pdf_buf, format="PDF")
    candidates = extract_candidate_images_from_pdf(pdf_buf.getvalue())
    assert len(candidates) == 1
    assert candidates[0].candidate_index == 0
    assert candidates[0].first_page == 1
    assert candidates[0].width == 320
    assert candidates[0].height == 240


def test_curate_pdf_candidates_with_gemini_selects_and_enforces_single_primary():
    raw1 = _make_png_bytes(220, 120)
    raw2 = _make_png_bytes(240, 140)
    candidates = [
        ExtractedPdfImageCandidate(
            candidate_index=0,
            content_hash="aaa",
            raw_bytes=raw1,
            curation_preview_bytes=raw1,
            curation_preview_mime="image/png",
            width=220,
            height=120,
            has_alpha=False,
            first_page=1,
        ),
        ExtractedPdfImageCandidate(
            candidate_index=1,
            content_hash="bbb",
            raw_bytes=raw2,
            curation_preview_bytes=raw2,
            curation_preview_mime="image/png",
            width=240,
            height=140,
            has_alpha=False,
            first_page=2,
        ),
    ]
    fake_payload = CuratedPdfAssetsPayload(
        assets=[
            CuratedPdfAssetSelection(
                candidate_index=0,
                role="logo",
                is_primary_logo=True,
                label="Main Logo",
                notes="Primary mark",
            ),
            CuratedPdfAssetSelection(
                candidate_index=1,
                role="logo",
                is_primary_logo=True,
                label="Secondary Logo",
                notes="Mono mark",
            ),
        ]
    )
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = SimpleNamespace(
        parsed=fake_payload
    )

    curated = curate_pdf_candidates_with_gemini(
        candidates,
        brand_name="Acme Brand",
        visual_style_summary="Clean studio style",
        genai_client=fake_client,
        model_name="gemini-2.5-flash",
    )
    assert len(curated) == 2
    assert curated[0][1].is_primary_logo is True
    # Second primary logo is demoted automatically
    assert curated[1][1].is_primary_logo is False
    assert curated[0][1].role == "logo"


def test_curate_pdf_candidates_non_blocking_on_gemini_failure():
    raw = _make_png_bytes(220, 120)
    candidates = [
        ExtractedPdfImageCandidate(
            candidate_index=0,
            content_hash="aaa",
            raw_bytes=raw,
            curation_preview_bytes=raw,
            curation_preview_mime="image/png",
            width=220,
            height=120,
            has_alpha=False,
            first_page=1,
        )
    ]
    failing_client = MagicMock()
    failing_client.models.generate_content.side_effect = RuntimeError(
        "Vertex unavailable"
    )
    assert (
        curate_pdf_candidates_with_gemini(
            candidates,
            brand_name="Acme",
            visual_style_summary=None,
            genai_client=failing_client,
            model_name="gemini-2.5-flash",
        )
        == []
    )


# ---------------------------------------------------------------------------
# 2. Sub-guideline inheritance resolution for visual_assets
# ---------------------------------------------------------------------------


def test_resolve_effective_visual_assets_inherit_extend_override():
    parent_logo = _make_asset(
        1, guideline_id=10, role=BrandAssetRoleEnum.LOGO, is_primary_logo=True
    )
    parent_prod = _make_asset(
        2, guideline_id=10, role=BrandAssetRoleEnum.PRODUCT, display_order=1
    )
    child_logo = _make_asset(
        3, guideline_id=20, role=BrandAssetRoleEnum.LOGO, is_primary_logo=True
    )
    child_style = _make_asset(
        4,
        guideline_id=20,
        role=BrandAssetRoleEnum.STYLE_REFERENCE,
        display_order=1,
    )

    # Inherit mode -> parent assets marked inherited
    inherited, src = resolve_effective_visual_assets(
        [child_logo], [parent_logo, parent_prod], "inherit"
    )
    assert src == "inherited"
    assert [a.id for a, _ in inherited] == [1, 2]
    assert all(is_inh for _, is_inh in inherited)

    # Extend mode -> child first, child primary logo wins and demotes parent primary logo
    extended, src = resolve_effective_visual_assets(
        [child_logo, child_style], [parent_logo, parent_prod], "extend"
    )
    assert src == "extended"
    assert extended[0][0].id == 3
    assert extended[0][0].is_primary_logo is True
    assert extended[0][1] is False
    parent_pair = next(pair for pair in extended if pair[0].id == 1)
    assert parent_pair[0].is_primary_logo is False
    assert parent_pair[1] is True

    # Override mode -> only child assets
    overridden, src = resolve_effective_visual_assets(
        [child_style], [parent_logo, parent_prod], "override"
    )
    assert src == "overridden"
    assert [a.id for a, _ in overridden] == [4]
    assert all(not is_inh for _, is_inh in overridden)


# ---------------------------------------------------------------------------
# 3. DTO validation tests (Asset DTOs, Imagen, Veo, Workflow Settings)
# ---------------------------------------------------------------------------


def test_dto_validation_for_brand_assets_and_generation_flags():
    with pytest.raises(ValidationError):
        UpdateBrandAssetDto(
            role=BrandAssetRoleEnum.PRODUCT, is_primary_logo=True
        )

    # ImportBrandAssetDto auto-promotes role='logo' when is_primary_logo=True
    imported = ImportBrandAssetDto(
        source_type="source_asset",
        source_id=5,
        role=BrandAssetRoleEnum.STYLE_REFERENCE,
        is_primary_logo=True,
    )
    assert imported.role == BrandAssetRoleEnum.LOGO
    assert imported.is_primary_logo is True

    with pytest.raises(ValidationError):
        CreateImagenDto(
            prompt="Hero bottle",
            workspace_id=1,
            use_brand_guidelines=False,
            include_brand_reference_assets=True,
        )

    with pytest.raises(ValidationError):
        CreateImagenDto(
            prompt="Hero bottle",
            workspace_id=1,
            use_brand_guidelines=True,
            include_brand_reference_assets=False,
            brand_asset_ids=[1],
        )

    ok_img = CreateImagenDto(
        prompt="Hero bottle",
        workspace_id=1,
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
        aspect_ratio=AspectRatioEnum.RATIO_1_1,
        use_brand_guidelines=True,
        include_brand_reference_assets=True,
        brand_asset_ids=[1, 2],
    )
    assert ok_img.brand_asset_ids == [1, 2]

    with pytest.raises(ValidationError):
        CreateVeoDto(
            prompt="Product pan",
            workspace_id=1,
            use_brand_guidelines=False,
            include_brand_reference_assets=True,
        )

    with pytest.raises(ValidationError):
        ImageSettings(
            brand_guidelines=False, include_brand_reference_assets=True
        )
    with pytest.raises(ValidationError):
        ImageSettings(
            brand_guidelines=True,
            include_brand_reference_assets=False,
            brand_asset_ids=[3],
        )
    with pytest.raises(ValidationError):
        GenerateVideoSettings(
            brand_guidelines=False, include_brand_reference_assets=True
        )
    with pytest.raises(ValidationError):
        GenerateVideoSettings(
            brand_guidelines=True,
            include_brand_reference_assets=False,
            brand_asset_ids=[3],
        )


# ---------------------------------------------------------------------------
# 4. BrandGuidelineService asset CRUD & cap tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_upload_update_delete_brand_asset_service():
    kit = BrandGuidelineModel(
        id=10,
        name="Acme Brand",
        workspace_id=5,
        status=JobStatusEnum.COMPLETED,
    )
    ws = SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE, owner_id=1)

    repo = MagicMock()
    repo.db = MagicMock()
    repo.get_by_id = AsyncMock(return_value=kit)
    repo.count_assets_for_guideline = AsyncMock(return_value=0)
    created_asset = _make_asset(
        101,
        guideline_id=10,
        role=BrandAssetRoleEnum.LOGO,
        is_primary_logo=True,
    )
    repo.create_asset = AsyncMock(return_value=created_asset)
    updated_asset = _make_asset(
        101,
        guideline_id=10,
        role=BrandAssetRoleEnum.PRODUCT,
        is_primary_logo=False,
    )
    repo.update_asset = AsyncMock(return_value=updated_asset)
    repo.delete_asset = AsyncMock(return_value=created_asset)
    repo.count_uri_references = AsyncMock(return_value=0)

    ws_repo = MagicMock()
    ws_repo.get_by_id = AsyncMock(return_value=ws)
    ws_repo.get_scope = AsyncMock(return_value=WorkspaceScopeEnum.PRIVATE)
    ws_repo.is_member = AsyncMock(return_value=True)
    ws_repo.get_member_role = AsyncMock(return_value=None)

    gcs = MagicMock()
    gcs.upload_bytes_to_gcs.side_effect = [
        "gs://bucket/brand-guidelines/ws-5/assets/101.png",
        "gs://bucket/brand-guidelines/ws-5/assets/101_thumb.webp",
    ]
    gcs.delete_blob_from_uri = MagicMock()
    iam = MagicMock()
    iam.generate_presigned_url.side_effect = lambda uri: f"https://signed/{uri}"

    svc = BrandGuidelineService(
        repo=repo,
        gcs_service=gcs,
        gemini_service=MagicMock(),
        workspace_repo=ws_repo,
        iam_signer_credentials=iam,
    )
    user = _make_user(1)

    uploaded = await svc.upload_brand_asset(
        guideline_id=10,
        file_bytes=_make_png_bytes(),
        filename="acme-logo.png",
        role=BrandAssetRoleEnum.LOGO,
        is_primary_logo=True,
        notes="Primary mark",
        current_user=user,
    )
    assert uploaded.id == 101
    assert uploaded.is_primary_logo is True
    assert uploaded.presigned_url.startswith("https://signed/")

    patched = await svc.update_brand_asset(
        guideline_id=10,
        asset_id=101,
        dto=UpdateBrandAssetDto(role=BrandAssetRoleEnum.PRODUCT),
        current_user=user,
    )
    assert patched.role == BrandAssetRoleEnum.PRODUCT
    assert patched.is_primary_logo is False

    await svc.delete_brand_asset(
        guideline_id=10, asset_id=101, current_user=user
    )
    repo.delete_asset.assert_awaited_once_with(10, 101)
    assert gcs.delete_blob_from_uri.call_count == 2


@pytest.mark.asyncio
async def test_upload_brand_asset_enforces_100_asset_cap():
    kit = BrandGuidelineModel(
        id=10, name="Full Kit", workspace_id=5, status=JobStatusEnum.COMPLETED
    )
    ws = SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE, owner_id=1)
    repo = MagicMock()
    repo.get_by_id = AsyncMock(return_value=kit)
    repo.count_assets_for_guideline = AsyncMock(
        return_value=MAX_BRAND_ASSETS_PER_KIT
    )
    ws_repo = MagicMock()
    ws_repo.get_by_id = AsyncMock(return_value=ws)
    ws_repo.get_scope = AsyncMock(return_value=WorkspaceScopeEnum.PRIVATE)
    ws_repo.is_member = AsyncMock(return_value=True)
    ws_repo.get_member_role = AsyncMock(return_value=None)

    svc = BrandGuidelineService(
        repo=repo,
        gcs_service=MagicMock(),
        gemini_service=MagicMock(),
        workspace_repo=ws_repo,
        iam_signer_credentials=MagicMock(),
    )
    with pytest.raises(HTTPException) as exc:
        await svc.upload_brand_asset(
            guideline_id=10,
            file_bytes=_make_png_bytes(),
            filename="extra.png",
            role=BrandAssetRoleEnum.PRODUCT,
            is_primary_logo=False,
            notes=None,
            current_user=_make_user(1),
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_list_bulk_update_bulk_delete_pin_cap_and_lean_catalogue():
    kit = BrandGuidelineModel(
        id=10, name="Large Kit", workspace_id=5, status=JobStatusEnum.COMPLETED
    )
    ws = SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE, owner_id=1)
    # 10 assets: 1 primary logo, 5 pinned products, 4 style references
    assets = [
        _make_asset(
            1,
            role=BrandAssetRoleEnum.LOGO,
            is_primary_logo=True,
            filename="primary-logo.png",
            notes="Hero lockup",
        ),
        *[
            _make_asset(
                i,
                role=BrandAssetRoleEnum.PRODUCT,
                is_pinned=True,
                display_order=i,
                filename=f"bottle-{i}.png",
                notes="Hero packshot",
            )
            for i in range(2, 2 + MAX_PINNED_BRAND_ASSETS)
        ],
        *[
            _make_asset(
                i,
                role=BrandAssetRoleEnum.STYLE_REFERENCE,
                is_pinned=False,
                display_order=i,
                filename=f"mood-{i}.png",
                notes="Warm studio",
            )
            for i in range(7, 11)
        ],
    ]

    repo = MagicMock()
    repo.db = MagicMock()
    repo.get_by_id = AsyncMock(return_value=kit)
    repo.get_asset_by_id = AsyncMock(return_value=assets[-1])
    repo.list_assets_for_guideline = AsyncMock(return_value=assets)
    repo.list_assets_for_guidelines = AsyncMock(return_value={10: assets})
    repo.query = AsyncMock(
        return_value=SimpleNamespace(
            data=[kit], count=1, page=1, page_size=20, total_pages=1
        )
    )
    repo.count_children_by_parent_ids = AsyncMock(return_value={10: 0})
    repo.bulk_update_assets = AsyncMock(return_value=[assets[-1]])
    repo.bulk_delete_assets = AsyncMock(return_value=[assets[-1]])
    repo.count_uri_references = AsyncMock(return_value=0)

    ws_repo = MagicMock()
    ws_repo.get_by_id = AsyncMock(return_value=ws)
    ws_repo.get_scope = AsyncMock(return_value=WorkspaceScopeEnum.PRIVATE)
    ws_repo.is_member = AsyncMock(return_value=True)
    ws_repo.get_member_role = AsyncMock(return_value=None)

    gcs = MagicMock()
    gcs.delete_blob_from_uri = MagicMock()
    iam = MagicMock()
    iam.generate_presigned_url.side_effect = lambda uri: f"https://signed/{uri}"

    svc = BrandGuidelineService(
        repo=repo,
        gcs_service=gcs,
        gemini_service=MagicMock(),
        workspace_repo=ws_repo,
        iam_signer_credentials=iam,
    )
    user = _make_user(1)

    # 1. Searchable & paginated list_brand_assets
    listed = await svc.list_brand_assets(
        guideline_id=10,
        current_user=user,
        role=BrandAssetRoleEnum.PRODUCT,
        q="bottle",
        limit=2,
        offset=1,
    )
    assert listed.total == MAX_PINNED_BRAND_ASSETS
    assert len(listed.data) == 2
    assert listed.counts_by_role["logo"] == 1
    assert listed.counts_by_role["product"] == MAX_PINNED_BRAND_ASSETS
    assert listed.counts_by_role["style_reference"] == 4

    # 2. Enforces 5-pin cap on single update and bulk update
    with pytest.raises(HTTPException) as exc_pin:
        await svc.update_brand_asset(
            guideline_id=10,
            asset_id=assets[-1].id,
            dto=UpdateBrandAssetDto(is_pinned=True),
            current_user=user,
        )
    assert exc_pin.value.status_code == 400

    with pytest.raises(HTTPException) as exc_bulk_pin:
        await svc.bulk_update_brand_assets(
            guideline_id=10,
            dto=BulkUpdateBrandAssetsDto(
                asset_ids=[assets[-1].id], is_pinned=True
            ),
            current_user=user,
        )
    assert exc_bulk_pin.value.status_code == 400

    # 3. Valid bulk update (role change) & bulk delete with GCS cleanup
    updated = await svc.bulk_update_brand_assets(
        guideline_id=10,
        dto=BulkUpdateBrandAssetsDto(
            asset_ids=[assets[-1].id], role=BrandAssetRoleEnum.PRODUCT
        ),
        current_user=user,
    )
    assert len(updated) == 1
    deleted_count = await svc.bulk_delete_brand_assets(
        guideline_id=10,
        dto=BulkDeleteBrandAssetsDto(asset_ids=[assets[-1].id]),
        current_user=user,
    )
    assert deleted_count == 1
    assert gcs.delete_blob_from_uri.call_count == 2

    # 4. Lean catalogue slices visual_assets preview to 6 while reporting exact visual_asset_count
    catalogue = await svc.list_guidelines_for_workspace(
        workspace_id=5, current_user=user
    )
    assert len(catalogue.data) == 1
    assert catalogue.data[0].visual_asset_count == 10
    assert len(catalogue.data[0].visual_assets) == 6
    assert catalogue.data[0].primary_logo is not None
    assert catalogue.data[0].primary_logo.id == 1


# ---------------------------------------------------------------------------
# 5. Pre-flight & worker brand asset resolution tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ensure_can_use_brand_assets_validates_selection_and_slots():
    kit = BrandGuidelineModel(
        id=10, name="Acme", workspace_id=5, status=JobStatusEnum.COMPLETED
    )
    a1 = _make_asset(
        1, guideline_id=10, role=BrandAssetRoleEnum.LOGO, is_primary_logo=True
    )
    a2 = _make_asset(
        2, guideline_id=10, role=BrandAssetRoleEnum.PRODUCT, display_order=1
    )

    mock_repo = MagicMock()
    mock_repo.get_by_id = AsyncMock(return_value=kit)
    mock_repo.list_assets_for_guidelines = AsyncMock(
        return_value={10: [a1, a2]}
    )
    mock_ws_auth = MagicMock()
    mock_ws_auth.authorize = AsyncMock(
        return_value=SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE)
    )

    with (
        patch(
            "src.workspaces.generation_workspace.WorkspaceAuth",
            return_value=mock_ws_auth,
        ),
        patch(
            "src.brand_guidelines.repository.brand_guideline_repository.BrandGuidelineRepository",
            return_value=mock_repo,
        ),
    ):
        # Valid explicit selection fits within remaining slots (2)
        await ensure_can_use_brand_assets(
            MagicMock(),
            _make_user(1),
            brand_guideline_id=10,
            brand_workspace_id=5,
            brand_asset_ids=[1, 2],
            max_remaining_slots=2,
        )

        # Exceeding remaining slots -> 400
        with pytest.raises(HTTPException) as exc_slots:
            await ensure_can_use_brand_assets(
                MagicMock(),
                _make_user(1),
                brand_guideline_id=10,
                brand_workspace_id=5,
                brand_asset_ids=[1, 2],
                max_remaining_slots=1,
            )
        assert exc_slots.value.status_code == 400

        # Foreign/non-existent asset ID -> 400
        with pytest.raises(HTTPException) as exc_foreign:
            await ensure_can_use_brand_assets(
                MagicMock(),
                _make_user(1),
                brand_guideline_id=10,
                brand_workspace_id=5,
                brand_asset_ids=[999],
                max_remaining_slots=3,
            )
        assert exc_foreign.value.status_code == 400


def test_build_brand_assets_prompt_note_formats_roles_and_notes():
    a1 = _make_asset(1, role=BrandAssetRoleEnum.LOGO, is_primary_logo=True)
    a2 = _make_asset(2, role=BrandAssetRoleEnum.PRODUCT)
    note = GeminiService.build_brand_assets_prompt_note([a1, a2])
    assert "brand visual references" in note
    assert "primary brand logo" in note
    assert "brand product" in note
    assert GeminiService.build_brand_assets_prompt_note([]) == ""


def test_vector_pdf_page_selection_render_crop_and_gemini_fallback():
    assert select_vector_asset_pages(b"") == []
    assert select_vector_asset_pages(b"not-a-pdf") == []

    # Build a 1-page PDF with a crisp colored logo rectangle on a white canvas
    canvas = Image.new("RGB", (600, 800), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((60, 80, 420, 230), fill=(0, 88, 163))
    draw.ellipse((80, 95, 400, 215), fill=(255, 219, 0))
    # Add a detached caption sliver right below the logo box
    draw.rectangle((100, 245, 360, 260), fill=(40, 40, 40))
    pdf_buf = BytesIO()
    canvas.save(pdf_buf, format="PDF")
    pdf_bytes = pdf_buf.getvalue()

    pages = select_vector_asset_pages(pdf_bytes)
    assert pages == [1]

    rendered = render_pdf_pages_for_vector_extraction(pdf_bytes, pages)
    assert len(rendered) == 1
    assert rendered[0].page_number == 1

    # Invalid/full-page crop boxes are rejected
    bad_crop = VectorPdfAssetCrop(
        page_number=1,
        box_2d=[0, 0, 990, 990],
        role="logo",
        is_primary_logo=True,
        label="Full Page",
    )
    assert crop_vector_asset_from_page(rendered[0], bad_crop) is None

    # Valid Gemini spatial detection extracts & deduplicates cleanly
    fake_payload = VectorPdfAssetsPayload(
        assets=[
            VectorPdfAssetCrop(
                page_number=1,
                box_2d=[95, 95, 295, 710],
                role="logo",
                is_primary_logo=True,
                label="Hero Logo",
                notes="Primary mark",
            ),
            VectorPdfAssetCrop(
                page_number=1,
                box_2d=[95, 95, 295, 710],
                role="logo",
                is_primary_logo=True,
                label="Duplicate Hero Logo",
            ),
        ]
    )
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = SimpleNamespace(
        parsed=fake_payload
    )

    cropped_assets, count = extract_vector_assets_from_pdf_with_gemini(
        pdf_bytes,
        brand_name="Test Brand",
        visual_style_summary="Clean blue and yellow",
        genai_client=fake_client,
        model_name="gemini-2.5-flash",
    )
    assert count == 1
    assert len(cropped_assets) == 1
    assert cropped_assets[0].is_primary_logo is True
    assert cropped_assets[0].role == "logo"
    assert cropped_assets[0].width > 100
    assert cropped_assets[0].height > 50

    # Non-blocking on Gemini errors
    failing_client = MagicMock()
    failing_client.models.generate_content.side_effect = RuntimeError("boom")
    empty_assets, count_err = extract_vector_assets_from_pdf_with_gemini(
        pdf_bytes,
        brand_name="Test Brand",
        visual_style_summary=None,
        genai_client=failing_client,
        model_name="gemini-2.5-flash",
    )
    assert empty_assets == []
    assert count_err == 1


def test_curate_pdf_candidates_batches_and_respects_allow_primary_logo():
    raw = _make_png_bytes(220, 140)
    candidates = [
        ExtractedPdfImageCandidate(
            candidate_index=i,
            content_hash=f"hash-{i}",
            raw_bytes=raw,
            curation_preview_bytes=raw,
            curation_preview_mime="image/png",
            width=220,
            height=140,
            has_alpha=False,
            first_page=i + 1,
        )
        for i in range(4)
    ]

    fake_client = MagicMock()
    fake_client.models.generate_content.side_effect = [
        SimpleNamespace(
            parsed=CuratedPdfAssetsPayload(
                assets=[
                    CuratedPdfAssetSelection(
                        candidate_index=0,
                        role="logo",
                        is_primary_logo=True,
                        label="Logo A",
                    ),
                    CuratedPdfAssetSelection(
                        candidate_index=1,
                        role="product",
                        is_primary_logo=False,
                        label="Product B",
                    ),
                ]
            )
        ),
        SimpleNamespace(
            parsed=CuratedPdfAssetsPayload(
                assets=[
                    CuratedPdfAssetSelection(
                        candidate_index=2,
                        role="logo",
                        is_primary_logo=True,
                        label="Logo C",
                    ),
                    CuratedPdfAssetSelection(
                        candidate_index=3,
                        role="style_reference",
                        is_primary_logo=False,
                        label="Style D",
                    ),
                ]
            )
        ),
    ]

    curated = curate_pdf_candidates_with_gemini(
        candidates,
        brand_name="Acme",
        visual_style_summary=None,
        genai_client=fake_client,
        model_name="gemini-2.5-flash",
        max_selected=10,
        allow_primary_logo=False,
        batch_size=2,
    )
    assert fake_client.models.generate_content.call_count == 2
    assert len(curated) == 4
    # Existing primary logo is protected: none of the newly extracted assets become primary
    assert all(not sel.is_primary_logo for _, sel in curated)


@pytest.mark.asyncio
async def test_generate_asset_pdf_upload_url_and_extract_assets_only():
    with pytest.raises(ValidationError):
        ExtractPdfAssetsUploadUrlDto(
            filename="bad.png", content_type="image/png", size=1024
        )

    kit = BrandGuidelineModel(
        id=10,
        name="Acme Core",
        workspace_id=5,
        status=JobStatusEnum.COMPLETED,
    )
    ws = SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE, owner_id=1)
    existing_primary = _make_asset(
        1,
        guideline_id=10,
        role=BrandAssetRoleEnum.LOGO,
        is_primary_logo=True,
    )

    repo = MagicMock()
    repo.db = MagicMock()
    repo.get_by_id = AsyncMock(return_value=kit)
    repo.count_assets_for_guideline = AsyncMock(return_value=1)
    repo.list_assets_for_guideline = AsyncMock(return_value=[existing_primary])

    next_id = 50

    async def _create_asset(model: BrandGuidelineAssetModel):
        nonlocal next_id
        next_id += 1
        return model.model_copy(update={"id": next_id})

    repo.create_asset = AsyncMock(side_effect=_create_asset)

    ws_repo = MagicMock()
    ws_repo.get_by_id = AsyncMock(return_value=ws)
    ws_repo.get_scope = AsyncMock(return_value=WorkspaceScopeEnum.PRIVATE)
    ws_repo.is_member = AsyncMock(return_value=True)
    ws_repo.get_member_role = AsyncMock(return_value=None)

    gcs = MagicMock()
    gcs.bucket_name = "test-bucket"
    gcs.get_blob_size.return_value = 4096
    gcs.download_bytes_from_gcs.return_value = b"%PDF-1.4 dummy"
    gcs.delete_blob_from_uri = MagicMock()

    iam = MagicMock()
    iam.generate_v4_upload_signed_url.side_effect = lambda blob, mime, bucket: (
        f"https://upload/{blob}",
        f"gs://{bucket}/{blob}",
    )
    iam.generate_presigned_url.side_effect = lambda uri: f"https://signed/{uri}"

    svc = BrandGuidelineService(
        repo=repo,
        gcs_service=gcs,
        gemini_service=MagicMock(),
        workspace_repo=ws_repo,
        iam_signer_credentials=iam,
    )
    user = _make_user(1)

    # 1. Signed upload URL targets workspace tmp-extract prefix
    url_res = await svc.generate_asset_pdf_upload_url(
        guideline_id=10,
        request_dto=ExtractPdfAssetsUploadUrlDto(
            filename="Packaging_Sheet.pdf",
            content_type="application/pdf",
            size=4096,
        ),
        current_user=user,
    )
    assert url_res.gcs_uri.startswith(
        "gs://test-bucket/brand-guidelines/5/tmp-extract/"
    )

    # 2. Foreign or wrong-prefix URIs are rejected with 400
    with pytest.raises(HTTPException) as exc_bad_uri:
        await svc.extract_brand_assets_from_pdf(
            guideline_id=10,
            dto=ExtractBrandAssetsFromPdfDto(
                gcs_uri="gs://test-bucket/brand-guidelines/5/uploads/abc/file.pdf"
            ),
            current_user=user,
        )
    assert exc_bad_uri.value.status_code == 400

    # 3. Valid extraction appends assets, protects existing primary logo, and cleans up temp PDF
    extracted_stub = [
        _make_asset(
            0,
            guideline_id=10,
            role=BrandAssetRoleEnum.PRODUCT,
            is_primary_logo=False,
            display_order=1,
            filename="bottle.png",
            origin=BrandAssetOriginEnum.PDF_EXTRACTED,
        ),
    ]
    with patch(
        "src.brand_guidelines.brand_guideline_service._extract_and_upload_pdf_visual_assets_with_stats",
        new=AsyncMock(return_value=(extracted_stub, 0)),
    ) as mock_extract:
        res = await svc.extract_brand_assets_from_pdf(
            guideline_id=10,
            dto=ExtractBrandAssetsFromPdfDto(
                gcs_uri=url_res.gcs_uri,
                original_filename="Packaging_Sheet.pdf",
            ),
            current_user=user,
        )
        assert res.extracted_count == 1
        assert len(res.added_assets) == 1
        assert res.added_assets[0].original_filename == "bottle.png"
        assert res.added_assets[0].is_primary_logo is False
        assert mock_extract.await_args.kwargs["allow_primary_logo"] is False
        assert mock_extract.await_args.kwargs["asset_only_mode"] is True
        assert (
            mock_extract.await_args.kwargs["max_assets"]
            == MAX_BRAND_ASSETS_PER_KIT - 1
        )
        gcs.delete_blob_from_uri.assert_called_once_with(url_res.gcs_uri)

    # 4. Oversized PDF (>50MB) is rejected by DTO and by pre-download GCS blob size check
    with pytest.raises(ValidationError):
        ExtractPdfAssetsUploadUrlDto(
            filename="huge.pdf",
            content_type="application/pdf",
            size=MAX_ASSET_PDF_UPLOAD_BYTES + 1,
        )

    gcs.get_blob_size.return_value = MAX_ASSET_PDF_UPLOAD_BYTES + 1024
    gcs.download_bytes_from_gcs.reset_mock()
    gcs.delete_blob_from_uri.reset_mock()
    with pytest.raises(HTTPException) as exc_oversized:
        await svc.extract_brand_assets_from_pdf(
            guideline_id=10,
            dto=ExtractBrandAssetsFromPdfDto(gcs_uri=url_res.gcs_uri),
            current_user=user,
        )
    assert exc_oversized.value.status_code == 413
    gcs.download_bytes_from_gcs.assert_not_called()
    gcs.delete_blob_from_uri.assert_called_once_with(url_res.gcs_uri)


@pytest.mark.asyncio
async def test_empty_brand_asset_ids_stays_empty_and_never_becomes_auto():
    img_dto = CreateImagenDto(
        prompt="Clean studio shot",
        workspace_id=1,
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
        aspect_ratio=AspectRatioEnum.RATIO_1_1,
        use_brand_guidelines=True,
        include_brand_reference_assets=True,
        brand_asset_ids=[],
    )
    assert img_dto.brand_asset_ids == []

    veo_dto = CreateVeoDto(
        prompt="Product pan",
        workspace_id=1,
        use_brand_guidelines=True,
        include_brand_reference_assets=True,
        brand_asset_ids=[],
    )
    assert veo_dto.brand_asset_ids == []

    img_settings = ImageSettings(
        brand_guidelines=True,
        include_brand_reference_assets=True,
        brand_asset_ids=[],
    )
    assert img_settings.brand_asset_ids == []

    vid_settings = GenerateVideoSettings(
        model="veo-3.1-generate-001",
        brand_guidelines=True,
        include_brand_reference_assets=True,
        brand_asset_ids=[],
    )
    assert vid_settings.brand_asset_ids == []

    kit = BrandGuidelineModel(
        id=10, name="Acme", workspace_id=5, status=JobStatusEnum.COMPLETED
    )
    a1 = _make_asset(1, role=BrandAssetRoleEnum.STYLE_REFERENCE)
    a2 = _make_asset(2, role=BrandAssetRoleEnum.PRODUCT, is_pinned=True)
    a3 = _make_asset(3, role=BrandAssetRoleEnum.LOGO, is_primary_logo=True)
    repo = MagicMock()
    repo.get_by_id = AsyncMock(return_value=kit)
    repo.list_assets_for_guidelines = AsyncMock(return_value={10: [a1, a2, a3]})

    # Explicit empty list -> 0 assets (NOT Auto!)
    empty_resolved = (
        await GeminiService.resolve_brand_visual_assets_for_workspace(
            repo,
            workspace_id=5,
            guideline_id=10,
            brand_asset_ids=[],
            max_assets=14,
        )
    )
    assert empty_resolved == []

    # None -> Auto ordered Primary -> Pinned -> rest
    auto_resolved = (
        await GeminiService.resolve_brand_visual_assets_for_workspace(
            repo,
            workspace_id=5,
            guideline_id=10,
            brand_asset_ids=None,
            max_assets=14,
        )
    )
    assert [a.id for a in auto_resolved] == [3, 2, 1]


@pytest.mark.asyncio
async def test_detach_preserves_pins_and_cleans_up_dropped_child_blobs():
    parent = BrandGuidelineModel(
        id=10, name="Core", workspace_id=5, status=JobStatusEnum.COMPLETED
    )
    child = BrandGuidelineModel(
        id=20,
        name="Sub",
        workspace_id=5,
        parent_guideline_id=10,
        inheritance_modes={},  # visual_assets defaults to 'inherit'
        status=JobStatusEnum.COMPLETED,
    )
    parent_primary = _make_asset(
        1,
        guideline_id=10,
        role=BrandAssetRoleEnum.LOGO,
        is_primary_logo=True,
        gcs_uri="gs://b/p-logo.png",
    )
    parent_pinned = _make_asset(
        2,
        guideline_id=10,
        role=BrandAssetRoleEnum.PRODUCT,
        is_pinned=True,
        gcs_uri="gs://b/p-prod.png",
    )
    hidden_child_asset = _make_asset(
        9,
        guideline_id=20,
        role=BrandAssetRoleEnum.STYLE_REFERENCE,
        gcs_uri="gs://b/hidden-child.png",
    )

    ws = SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE, owner_id=1)
    repo = MagicMock()
    repo.get_by_id = AsyncMock(
        side_effect=lambda gid: child if gid == 20 else parent
    )
    repo.list_assets_for_guidelines = AsyncMock(
        return_value={
            20: [hidden_child_asset],
            10: [parent_primary, parent_pinned],
        }
    )
    detached_model = child.model_copy(
        update={"parent_guideline_id": None, "inheritance_modes": {}}
    )
    repo.update = AsyncMock(return_value=detached_model)
    repo.replace_assets_for_guideline = AsyncMock(return_value=[])
    repo.count_uri_references = AsyncMock(return_value=0)
    repo.count_children = AsyncMock(return_value=0)

    ws_repo = MagicMock()
    ws_repo.get_by_id = AsyncMock(return_value=ws)
    ws_repo.get_scope = AsyncMock(return_value=WorkspaceScopeEnum.PRIVATE)
    ws_repo.is_member = AsyncMock(return_value=True)
    ws_repo.get_member_role = AsyncMock(return_value=None)

    gcs = MagicMock()
    gcs.download_bytes_from_gcs.return_value = _make_png_bytes(160, 120)
    gcs.upload_bytes_to_gcs.side_effect = (
        lambda _b, destination_blob_name, mime_type: f"gs://b/{destination_blob_name}"
    )
    gcs.delete_blob_from_uri = MagicMock()

    iam = MagicMock()
    iam.generate_presigned_url.side_effect = lambda uri: f"https://signed/{uri}"

    svc = BrandGuidelineService(
        repo=repo,
        gcs_service=gcs,
        gemini_service=MagicMock(),
        workspace_repo=ws_repo,
        iam_signer_credentials=iam,
    )
    await svc.detach_guideline(20, _make_user(1))

    saved_assets = repo.replace_assets_for_guideline.await_args.args[1]
    assert len(saved_assets) == 2
    assert saved_assets[0].is_primary_logo is True
    assert saved_assets[0].is_pinned is False
    assert saved_assets[1].is_pinned is True

    # Dropped hidden child asset's main & thumbnail blobs were cleaned up
    deleted_uris = {
        call.args[0] for call in gcs.delete_blob_from_uri.call_args_list
    }
    assert hidden_child_asset.gcs_uri in deleted_uris
    assert hidden_child_asset.thumbnail_gcs_uri in deleted_uris


def test_normalize_image_rejects_above_40mp_without_mutating_pillow_global():
    original_limit = Image.MAX_IMAGE_PIXELS

    class _FakeOversizedImage:
        size = (7000, 6000)  # 42 MP (between 40 MP and 80 MP)
        format = "PNG"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def load(self):
            raise AssertionError("load() must not be called for >40 MP images")

    with patch(
        "src.brand_guidelines.pdf_asset_extractor.Image.open",
        return_value=_FakeOversizedImage(),
    ):
        with pytest.raises(ValueError, match="40 megapixels"):
            normalize_and_thumbnail_image(b"fake-42mp-bytes")

    assert Image.MAX_IMAGE_PIXELS == original_limit


@pytest.mark.asyncio
async def test_import_brand_asset_enforces_pin_cap_and_clears_primary_pin():
    # DTO clears is_pinned when is_primary_logo=True
    primary_dto = ImportBrandAssetDto(
        source_type="source_asset",
        source_id=42,
        role=BrandAssetRoleEnum.PRODUCT,
        is_primary_logo=True,
        is_pinned=True,
    )
    assert primary_dto.role == BrandAssetRoleEnum.LOGO
    assert primary_dto.is_pinned is False

    # Service rejects importing a 6th pinned asset
    kit = BrandGuidelineModel(
        id=10, name="Acme", workspace_id=5, status=JobStatusEnum.COMPLETED
    )
    existing_pinned = [
        _make_asset(i, is_pinned=True)
        for i in range(1, MAX_PINNED_BRAND_ASSETS + 1)
    ]
    ws = SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE, owner_id=1)
    repo = MagicMock()
    repo.get_by_id = AsyncMock(return_value=kit)
    repo.count_assets_for_guideline = AsyncMock(
        return_value=len(existing_pinned)
    )
    repo.list_assets_for_guideline = AsyncMock(return_value=existing_pinned)

    ws_repo = MagicMock()
    ws_repo.get_by_id = AsyncMock(return_value=ws)
    ws_repo.get_scope = AsyncMock(return_value=WorkspaceScopeEnum.PRIVATE)
    ws_repo.is_member = AsyncMock(return_value=True)
    ws_repo.get_member_role = AsyncMock(return_value=None)

    svc = BrandGuidelineService(
        repo=repo,
        gcs_service=MagicMock(),
        gemini_service=MagicMock(),
        workspace_repo=ws_repo,
        iam_signer_credentials=MagicMock(),
    )
    with pytest.raises(HTTPException) as exc_info:
        await svc.import_brand_asset_from_gallery(
            10,
            ImportBrandAssetDto(
                source_type="source_asset",
                source_id=99,
                role=BrandAssetRoleEnum.PRODUCT,
                is_pinned=True,
            ),
            _make_user(1),
        )
    assert exc_info.value.status_code == 400
    assert f"at most {MAX_PINNED_BRAND_ASSETS}" in exc_info.value.detail


@pytest.mark.asyncio
async def test_bulk_update_counts_demoted_primary_logo_toward_pin_cap():
    kit = BrandGuidelineModel(
        id=10, name="Acme", workspace_id=5, status=JobStatusEnum.COMPLETED
    )
    primary_logo = _make_asset(
        1, role=BrandAssetRoleEnum.LOGO, is_primary_logo=True
    )
    pinned_others = [
        _make_asset(i, is_pinned=True)
        for i in range(2, MAX_PINNED_BRAND_ASSETS + 2)
    ]
    ws = SimpleNamespace(id=5, scope=WorkspaceScopeEnum.PRIVATE, owner_id=1)
    repo = MagicMock()
    repo.get_by_id = AsyncMock(return_value=kit)
    repo.list_assets_for_guideline = AsyncMock(
        return_value=[primary_logo, *pinned_others]
    )

    ws_repo = MagicMock()
    ws_repo.get_by_id = AsyncMock(return_value=ws)
    ws_repo.get_scope = AsyncMock(return_value=WorkspaceScopeEnum.PRIVATE)
    ws_repo.is_member = AsyncMock(return_value=True)
    ws_repo.get_member_role = AsyncMock(return_value=None)

    svc = BrandGuidelineService(
        repo=repo,
        gcs_service=MagicMock(),
        gemini_service=MagicMock(),
        workspace_repo=ws_repo,
        iam_signer_credentials=MagicMock(),
    )
    # Demoting primary logo to 'product' while pinning it would create a 6th pin
    with pytest.raises(HTTPException) as exc_info:
        await svc.bulk_update_brand_assets(
            10,
            BulkUpdateBrandAssetsDto(
                asset_ids=[1],
                role=BrandAssetRoleEnum.PRODUCT,
                is_pinned=True,
            ),
            _make_user(1),
        )
    assert exc_info.value.status_code == 400
    assert f"at most {MAX_PINNED_BRAND_ASSETS}" in exc_info.value.detail
