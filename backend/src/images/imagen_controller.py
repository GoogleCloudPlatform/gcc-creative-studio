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
"""API endpoints for image generation."""


from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi import status as Status

from src.auth.auth_guard import RoleChecker, get_current_user
from src.common.base_dto import AspectRatioEnum
from src.galleries.dto.gallery_response_dto import MediaItemResponse
from src.images.dto.clean_upscale_dto import (
    CleanUpscaleDto,
    CleanUpscaleResponseDto,
)
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.dto.upscale_imagen_dto import UpscaleImagenDto
from src.images.dto.vto_dto import VtoDto
from src.images.imagen_service import ImagenService
from src.images.schema.imagen_result_model import ImageGenerationResult
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    AssetTypeEnum,
)
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.workspace_auth_guard import WorkspaceAuth

# Define role checkers for convenience
user_only = Depends(
    RoleChecker(allowed_roles=[UserRoleEnum.USER, UserRoleEnum.ADMIN])
)

router = APIRouter(
    prefix="/api/images",
    tags=["Google Imagen APIs"],
    responses={404: {"description": "Not found"}},
    dependencies=[user_only],
)


@router.post("/generate-images")
async def generate_images(
    image_request: CreateImagenDto,
    request: Request,
    service: ImagenService = Depends(),
    current_user: UserModel = Depends(get_current_user),
    workspace_auth: WorkspaceAuth = Depends(),
) -> MediaItemResponse | None:
    try:
        # Use our centralized dependency to authorize the user for the workspace
        # before proceeding with the expensive generation job.
        await workspace_auth.authorize(
            workspace_id=image_request.workspace_id,
            user=current_user,
        )

        # Get the executor from the app state
        executor = request.app.state.executor

        return await service.start_image_generation_job(
            request_dto=image_request,
            user=current_user,
            executor=executor,
        )
    except HTTPException as http_exception:
        raise http_exception
    except ValueError as value_error:
        raise HTTPException(
            status_code=Status.HTTP_400_BAD_REQUEST,
            detail=str(value_error),
        ) from value_error
    except Exception as e:
        raise HTTPException(
            status_code=Status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e


@router.post("/generate-images-for-vto")
async def generate_images_vto(
    image_request: VtoDto,
    request: Request,
    service: ImagenService = Depends(),
    current_user: UserModel = Depends(get_current_user),
    workspace_auth: WorkspaceAuth = Depends(),
) -> MediaItemResponse | None:
    """Start an async VTO generation job. Returns immediately with a placeholder."""
    try:
        await workspace_auth.authorize(
            workspace_id=image_request.workspace_id,
            user=current_user,
        )

        # Get the process pool from the application state
        executor = request.app.state.executor

        placeholder_item = await service.start_vto_generation_job(
            request_dto=image_request,
            user=current_user,
            executor=executor,
        )
        return placeholder_item
    except HTTPException as http_exception:
        raise http_exception
    except ValueError as value_error:
        raise HTTPException(
            status_code=Status.HTTP_400_BAD_REQUEST,
            detail=str(value_error),
        ) from value_error
    except Exception as e:
        raise HTTPException(
            status_code=Status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e


@router.post("/upload-upscale", response_model=MediaItemResponse)
async def upload_upscale(
    request: Request,
    file: UploadFile | None = File(None),
    scope: AssetScopeEnum | None = Form(None),
    mime_type: str | None = Form(None, alias="mimeType"),
    source_asset_id: int | None = Form(None, alias="id"),
    media_item_id: int | None = Form(None, alias="mediaItemId"),
    media_index: int = Form(0, alias="mediaIndex", ge=0),
    original_filename: str | None = Form(None, alias="originalFilename"),
    workspace_id: int = Form(alias="workspaceId"),
    aspect_ratio: AspectRatioEnum | None = Form(None, alias="aspectRatio"),
    upscale_factor: str | None = Form(None, alias="upscaleFactor"),
    file_hash: str | None = Form(None, alias="fileHash"),
    asset_type: AssetTypeEnum | None = Form(None, alias="assetType"),
    enhance_input_image: bool | None = Form(None, alias="enhance_input_image"),
    enhance_input_image_camel: bool | None = Form(
        None, alias="enhanceInputImage"
    ),
    image_preservation_factor: float | None = Form(
        None,
        alias="image_preservation_factor",
    ),
    image_preservation_factor_camel: float | None = Form(
        None,
        alias="imagePreservationFactor",
    ),
    folder_id: int | None = Form(None, alias="folderId", gt=0),
    parent_media_item_id: int | None = Form(
        None, alias="parent_media_item_id", gt=0
    ),
    parent_media_item_id_camel: int | None = Form(
        None, alias="parentMediaItemId", gt=0
    ),
    current_user: UserModel = Depends(get_current_user),
    service: ImagenService = Depends(),
    workspace_auth: WorkspaceAuth = Depends(),
) -> MediaItemResponse:

    file_bytes = None
    filename = None
    if file:
        file_bytes = await file.read()
        filename = file.filename
    await workspace_auth.authorize(workspace_id=workspace_id, user=current_user)

    effective_enhance_input_image = (
        enhance_input_image
        if enhance_input_image is not None
        else enhance_input_image_camel
    )
    effective_image_preservation_factor = (
        image_preservation_factor
        if image_preservation_factor is not None
        else image_preservation_factor_camel
    )
    effective_parent_media_item_id = (
        parent_media_item_id
        if parent_media_item_id is not None
        else parent_media_item_id_camel
    )

    executor = request.app.state.executor

    try:
        return await service.start_upload_upscale_job(
            user=current_user,
            executor=executor,
            workspace_id=workspace_id,
            source_asset_id=source_asset_id,
            media_item_id_existing=media_item_id,
            media_index=media_index,
            upscale_factor=upscale_factor,
            aspect_ratio=aspect_ratio,
            asset_type=asset_type,
            file_bytes=file_bytes,
            filename=filename,
            scope=scope,
            mime_type=mime_type,
            enhance_input_image=effective_enhance_input_image,
            image_preservation_factor=effective_image_preservation_factor,
            folder_id=folder_id,
            parent_media_item_id=effective_parent_media_item_id,
        )
    except HTTPException as http_exception:
        raise http_exception
    except ValueError as value_error:
        raise HTTPException(
            status_code=Status.HTTP_400_BAD_REQUEST,
            detail=str(value_error),
        ) from value_error
    except Exception as e:
        raise HTTPException(
            status_code=Status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e


@router.post("/upscale-image")
async def upscale_image(
    image_request: UpscaleImagenDto,
    current_user: UserModel = Depends(get_current_user),
    service: ImagenService = Depends(),
) -> ImageGenerationResult | None:
    try:
        return await service.upscale_image_for_user(
            request_dto=image_request,
            user=current_user,
        )
    except HTTPException as http_exception:
        raise http_exception
    except ValueError as value_error:
        raise HTTPException(
            status_code=Status.HTTP_400_BAD_REQUEST,
            detail=str(value_error),
        ) from value_error
    except Exception as e:
        raise HTTPException(
            status_code=Status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e


async def _run_nb3_endpoint(coro):
    try:
        return await coro
    except HTTPException:
        raise
    except ValueError as value_error:
        raise HTTPException(
            status_code=Status.HTTP_400_BAD_REQUEST,
            detail=str(value_error),
        ) from value_error


@router.post("/clean-upscale", response_model=CleanUpscaleResponseDto)
async def clean_upscale_images(
    upscale_request: CleanUpscaleDto,
    request: Request,
    service: ImagenService = Depends(),
    current_user: UserModel = Depends(get_current_user),
) -> CleanUpscaleResponseDto:
    """Batch upscales 1-14 images via Nano Banana 3 into independent items."""
    return await _run_nb3_endpoint(
        service.start_clean_upscale_job(
            request_dto=upscale_request,
            user=current_user,
            executor=request.app.state.executor,
        )
    )
