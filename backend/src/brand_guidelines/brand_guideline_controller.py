# Copyright 2025 Google LLC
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


from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)

from src.auth.auth_guard import RoleChecker, get_current_user
from src.brand_guidelines.brand_guideline_service import BrandGuidelineService
from src.brand_guidelines.dto.brand_guideline_asset_dto import (
    BulkDeleteBrandAssetsDto,
    BulkUpdateBrandAssetsDto,
    ExtractBrandAssetsFromPdfDto,
    ExtractPdfAssetsUploadUrlDto,
    ImportBrandAssetDto,
    UpdateBrandAssetDto,
)
from src.brand_guidelines.dto.brand_guideline_editor_dto import (
    CreateManualBrandGuidelineDto,
    UpdateBrandGuidelineDto,
)
from src.brand_guidelines.dto.brand_guideline_response_dto import (
    BrandGuidelineAssetListResponseDto,
    BrandGuidelineAssetResponseDto,
    BrandGuidelineResponseDto,
    ExtractBrandAssetsFromPdfResponseDto,
)
from src.brand_guidelines.dto.finalize_upload_dto import FinalizeUploadDto
from src.brand_guidelines.dto.generate_upload_url_dto import (
    GenerateUploadUrlDto,
    GenerateUploadUrlResponseDto,
)
from src.brand_guidelines.pdf_asset_extractor import (
    MAX_BRAND_ASSET_UPLOAD_BYTES,
)
from src.brand_guidelines.schema.brand_guideline_model import BrandAssetRoleEnum
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.schema.media_item_model import JobStatusEnum
from src.users.user_model import UserModel, UserRoleEnum

MAX_UPLOAD_SIZE_BYTES = 500 * 1024 * 1024  # 500 MB

# Define role checkers for convenience
user_only = Depends(
    RoleChecker(allowed_roles=[UserRoleEnum.USER, UserRoleEnum.ADMIN])
)

router = APIRouter(
    prefix="/api/brand-guidelines",
    tags=["Brand Guidelines"],
    dependencies=[user_only],
)


