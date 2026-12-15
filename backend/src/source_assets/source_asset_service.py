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
"""Service module for source asset operations including uploads, details, and delete."""

import asyncio
import hashlib
import io
import logging
import mimetypes
import os
import shutil
import uuid

from fastapi import Depends, HTTPException, UploadFile, status
from PIL import Image as PILImage
from sqlalchemy import or_, select

from src.auth.iam_signer_credentials_service import IamSignerCredentials
from src.common.base_dto import (
    AspectRatioEnum,
    GenerationModelEnum,
    MimeTypeEnum,
)
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.media_utils import (
    VIDEO_THUMBNAIL_EXT,
    VIDEO_THUMBNAIL_MIME_TYPE,
    extract_youtube_video_id,
    generate_image_thumbnail_bytes,
    generate_image_thumbnail_from_gcs,
    generate_thumbnail,
    generate_video_thumbnail_from_gcs,
    get_video_dimensions,
)
from src.common.schema.media_item_model import MediaItem
from src.common.storage_service import (
    GcsService,
    parse_gcs_uri_for_bucket,
    validate_app_gcs_uri,
)
from src.config.config_service import config_service
from src.images.dto.upscale_imagen_dto import UpscaleImagenDto
from src.images.imagen_service import ImagenService
from src.images.repository.media_item_repository import MediaRepository
from src.lineage.lineage_builder import ExplicitPrimarySpec
from src.lineage.lineage_service import record_lineage_safely
from src.lineage.schema.item_lineage_model import (
    LineageItemTypeEnum,
    LineageRoleEnum,
)
from src.multimodal.gemini_service import GeminiService
from src.source_assets.dto.finalize_upload_dto import (
    FinalizeSourceAssetUploadDto,
)
from src.source_assets.dto.generate_upload_url_dto import (
    GenerateSourceAssetUploadUrlDto,
    GenerateSourceAssetUploadUrlResponseDto,
)
from src.source_assets.dto.source_asset_response_dto import (
    SourceAssetResponseDto,
)
from src.source_assets.dto.source_asset_search_dto import SourceAssetSearchDto
from src.source_assets.dto.vto_assets_response_dto import VtoAssetsResponseDto
from src.source_assets.repository.source_asset_repository import (
    SourceAssetRepository,
)
from src.tags.repository.tags_repository import TagsRepository
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    AssetTypeEnum,
    SourceAsset,
    SourceAssetModel,
)
from src.users.repository.user_repository import UserRepository
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.generation_workspace import (
    ensure_can_reference_inputs,
    ensure_folder_in_workspace,
)
from src.workspaces.repository.workspace_repository import WorkspaceRepository
from src.workspaces.workspace_auth_guard import WorkspaceAuth

logger = logging.getLogger(__name__)
MAX_INLINE_THUMBNAIL_BYTES = 50 * 1024 * 1024


def _sanitize_filename(filename: str | None, default: str = "asset") -> str:
    """Returns a single-segment filename safe for temp files and GCS paths."""
    if not filename:
        return default
    cleaned = "".join(
        " " if (ch.isspace() and ch != " ") else ch
        for ch in filename
        if ord(ch) >= 32
        and not (127 <= ord(ch) <= 159)
        and ch not in {"?", "#"}
    ).replace("\\", "/")
    base = os.path.basename(cleaned).strip()
    if not base or base in {".", ".."}:
        return default
    return base


def _resolve_safe_temp_path(
    temp_dir: str, filename: str | None, default: str = "asset"
) -> tuple[str, str]:
    """Resolves a path strictly inside temp_dir and returns (path, safe_name)."""
    safe_name = _sanitize_filename(filename, default=default)
    resolved_temp_dir = os.path.realpath(temp_dir)
    local_path = os.path.realpath(os.path.join(resolved_temp_dir, safe_name))
    if (
        os.path.commonpath([resolved_temp_dir, local_path]) != resolved_temp_dir
        or local_path == resolved_temp_dir
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename.",
        )
    return local_path, safe_name


class SourceAssetService:
    """Provides business logic for managing user-uploaded assets."""

    def __init__(
        self,
        repo: SourceAssetRepository = Depends(),
        user_repo: UserRepository = Depends(),
        gcs_service: GcsService = Depends(),
        iam_signer: IamSignerCredentials = Depends(),
        imagen_service: ImagenService = Depends(),
        gemini_service: GeminiService = Depends(),
        tags_repo: TagsRepository = Depends(),
    ):
        self.repo = repo
        self.user_repo = user_repo
        self.gcs_service = gcs_service
        self.iam_signer = iam_signer
        self.imagen_service = imagen_service  # Service to perform the upscale
        self.gemini_service = gemini_service
        self.tags_repo = tags_repo

    async def _get_and_validate_aspect_ratio(
        self,
        contents: bytes,
        is_video: bool,
        temp_video_path: str | None = None,
        provided_aspect_ratio: str | None = None,
    ) -> AspectRatioEnum:
        """Validates a provided aspect ratio or deduces it from the file.
        Rejects files that do not match a supported AspectRatioEnum value.
        """
        # For videos, we ALWAYS deduce the aspect ratio and ignore any provided one.
        if is_video:
            if not temp_video_path:
                raise ValueError(
                    "Temp video path is required to deduce video aspect ratio.",
                )
            width, height = await asyncio.to_thread(
                get_video_dimensions,
                temp_video_path,
            )

        # For images, we first check if a valid ratio was provided.
        elif provided_aspect_ratio:
            try:
                # If the provided string is a valid enum member, we're done.
                return AspectRatioEnum(provided_aspect_ratio)
            except ValueError as exc:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"Invalid aspect ratio '{provided_aspect_ratio}' provided.",
                ) from exc

        # For images without a provided ratio, we deduce it.
        else:
            pil_image = PILImage.open(io.BytesIO(contents))
            width, height = pil_image.size

        if height == 0:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Media has zero height."
            )

        actual_ratio = width / height

        # Find the closest supported enum by comparing float values
        supported_ratios = {
            e: float(e.value.split(":")[0]) / float(e.value.split(":")[1])
            for e in AspectRatioEnum
            if ":" in e.value
        }

        closest_enum = min(
            supported_ratios.keys(),
            key=lambda e: abs(supported_ratios[e] - actual_ratio),
        )

        # Check if the closest match is within a small tolerance (e.g., 2%)
        if abs(supported_ratios[closest_enum] - actual_ratio) > 0.02:
            logger.info(
                "Falling back to 'OTHER' ratio for %sx%s (actual ratio: %.3f)",
                width,
                height,
                actual_ratio,
            )
            return AspectRatioEnum.OTHER

        logger.info("Deduced aspect ratio as %s", closest_enum.value)
        return closest_enum

    def _determine_mime_type_enum(self, content_type: str) -> MimeTypeEnum:
        """Determines the appropriate MimeTypeEnum for a given content type string."""
        if content_type.startswith("video/"):
            return MimeTypeEnum.VIDEO_MP4
        if content_type.startswith("audio/"):
            if content_type in ["audio/mpeg", "audio/mp3"]:
                return MimeTypeEnum.AUDIO_MPEG
            if content_type == "audio/wav":
                return MimeTypeEnum.AUDIO_WAV
            if content_type == "audio/ogg":
                return MimeTypeEnum.AUDIO_OGG
            if content_type == "audio/webm":
                return MimeTypeEnum.AUDIO_WEBM
            return MimeTypeEnum.AUDIO_MPEG
        if content_type in ["image/jpeg", "image/jpg"]:
            return MimeTypeEnum.IMAGE_JPEG
        if content_type == "image/webp":
            return MimeTypeEnum.IMAGE_WEBP
        return MimeTypeEnum.IMAGE_PNG

    async def _generate_image_thumbnail_from_bytes(
        self,
        user_id: int,
        file_hash: str,
        image_bytes: bytes,
    ) -> str | None:
        """Generates and uploads a WebP thumbnail from image bytes."""
        try:

            def _upload_from_bytes() -> str | None:
                thumb_bytes = generate_image_thumbnail_bytes(image_bytes)
                if not thumb_bytes:
                    return None
                return self.gcs_service.store_to_gcs(
                    folder=f"source_assets/{user_id}/{file_hash}",
                    file_name="thumbnail.webp",
                    mime_type="image/webp",
                    contents=thumb_bytes,
                    decode=False,
                )

            return await asyncio.to_thread(_upload_from_bytes)
        except Exception as thumb_err:
            logger.warning(
                "Failed to generate thumbnail for source asset %s: %s",
                file_hash,
                thumb_err,
            )
            return None

    async def _create_asset_response(
        self,
        asset: SourceAssetModel,
        user_email: str | None = None,
        user_picture: str | None = None,
    ) -> SourceAssetResponseDto:
        """Generates presigned URLs for the asset and its thumbnail."""
        is_youtube = getattr(
            asset, "asset_type", None
        ) == AssetTypeEnum.YOUTUBE_VIDEO or (
            isinstance(getattr(asset, "external_url", None), str)
            and bool(extract_youtube_video_id(asset.external_url))
        )

        if is_youtube and asset.external_url:
            video_id = extract_youtube_video_id(asset.external_url)
            presigned_url = asset.external_url
            presigned_original_url = asset.external_url
            presigned_thumbnail_url = (
                f"https://img.youtube.com/vi/{video_id}/mqdefault.jpg"
                if video_id
                else ""
            )
        else:
            tasks = [
                asyncio.to_thread(
                    self.iam_signer.generate_presigned_url, asset.gcs_uri
                ),
            ]

            if asset.original_gcs_uri:
                tasks.append(
                    asyncio.to_thread(
                        self.iam_signer.generate_presigned_url,
                        asset.original_gcs_uri,
                    ),
                )

            if asset.thumbnail_gcs_uri:
                tasks.append(
                    asyncio.to_thread(
                        self.iam_signer.generate_presigned_url,
                        asset.thumbnail_gcs_uri,
                    ),
                )

            results = await asyncio.gather(*tasks)
            presigned_url = results[0]
            presigned_original_url = ""
            presigned_thumbnail_url = ""
            next_index = 1

            if asset.original_gcs_uri:
                presigned_original_url = results[next_index]
                next_index += 1

            if asset.thumbnail_gcs_uri:
                presigned_thumbnail_url = results[next_index]

        return SourceAssetResponseDto(
            **asset.model_dump(),
            presigned_url=presigned_url,
            presigned_original_url=presigned_original_url,
            presigned_thumbnail_url=presigned_thumbnail_url,
            user_email=user_email,
            user_picture=user_picture,
        )

    async def _record_crop_lineage_if_requested(
        self,
        *,
        user: UserModel,
        child_asset_id: int | None,
        workspace_id: int,
        parent_media_item_id: int | None,
        parent_media_index: int | None,
        parent_source_asset_id: int | None,
        action_summary: str | None,
        skip_if_exists: bool,
    ) -> None:
        if not child_asset_id or (
            not parent_media_item_id and not parent_source_asset_id
        ):
            return
        db = getattr(self.repo, "db", None)
        explicit_primary: ExplicitPrimarySpec | None = None
        try:
            if parent_media_item_id and parent_media_item_id > 0:
                if db is None:
                    return
                parent_item = await MediaRepository(db).get_by_id(
                    parent_media_item_id
                )
                if parent_item is None:
                    return
                if parent_item.workspace_id != workspace_id:
                    authorized_ws = await ensure_can_reference_inputs(
                        db,
                        user,
                        media_item_ids=[parent_media_item_id],
                    )
                    if parent_item.workspace_id not in authorized_ws:
                        return
                explicit_primary = ExplicitPrimarySpec(
                    parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                    parent_id=parent_media_item_id,
                    parent_index=max(0, int(parent_media_index or 0)),
                    role=LineageRoleEnum.CROP_SOURCE.value,
                    action_summary=action_summary or "Cropped & edited image",
                )
            elif (
                parent_source_asset_id
                and parent_source_asset_id > 0
                and parent_source_asset_id != child_asset_id
            ):
                parent_asset = await self.repo.get_by_id(parent_source_asset_id)
                if parent_asset is None:
                    return
                if (
                    parent_asset.workspace_id != workspace_id
                    and parent_asset.scope != AssetScopeEnum.SYSTEM
                ):
                    if db is None:
                        return
                    authorized_ws = await ensure_can_reference_inputs(
                        db,
                        user,
                        source_asset_ids=[parent_source_asset_id],
                    )
                    if parent_asset.workspace_id not in authorized_ws:
                        return
                explicit_primary = ExplicitPrimarySpec(
                    parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                    parent_id=parent_source_asset_id,
                    parent_index=0,
                    role=LineageRoleEnum.CROP_SOURCE.value,
                    action_summary=action_summary or "Cropped & edited image",
                )
        except HTTPException:
            return
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning(
                "Could not validate crop parent for source_asset %s: %s",
                child_asset_id,
                exc,
            )
            return

        if explicit_primary is not None:
            await record_lineage_safely(
                db,
                workspace_id=workspace_id,
                child_type=LineageItemTypeEnum.SOURCE_ASSET,
                child_id=child_asset_id,
                explicit_primary=explicit_primary,
                skip_if_exists=skip_if_exists,
            )

    async def upload_asset(
        self,
        user: UserModel,
        file_bytes: bytes,
        filename: str,
        workspace_id: int,
        mime_type: str,
        scope: AssetScopeEnum | None = None,
        asset_type: AssetTypeEnum | None = None,
        aspect_ratio: AspectRatioEnum | None = None,
        upscale_factor: str | None = None,
        enhance_input_image: bool | None = None,
        image_preservation_factor: float | None = None,
        metadata_generation_model: str | None = None,
        title: str | None = None,
        description: str | None = None,
        folder_id: int | None = None,
        parent_media_item_id: int | None = None,
        parent_media_index: int | None = None,
        parent_source_asset_id: int | None = None,
        action_summary: str | None = None,
    ) -> SourceAssetResponseDto:
        """Handles uploading, de-duplicating, upscaling, and saving a new user asset."""
        contents = file_bytes
        if not contents:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Cannot upload an empty file.",
            )

        validated_folder_id = await ensure_folder_in_workspace(
            self.repo.db, workspace_id, folder_id
        )

        file_hash = hashlib.sha256(contents).hexdigest()

        # 1. Check for duplicates for this user
        existing_asset = await self.repo.find_by_hash(
            user.id, file_hash, workspace_id
        )
        if existing_asset:
            logger.info(
                "Duplicate asset found for user %s with hash %s. Returning existing.",
                user.email,
                file_hash[:8],
            )
            if (
                validated_folder_id is not None
                and existing_asset.folder_id != validated_folder_id
            ):
                updated_asset = await self.repo.update(
                    existing_asset.id, {"folder_id": validated_folder_id}
                )
                if updated_asset is None:
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="Failed to update asset folder.",
                    )
                existing_asset = updated_asset
            await self._record_crop_lineage_if_requested(
                user=user,
                child_asset_id=existing_asset.id,
                workspace_id=workspace_id,
                parent_media_item_id=parent_media_item_id,
                parent_media_index=parent_media_index,
                parent_source_asset_id=parent_source_asset_id,
                action_summary=action_summary,
                skip_if_exists=True,
            )
            return await self._create_asset_response(existing_asset)

        # 2. Handle file processing based on type (image vs. video vs. audio)
        is_video: bool = bool(mime_type and "video" in mime_type)
        is_audio: bool = bool(mime_type and "audio" in mime_type)
        final_gcs_uri: str | None = None
        thumbnail_gcs_uri: str | None = None
        original_gcs_uri: str | None = None

        temp_dir = f"temp/source_assets/{uuid.uuid4()}"
        final_aspect_ratio: AspectRatioEnum

        try:
            local_path = None
            if is_video:
                # --- Video Upload Logic ---
                os.makedirs(temp_dir, exist_ok=True)
                local_path, safe_video_name = _resolve_safe_temp_path(
                    temp_dir, filename, default="asset"
                )
                with open(local_path, "wb") as buffer:
                    buffer.write(contents)

                # Check for valid aspect ratio early in the process
                final_aspect_ratio = await self._get_and_validate_aspect_ratio(
                    contents=contents,
                    is_video=is_video,
                    temp_video_path=local_path,
                    provided_aspect_ratio=aspect_ratio,
                )

                # Upload the original video
                final_gcs_uri = self.gcs_service.upload_file_to_gcs(
                    local_path=local_path,
                    destination_blob_name=(
                        f"source_assets/{user.id}/{file_hash}/{safe_video_name}"
                    ),
                    mime_type="video/mp4",
                )

                # Generate and upload thumbnail
                thumbnail_path = generate_thumbnail(local_path)
                if thumbnail_path:
                    thumbnail_gcs_uri = self.gcs_service.upload_file_to_gcs(
                        local_path=thumbnail_path,
                        destination_blob_name=f"source_assets/{user.id}/{file_hash}/thumbnail{VIDEO_THUMBNAIL_EXT}",
                        mime_type=VIDEO_THUMBNAIL_MIME_TYPE,
                    )
            elif is_audio:
                # --- Audio Upload Logic ---
                # Audio files don't need image processing or aspect ratio
                final_aspect_ratio = aspect_ratio or AspectRatioEnum.RATIO_1_1

                # Determine audio mime type
                audio_mime = mime_type or "audio/mpeg"
                safe_audio_name = _sanitize_filename(
                    filename, default="audio.mp3"
                )
                file_extension = os.path.splitext(safe_audio_name)[1] or ".mp3"

                # Upload the audio file directly
                final_gcs_uri = self.gcs_service.store_to_gcs(
                    folder=f"source_assets/{user.id}/audio",
                    file_name=f"{file_hash}{file_extension}",
                    mime_type=audio_mime,
                    contents=contents,
                    decode=False,
                )
            else:
                # --- Image Upload & Upscale Logic ---
                # Check for valid aspect ratio early in the process
                final_aspect_ratio = await self._get_and_validate_aspect_ratio(
                    contents=contents,
                    is_video=is_video,
                    temp_video_path=local_path,
                    provided_aspect_ratio=aspect_ratio,
                )

                # Convert image to PNG for standardization before storing.
                pil_image = PILImage.open(io.BytesIO(contents))
                png_contents: bytes

                if pil_image.format != "PNG":
                    with io.BytesIO() as output:
                        # Convert to RGB to avoid issues with palettes (e.g., in GIFs)
                        if pil_image.mode != "RGB":
                            pil_image = pil_image.convert("RGB")
                        pil_image.save(output, format="PNG")
                        png_contents = output.getvalue()
                else:
                    png_contents = contents

                # If the image is already high-resolution, we skip upscaling.
                # Validate resolution for upscaling
                max_output_pixels = (
                    17 * 1024 * 1024
                )  # ~17MP limit for Imagen 4 Upscale

                current_pixels = pil_image.width * pil_image.height

                # --- Upscale Conditional Logic ---
                if upscale_factor:
                    factor_int = 2
                    if upscale_factor == "x4":
                        factor_int = 4
                    elif upscale_factor == "x3":
                        factor_int = 3

                    projected_pixels = current_pixels * (
                        factor_int * factor_int
                    )

                    if projected_pixels > max_output_pixels:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail=(
                                f"Image is too large for upscaling to {upscale_factor} times. "
                                f"Max output is ~17MP. Your image would result in ~{projected_pixels / 1000000:.1f}MP."
                            ),
                        )

                # --- Store Original ---
                original_gcs_uri = self.gcs_service.store_to_gcs(
                    folder=f"source_assets/{user.id}/originals",
                    file_name=f"{file_hash}.png",
                    mime_type=MimeTypeEnum.IMAGE_PNG,
                    contents=png_contents,
                    decode=False,
                )
                if not original_gcs_uri:
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="Could not store the original asset.",
                    )

                if upscale_factor:
                    try:
                        # Upscale the standardized PNG image.
                        upscale_dto = UpscaleImagenDto(
                            user_image=original_gcs_uri,
                            upscale_factor=upscale_factor,
                            mime_type=MimeTypeEnum.IMAGE_PNG,
                            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
                            enhance_input_image=enhance_input_image or False,
                            image_preservation_factor=image_preservation_factor,
                        )
                        upscaled_result = (
                            await self.imagen_service.upscale_image(
                                upscale_dto,
                            )
                        )

                        if (
                            not upscaled_result
                            or not upscaled_result.image.gcs_uri
                        ):
                            logger.warning(
                                "Upscaling failed, using original image."
                            )
                            final_gcs_uri = original_gcs_uri
                        else:
                            final_gcs_uri = upscaled_result.image.gcs_uri
                            logger.info(
                                "Upscaling complete. Final asset at %s",
                                final_gcs_uri,
                            )
                    except Exception as e:
                        logger.error(
                            "Failed to upscale asset for user %s: %s",
                            user.email,
                            e,
                            exc_info=True,
                        )
                        # Fallback: if upscale fails, use the original URI
                        final_gcs_uri = original_gcs_uri
                else:
                    # No upscale requested, use original
                    final_gcs_uri = original_gcs_uri

                if final_gcs_uri:
                    if original_gcs_uri and final_gcs_uri != original_gcs_uri:
                        thumbnail_gcs_uri = await asyncio.to_thread(
                            generate_image_thumbnail_from_gcs,
                            self.gcs_service,
                            final_gcs_uri,
                        )
                    else:
                        thumbnail_gcs_uri = (
                            await self._generate_image_thumbnail_from_bytes(
                                user_id=user.id,
                                file_hash=file_hash,
                                image_bytes=png_contents,
                            )
                        )

            if not final_gcs_uri:
                raise RuntimeError("Failed to process and upload asset.")

        except HTTPException:
            raise
        except Exception as e:
            logger.error("Asset processing failed: %s", e, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to process asset: {e}",
            ) from e
        finally:
            # Clean up the temporary directory if it was created
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir)

        # 4. Create and save the new UserAsset document
        # Determine mime_type based on content_type
        content_type = mime_type or ""
        mime_type = self._determine_mime_type_enum(content_type)

        is_admin = UserRoleEnum.ADMIN in user.roles
        final_scope = AssetScopeEnum.PRIVATE
        final_asset_type = asset_type or AssetTypeEnum.GENERIC_IMAGE

        if is_admin:
            # Admins can set scope and type freely.
            final_scope = scope or AssetScopeEnum.PRIVATE
        # Non-admins cannot set system-level scope.
        elif scope and scope != AssetScopeEnum.PRIVATE:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can set a non-private scope.",
            )

        final_titles = [title] if title else []
        final_descriptions = [description] if description else []
        if metadata_generation_model:
            try:
                metadata = await asyncio.to_thread(
                    self.gemini_service.generate_media_metadata,
                    prompt="Describe this asset.",
                    media_uris=[final_gcs_uri],
                    model_name=metadata_generation_model,
                    mime_type=(
                        mime_type.value
                        if hasattr(mime_type, "value")
                        else content_type
                    ),
                )
                metadata_titles = metadata.get("titles")
                if metadata_titles:
                    final_titles = metadata_titles
                metadata_descriptions = metadata.get("descriptions")
                if metadata_descriptions:
                    final_descriptions = metadata_descriptions
            except Exception as e:
                logger.warning("Failed to generate metadata for asset: %s", e)

        new_asset = SourceAssetModel(
            workspace_id=workspace_id,
            folder_id=validated_folder_id,
            user_id=user.id,
            aspect_ratio=final_aspect_ratio,
            original_gcs_uri=original_gcs_uri,
            gcs_uri=final_gcs_uri,
            thumbnail_gcs_uri=thumbnail_gcs_uri,
            original_filename=_sanitize_filename(filename, default="untitled"),
            mime_type=mime_type,
            file_hash=file_hash,
            scope=final_scope,
            asset_type=final_asset_type,
            titles=final_titles,
            descriptions=final_descriptions,
        )
        created_asset = await self.repo.create(new_asset)
        new_asset.id = created_asset.id
        await self._record_crop_lineage_if_requested(
            user=user,
            child_asset_id=new_asset.id,
            workspace_id=workspace_id,
            parent_media_item_id=parent_media_item_id,
            parent_media_index=parent_media_index,
            parent_source_asset_id=parent_source_asset_id,
            action_summary=action_summary,
            skip_if_exists=False,
        )

        return await self._create_asset_response(new_asset)

    async def generate_signed_upload_url(
        self,
        request_dto: GenerateSourceAssetUploadUrlDto,
        current_user: UserModel,
    ) -> GenerateSourceAssetUploadUrlResponseDto:
        """Generates a GCS v4 signed URL for a client-side direct source asset upload.

        Uses same strategy as: backend/src/brand_guidelines/brand_guideline_service.py
        """
        file_uuid = str(uuid.uuid4())
        safe_upload_name = _sanitize_filename(
            request_dto.filename, default="asset"
        )
        destination_blob_name = (
            f"source_assets/{current_user.id}/uploads/{file_uuid}/"
            f"{safe_upload_name}"
        )

        signed_url, gcs_uri = await asyncio.to_thread(
            self.iam_signer.generate_v4_upload_signed_url,
            destination_blob_name,
            request_dto.content_type,
            self.gcs_service.bucket_name,
        )

        if not signed_url or not gcs_uri:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "Could not generate upload URL.",
            )

        return GenerateSourceAssetUploadUrlResponseDto(
            upload_url=signed_url,
            gcs_uri=gcs_uri,
            file_uuid=file_uuid,
        )

    async def finalize_direct_upload(
        self,
        request_dto: FinalizeSourceAssetUploadDto,
        current_user: UserModel,
    ) -> SourceAssetResponseDto:
        """Finalizes registration of a source asset uploaded directly to GCS."""
        try:
            validate_app_gcs_uri(
                request_dto.gcs_uri, self.gcs_service.bucket_name
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid GCS URI path.",
            ) from exc
        expected_prefix = f"gs://{self.gcs_service.bucket_name}/source_assets/{current_user.id}/"
        if not request_dto.gcs_uri.startswith(expected_prefix):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid GCS URI path.",
            )
        content_type = request_dto.mime_type or ""
        mime_type_enum = self._determine_mime_type_enum(content_type)

        is_admin = UserRoleEnum.ADMIN in current_user.roles
        final_scope = AssetScopeEnum.PRIVATE
        if is_admin:
            final_scope = request_dto.scope or AssetScopeEnum.PRIVATE
        elif request_dto.scope and request_dto.scope != AssetScopeEnum.PRIVATE:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can set a non-private scope.",
            )

        if request_dto.asset_type:
            final_asset_type = request_dto.asset_type
        elif content_type.startswith("video/"):
            final_asset_type = AssetTypeEnum.GENERIC_VIDEO
        else:
            final_asset_type = AssetTypeEnum.GENERIC_IMAGE

        final_aspect_ratio = (
            request_dto.aspect_ratio or AspectRatioEnum.RATIO_1_1
        )
        validated_folder_id = await ensure_folder_in_workspace(
            self.repo.db,
            request_dto.workspace_id,
            request_dto.folder_id,
        )

        # Fallback to hashing the GCS URI as a unique placeholder because the file content is not available on the server
        file_hash = hashlib.sha256(
            request_dto.gcs_uri.encode("utf-8")
        ).hexdigest()

        thumbnail_gcs_uri: str | None = None
        if content_type.startswith(("image/", "video/")):
            try:
                blob_size = await asyncio.to_thread(
                    self._get_gcs_blob_size,
                    request_dto.gcs_uri,
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.warning(
                    "Could not inspect blob size for %s: %s",
                    request_dto.gcs_uri,
                    exc,
                )
                blob_size = request_dto.size

            if blob_size is None:
                blob_size = request_dto.size

            if blob_size > MAX_INLINE_THUMBNAIL_BYTES:
                logger.warning(
                    "Skipping synchronous thumbnail generation for %s "
                    "(%s bytes exceeds %s-byte limit).",
                    request_dto.gcs_uri,
                    blob_size,
                    MAX_INLINE_THUMBNAIL_BYTES,
                )
            elif content_type.startswith("image/"):
                thumbnail_gcs_uri = await asyncio.to_thread(
                    generate_image_thumbnail_from_gcs,
                    self.gcs_service,
                    request_dto.gcs_uri,
                )
            else:
                thumbnail_gcs_uri = await asyncio.to_thread(
                    generate_video_thumbnail_from_gcs,
                    self.gcs_service,
                    request_dto.gcs_uri,
                )

        new_asset = SourceAssetModel(
            workspace_id=request_dto.workspace_id,
            folder_id=validated_folder_id,
            user_id=current_user.id,
            aspect_ratio=final_aspect_ratio,
            original_gcs_uri=request_dto.gcs_uri,
            gcs_uri=request_dto.gcs_uri,
            thumbnail_gcs_uri=thumbnail_gcs_uri,
            original_filename=_sanitize_filename(
                request_dto.filename, default="untitled"
            ),
            mime_type=mime_type_enum,
            file_hash=file_hash,
            scope=final_scope,
            asset_type=final_asset_type,
        )

        created_asset = await self.repo.create(new_asset)
        new_asset.id = created_asset.id

        return await self._create_asset_response(new_asset)

    def _resolve_app_bucket(self) -> str:
        """Returns configured bucket on the injected GCS client or app config."""
        bucket_name = (
            self.gcs_service.bucket_name.strip()
            if isinstance(self.gcs_service.bucket_name, str)
            else ""
        )
        return bucket_name or config_service.GENMEDIA_BUCKET

    def _get_gcs_blob_size(self, gcs_uri: str) -> int | None:
        """Returns GCS blob size in bytes, reloading metadata when absent."""
        expected_bucket = self._resolve_app_bucket()
        blob_name = parse_gcs_uri_for_bucket(gcs_uri, expected_bucket)
        if blob_name is None:
            return None
        bucket = self.gcs_service.client.bucket(expected_bucket)
        blob = bucket.blob(blob_name)
        if blob.size is None:
            blob.reload()
        return blob.size if isinstance(blob.size, int) else None

    async def convert_to_png(self, file: UploadFile) -> bytes:
        """Converts an uploaded image file (including HEIC/HEIF) to PNG format in memory."""
        try:
            contents = await file.read()
            if not contents:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    "Cannot convert an empty file.",
                )

            filename = file.filename or ""
            content_type = file.content_type or ""
            is_heic = filename.lower().endswith(
                (".heic", ".heif")
            ) or content_type.lower() in ["image/heic", "image/heif"]

            if is_heic:
                import tempfile
                from heic2png import HEIC2PNG

                with tempfile.NamedTemporaryFile(
                    suffix=".heic", delete=False
                ) as temp_in:
                    temp_in.write(contents)
                    temp_in_path = temp_in.name

                try:
                    heic_img = HEIC2PNG(temp_in_path, overwrite=True)
                    with tempfile.NamedTemporaryFile(
                        suffix=".png", delete=False
                    ) as temp_out:
                        temp_out_path = temp_out.name

                    try:
                        heic_img.save(temp_out_path)
                        with open(temp_out_path, "rb") as f:
                            return f.read()
                    finally:
                        if os.path.exists(temp_out_path):
                            os.remove(temp_out_path)
                finally:
                    if os.path.exists(temp_in_path):
                        os.remove(temp_in_path)

            pil_image = PILImage.open(io.BytesIO(contents))

            # Convert to a standard color mode to handle various formats
            # (e.g., GIFs with palettes, CMYK) gracefully, preserving transparency.
            if pil_image.mode not in ["RGB", "RGBA"]:
                pil_image = pil_image.convert(
                    "RGBA" if "A" in pil_image.getbands() else "RGB",
                )

            # Save the converted image to an in-memory buffer
            with io.BytesIO() as output:
                pil_image.save(output, format="PNG")
                return output.getvalue()
        except HTTPException:
            raise
        except Exception as e:
            logger.error("Failed to convert image to PNG: %s", e, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to process image: {e}",
            ) from e

    async def delete_asset(
        self,
        asset_id: int,
        current_user: UserModel,
    ) -> bool:
        """Soft-deletes a source asset after authorizing workspace write access.

        Returns:
            bool: True if deletion was successful, False if the asset was not found.
        """
        asset_to_delete = await self.repo.get_by_id(asset_id)
        if not asset_to_delete:
            logger.warning(
                "Attempted to delete non-existent asset with ID: %s",
                asset_id,
            )
            return False

        if asset_to_delete.scope != AssetScopeEnum.SYSTEM:
            await WorkspaceAuth(
                workspace_repo=WorkspaceRepository(db=self.repo.db)
            ).authorize_write(asset_to_delete.workspace_id, current_user)

        logger.info(
            "Soft deleting asset document from database with ID: %s by user: %s",
            asset_id,
            current_user.id,
        )
        return await self.repo.soft_delete(asset_id, deleted_by=current_user.id)

    async def list_assets_for_user(
        self,
        search_dto: SourceAssetSearchDto,
        target_user_id: int | None = None,
        requesting_user_id: int | None = None,
    ) -> PaginationResponseDto[SourceAssetResponseDto]:
        """Performs a paginated search, scoped to a target_user_id if provided."""
        assets_query_result = await self.repo.query(
            search_dto,
            target_user_id,
            requesting_user_id=requesting_user_id,
        )
        assets = assets_query_result.data or []

        response_tasks = [
            self._create_asset_response(asset) for asset in assets
        ]
        enriched_assets = await asyncio.gather(*response_tasks)

        return PaginationResponseDto[SourceAssetResponseDto](
            count=assets_query_result.count,
            page=assets_query_result.page,
            page_size=assets_query_result.page_size,
            total_pages=assets_query_result.total_pages,
            data=enriched_assets,
        )

    async def get_all_vto_assets(self, user: UserModel) -> VtoAssetsResponseDto:
        """Fetches all system-level VTO assets and categorizes them.

        This is used to populate the VTO selection UI for users or admins.
        """
        vto_asset_types: list[AssetTypeEnum] = [
            AssetTypeEnum.VTO_PERSON_MALE,
            AssetTypeEnum.VTO_PERSON_FEMALE,
            AssetTypeEnum.VTO_TOP,
            AssetTypeEnum.VTO_BOTTOM,
            AssetTypeEnum.VTO_DRESS,
            AssetTypeEnum.VTO_SHOE,
        ]

        # Query for both system assets and the user's private assets in a single DB call.
        all_assets = await self.repo.find_system_and_private_assets_by_types(
            user.id,
            vto_asset_types,
        )

        # Create presigned URLs for all assets in parallel
        response_tasks = [
            self._create_asset_response(asset) for asset in all_assets
        ]
        enriched_assets = await asyncio.gather(*response_tasks)

        # Categorize the assets into the response DTO
        categorized_assets = VtoAssetsResponseDto()
        asset_map = {
            AssetTypeEnum.VTO_PERSON_MALE: categorized_assets.male_models,
            AssetTypeEnum.VTO_PERSON_FEMALE: categorized_assets.female_models,
            AssetTypeEnum.VTO_TOP: categorized_assets.tops,
            AssetTypeEnum.VTO_BOTTOM: categorized_assets.bottoms,
            AssetTypeEnum.VTO_DRESS: categorized_assets.dresses,
            AssetTypeEnum.VTO_SHOE: categorized_assets.shoes,
        }

        for asset in enriched_assets:
            if asset.asset_type in asset_map:
                asset_map[asset.asset_type].append(asset)

        return categorized_assets

    async def get_asset_by_id(
        self,
        asset_id: int,
        user: UserModel,
    ) -> SourceAssetResponseDto | None:
        """Retrieves a single source asset by ID, ensuring workspace read access."""
        asset = await self.repo.get_by_id(asset_id)
        if not asset:
            return None

        if asset.scope != AssetScopeEnum.SYSTEM:
            try:
                await WorkspaceAuth(
                    workspace_repo=WorkspaceRepository(db=self.repo.db)
                ).authorize(asset.workspace_id, user)
            except HTTPException as exc:
                # Preserve 404 anti-enumeration on single-asset ID lookups.
                if exc.status_code in (
                    status.HTTP_403_FORBIDDEN,
                    status.HTTP_404_NOT_FOUND,
                ):
                    return None
                raise

        # Fetch the owner's email and picture to display in the frontend
        owner_email = None
        owner_picture = None
        owner = await self.user_repo.get_by_id(asset.user_id)
        if owner:
            owner_email = owner.email
            owner_picture = owner.picture

        response = await self._create_asset_response(
            asset, user_email=owner_email, user_picture=owner_picture
        )
        response.tags = await self.tags_repo.get_tags_for_source_asset(asset_id)
        return response

    async def _authorize_source_gcs_uri(
        self,
        user: UserModel,
        gcs_uri: str,
    ) -> None:
        """Validates app-bucket GCS URI and enforces prefix or workspace access."""
        unauth_detail = "Not authorized to access the requested GCS URI."
        app_bucket = self._resolve_app_bucket()
        try:
            validate_app_gcs_uri(gcs_uri, app_bucket, strict=False)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=unauth_detail,
            ) from exc

        if user.id is not None and gcs_uri.startswith(
            f"gs://{app_bucket}/source_assets/{user.id}/"
        ):
            return

        db = self.repo.db
        asset_q = select(SourceAsset.workspace_id, SourceAsset.scope).where(
            SourceAsset.deleted_at.is_(None),
            or_(
                SourceAsset.gcs_uri == gcs_uri,
                SourceAsset.original_gcs_uri == gcs_uri,
            ),
        )
        asset_rows = (await db.execute(asset_q)).all()
        if any(scope == AssetScopeEnum.SYSTEM for _, scope in asset_rows):
            return

        media_q = select(MediaItem.workspace_id).where(
            MediaItem.deleted_at.is_(None),
            or_(
                MediaItem.gcs_uris.contains([gcs_uri]),
                MediaItem.original_gcs_uris.contains([gcs_uri]),
            ),
        )
        media_rows = (await db.execute(media_q)).all()

        candidate_ws_ids = sorted(
            {
                ws_id
                for ws_id in (
                    [ws for ws, _ in asset_rows] + [ws for (ws,) in media_rows]
                )
                if isinstance(ws_id, int) and not isinstance(ws_id, bool)
            }
        )
        workspace_auth = WorkspaceAuth(WorkspaceRepository(db))
        for ws_id in candidate_ws_ids:
            try:
                await workspace_auth.authorize(ws_id, user)
                return
            except HTTPException:
                continue

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=unauth_detail,
        )

    async def create_from_gcs_uri(
        self,
        user: UserModel,
        workspace_id: int,
        gcs_uri: str,
    ) -> SourceAssetResponseDto:
        """Creates a source asset from a GCS URI.
        Downloads the file, validates it, and re-uploads it to the system bucket.
        """
        await self._authorize_source_gcs_uri(user, gcs_uri)

        # 1. Download bytes
        contents = await asyncio.to_thread(
            self.gcs_service.download_bytes_from_gcs,
            gcs_uri,
        )
        if not contents:
            raise ValueError(f"Could not read file from {gcs_uri}")

        # 2. Hash
        file_hash = hashlib.sha256(contents).hexdigest()

        # 3. Check duplicate
        existing_asset = await self.repo.find_by_hash(
            user.id, file_hash, workspace_id
        )
        if existing_asset:
            logger.info(
                "Duplicate asset found for user %s with hash %s. Returning existing.",
                user.email,
                file_hash[:8],
            )
            return await self._create_asset_response(existing_asset)

        # 4. Determine details
        filename = _sanitize_filename(
            gcs_uri.rsplit("/", maxsplit=1)[-1], default="asset"
        )
        mime_type_guess, _ = mimetypes.guess_type(filename)
        is_video = mime_type_guess and "video" in mime_type_guess

        # Fallback if mimetype is unknown? assume boolean based on extension?
        if not mime_type_guess:
            # Basic extension check
            if filename.lower().endswith((".mp4", ".mov", ".avi")):
                is_video = True
            else:
                is_video = False

        final_gcs_uri: str | None = None
        thumbnail_gcs_uri: str | None = None
        temp_dir = f"temp/source_assets/{uuid.uuid4()}"
        final_aspect_ratio: AspectRatioEnum

        try:
            local_path = None
            if is_video:
                # --- Video Upload Logic ---
                os.makedirs(temp_dir, exist_ok=True)
                local_path, filename = _resolve_safe_temp_path(
                    temp_dir, filename, default="asset"
                )
                with open(local_path, "wb") as buffer:
                    buffer.write(contents)

                # Check for valid aspect ratio early in the process
                final_aspect_ratio = await self._get_and_validate_aspect_ratio(
                    contents=contents,
                    is_video=is_video,
                    temp_video_path=local_path,
                )

                # Upload the video
                final_gcs_uri = self.gcs_service.upload_file_to_gcs(
                    local_path=local_path,
                    destination_blob_name=f"source_assets/{user.id}/{file_hash}/{filename}",
                    mime_type=mime_type_guess or "video/mp4",
                )

                # Generate and upload thumbnail
                thumbnail_path = generate_thumbnail(local_path)
                if thumbnail_path:
                    thumbnail_gcs_uri = self.gcs_service.upload_file_to_gcs(
                        local_path=thumbnail_path,
                        destination_blob_name=f"source_assets/{user.id}/{file_hash}/thumbnail{VIDEO_THUMBNAIL_EXT}",
                        mime_type=VIDEO_THUMBNAIL_MIME_TYPE,
                    )
            else:
                # --- Image Upload & Upscale Logic ---
                # Skip strict aspect ratio validation here for batch processing.
                # We allow any aspect ratio, falling back to 'other' if needed.

                # Convert image to PNG for standardization before storing.
                pil_image = PILImage.open(io.BytesIO(contents))
                png_contents: bytes

                if pil_image.format != "PNG":
                    with io.BytesIO() as output:
                        # Convert to RGB to avoid issues with palettes (e.g., in GIFs)
                        if pil_image.mode != "RGB":
                            pil_image = pil_image.convert("RGB")
                        pil_image.save(output, format="PNG")
                        png_contents = output.getvalue()
                else:
                    png_contents = contents

                # Determine aspect ratio (fallback to 'other' if non-standard)
                final_aspect_ratio = await self._get_and_validate_aspect_ratio(
                    contents=png_contents,
                    is_video=is_video,
                )

                final_gcs_uri = self.gcs_service.store_to_gcs(
                    folder=f"source_assets/{user.id}/originals",
                    file_name=f"{file_hash}.png",
                    mime_type=MimeTypeEnum.IMAGE_PNG,
                    contents=png_contents,
                    decode=False,
                )
                if final_gcs_uri:
                    thumbnail_gcs_uri = (
                        await self._generate_image_thumbnail_from_bytes(
                            user_id=user.id,
                            file_hash=file_hash,
                            image_bytes=png_contents,
                        )
                    )

            if not final_gcs_uri:
                raise RuntimeError("Failed to upload processed asset.")

        except Exception as e:
            logger.error("Batch asset processing failed: %s", e, exc_info=True)
            raise ValueError(f"Failed to process asset from GCS: {e!s}") from e
        finally:
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir)

        # Create Record
        new_asset = SourceAssetModel(
            workspace_id=workspace_id,
            user_id=user.id,
            aspect_ratio=final_aspect_ratio,
            gcs_uri=final_gcs_uri,
            thumbnail_gcs_uri=thumbnail_gcs_uri,
            original_filename=filename,
            mime_type=(
                MimeTypeEnum.VIDEO_MP4 if is_video else MimeTypeEnum.IMAGE_PNG
            ),
            file_hash=file_hash,
            scope=AssetScopeEnum.PRIVATE,
            asset_type=AssetTypeEnum.GENERIC_IMAGE,
        )
        new_asset = await self.repo.create(new_asset)

        return await self._create_asset_response(new_asset)