@router.post(
    "/generate-upload-url",
    response_model=GenerateUploadUrlResponseDto,
    summary="Get a Signed URL for Direct PDF Upload",
)
async def generate_upload_url(
    request_dto: GenerateUploadUrlDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Generates a secure, short-lived URL that the client can use to upload a
    brand guideline PDF directly to Google Cloud Storage.
    """

    if not request_dto.content_type == "application/pdf":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must be a PDF.",
        )
    if request_dto.size > MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File is too large. Maximum size is {MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)}MB.",
        )

    return await service.generate_signed_upload_url(
        request_dto=request_dto,
        current_user=current_user,
    )


@router.post(
    "/finalize-upload",
    response_model=BrandGuidelineResponseDto,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Finalize Upload and Start Processing",
)
async def finalize_upload_and_process(
    request: Request,
    request_dto: FinalizeUploadDto,
    service: BrandGuidelineService = Depends(),
    current_user: UserModel = Depends(get_current_user),
):
    """This endpoint is called *after* the client has successfully uploaded the
    PDF to the GCS signed URL.

    It creates the placeholder document in Firestore and triggers the
    asynchronous background job to process the PDF from GCS.
    """
    executor = request.app.state.executor

    return await service.start_brand_guideline_processing_job(
        name=request_dto.name,
        workspace_id=request_dto.workspace_id,
        gcs_uri=request_dto.gcs_uri,
        original_filename=request_dto.original_filename,
        current_user=current_user,
        executor=executor,
        description=request_dto.description,
        category=request_dto.category,
        tags=request_dto.tags,
        is_default=request_dto.is_default,
        replace_guideline_id=request_dto.replace_guideline_id,
        parent_guideline_id=request_dto.parent_guideline_id,
        inheritance_modes=request_dto.inheritance_modes,
    )


@router.post(
    "/manual",
    response_model=BrandGuidelineResponseDto,
    status_code=status.HTTP_201_CREATED,
    summary="Create a Brand Guideline Manually",
)
async def create_manual_brand_guideline(
    request_dto: CreateManualBrandGuidelineDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Creates a completed brand guideline directly without uploading a PDF."""
    return await service.create_manual_guideline(
        dto=request_dto,
        current_user=current_user,
    )


@router.get(
    "/workspace/{workspace_id}/catalogue",
    response_model=PaginationResponseDto[BrandGuidelineResponseDto],
    summary="List the Brand Guidelines Catalogue for a Shared Workspace",
)
async def list_workspace_brand_guidelines(
    workspace_id: int,
    q: str | None = Query(default=None, max_length=200),
    category: str | None = Query(default=None, max_length=64),
    status_filter: JobStatusEnum | None = Query(default=None, alias="status"),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Lists all brand guidelines in a shared workspace catalogue."""
    return await service.list_guidelines_for_workspace(
        workspace_id=workspace_id,
        current_user=current_user,
        q=q,
        category=category,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/workspace/{workspace_id}",
    response_model=BrandGuidelineResponseDto,
    summary="Get the Default Brand Guideline for a Workspace",
)
async def get_workspace_brand_guideline(
    workspace_id: int,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Retrieves the default (or latest) brand guideline for a workspace.

    Returns a 404 error if no guideline has been created for the workspace yet.
    """
    guideline = await service.get_guideline_by_workspace_id(
        workspace_id, current_user
    )
    if not guideline:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No brand guideline found for this workspace.",
        )
    return guideline


@router.post(
    "/{guideline_id}/set-default",
    response_model=BrandGuidelineResponseDto,
    summary="Set a Brand Guideline as the Workspace Default",
)
async def set_default_brand_guideline(
    guideline_id: int,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Marks a completed brand guideline as the default kit for its workspace."""
    return await service.set_default_guideline(
        guideline_id=guideline_id,
        current_user=current_user,
    )


@router.post(
    "/{guideline_id}/detach",
    response_model=BrandGuidelineResponseDto,
    summary="Detach a Sub-Guideline into a Standalone Brand Kit",
)
async def detach_brand_guideline(
    guideline_id: int,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Materializes effective inherited rules onto a sub-guideline and removes its parent link."""
    return await service.detach_guideline(
        guideline_id=guideline_id,
        current_user=current_user,
    )


@router.post(
    "/{guideline_id}/assets/upload",
    response_model=BrandGuidelineAssetResponseDto,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a Dedicated Visual Asset to a Brand Guideline",
)
async def upload_brand_guideline_asset(
    guideline_id: int,
    file: UploadFile = File(...),
    role: BrandAssetRoleEnum = Form(default=BrandAssetRoleEnum.STYLE_REFERENCE),
    is_primary_logo: bool = Form(default=False),
    notes: str | None = Form(default=None),
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Uploads an image directly into a completed brand guideline's dedicated storage."""
    # Read bounded bytes (+1) so oversized files fail fast with 413.
    raw_bytes = await file.read(MAX_BRAND_ASSET_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_BRAND_ASSET_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=(
                f"Image exceeds maximum size of "
                f"{MAX_BRAND_ASSET_UPLOAD_BYTES // (1024 * 1024)} MB."
            ),
        )
    return await service.upload_brand_asset(
        guideline_id=guideline_id,
        file_bytes=raw_bytes,
        filename=file.filename or "brand-asset.png",
        role=role,
        is_primary_logo=is_primary_logo,
        notes=notes,
        current_user=current_user,
    )


@router.post(
    "/{guideline_id}/assets/import",
    response_model=BrandGuidelineAssetResponseDto,
    status_code=status.HTTP_201_CREATED,
    summary="Import a Gallery Image into a Brand Guideline",
)
async def import_brand_guideline_asset(
    guideline_id: int,
    request_dto: ImportBrandAssetDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Copies an authorized Gallery SourceAsset or MediaItem into a brand kit."""
    return await service.import_brand_asset_from_gallery(
        guideline_id=guideline_id,
        dto=request_dto,
        current_user=current_user,
    )


@router.get(
    "/{guideline_id}/assets",
    response_model=BrandGuidelineAssetListResponseDto,
    summary="List, Search & Paginate Brand Guideline Visual Assets",
)
async def list_brand_guideline_assets(
    guideline_id: int,
    role: BrandAssetRoleEnum | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    effective: bool = Query(default=False),
    limit: int = Query(default=40, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Returns searchable, role-filterable, paginated visual assets for a kit."""
    return await service.list_brand_assets(
        guideline_id=guideline_id,
        current_user=current_user,
        role=role,
        q=q,
        effective=effective,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{guideline_id}/assets/bulk-update",
    response_model=list[BrandGuidelineAssetResponseDto],
    summary="Bulk Update Brand Guideline Visual Assets",
)
async def bulk_update_brand_guideline_assets(
    guideline_id: int,
    request_dto: BulkUpdateBrandAssetsDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Bulk updates role and/or Auto-selection pin across multiple visual assets."""
    return await service.bulk_update_brand_assets(
        guideline_id=guideline_id,
        dto=request_dto,
        current_user=current_user,
    )


@router.post(
    "/{guideline_id}/assets/extract-pdf/upload-url",
    response_model=GenerateUploadUrlResponseDto,
    summary="Generate Signed Upload URL for Visual-Asset-Only PDF Extraction",
)
async def generate_asset_pdf_upload_url(
    guideline_id: int,
    request_dto: ExtractPdfAssetsUploadUrlDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Mints a temporary GCS v4 PUT URL for uploading a PDF to extract visual assets only."""
    return await service.generate_asset_pdf_upload_url(
        guideline_id=guideline_id,
        request_dto=request_dto,
        current_user=current_user,
    )


@router.post(
    "/{guideline_id}/assets/extract-pdf",
    response_model=ExtractBrandAssetsFromPdfResponseDto,
    summary="Extract Visual Assets Only from a PDF into an Existing Brand Kit",
)
async def extract_brand_assets_from_pdf(
    guideline_id: int,
    request_dto: ExtractBrandAssetsFromPdfDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Extracts logos, products, and style references from a temporary PDF without altering brand text rules."""
    return await service.extract_brand_assets_from_pdf(
        guideline_id=guideline_id,
        dto=request_dto,
        current_user=current_user,
    )


@router.post(
    "/{guideline_id}/assets/bulk-delete",
    summary="Bulk Delete Brand Guideline Visual Assets",
)
async def bulk_delete_brand_guideline_assets(
    guideline_id: int,
    request_dto: BulkDeleteBrandAssetsDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Bulk deletes visual assets from a brand kit and removes unreferenced blobs."""
    deleted_count = await service.bulk_delete_brand_assets(
        guideline_id=guideline_id,
        dto=request_dto,
        current_user=current_user,
    )
    return {"deletedCount": deleted_count}


@router.patch(
    "/{guideline_id}/assets/{asset_id}",
    response_model=BrandGuidelineAssetResponseDto,
    summary="Update a Brand Guideline Visual Asset",
)
async def update_brand_guideline_asset(
    guideline_id: int,
    asset_id: int,
    request_dto: UpdateBrandAssetDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Updates role, primary logo flag, sort order, or notes on a brand visual asset."""
    return await service.update_brand_asset(
        guideline_id=guideline_id,
        asset_id=asset_id,
        dto=request_dto,
        current_user=current_user,
    )


@router.delete(
    "/{guideline_id}/assets/{asset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a Brand Guideline Visual Asset",
)
async def delete_brand_guideline_asset(
    guideline_id: int,
    asset_id: int,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Deletes a brand visual asset and cleans up its GCS blob if unreferenced."""
    await service.delete_brand_asset(
        guideline_id=guideline_id,
        asset_id=asset_id,
        current_user=current_user,
    )


@router.get(
    "/{guideline_id}",
    response_model=BrandGuidelineResponseDto,
    summary="Get a Single Brand Guideline",
)
async def get_single_brand_guideline(
    guideline_id: int,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Retrieves a single brand guideline by its unique ID.

    - Any authenticated user can view global guidelines.
    - Only members of a workspace can view its specific guidelines.
    """
    guideline = await service.get_guideline_by_id(guideline_id, current_user)
    if not guideline:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Brand guideline not found.",
        )
    return guideline


@router.patch(
    "/{guideline_id}",
    response_model=BrandGuidelineResponseDto,
    summary="Update a Brand Guideline Inline",
)
async def update_brand_guideline(
    guideline_id: int,
    request_dto: UpdateBrandGuidelineDto,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Updates metadata and brand content on an existing completed brand guideline."""
    return await service.update_guideline(
        guideline_id=guideline_id,
        dto=request_dto,
        current_user=current_user,
    )


@router.delete(
    "/{guideline_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a Brand Guideline",
)
async def delete_single_brand_guideline(
    guideline_id: int,
    current_user: UserModel = Depends(get_current_user),
    service: BrandGuidelineService = Depends(),
):
    """Deletes a brand guideline and all of its associated assets (e.g., PDF chunks in GCS).

    - Only the workspace owner or a system admin can delete a workspace-specific guideline.
    - Only a system admin can delete a global guideline.
    """
    await service.delete_guideline(
        guideline_id=guideline_id, current_user=current_user
    )
