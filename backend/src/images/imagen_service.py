# Copyright 2024 Google LLC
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


import asyncio
import base64
import binascii
import io
import logging
import os
import random
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import Depends, HTTPException, status
from google.cloud.logging import Client as LoggerClient
from google.cloud.logging.handlers import CloudLoggingHandler
from google.genai import Client, types
from PIL import Image as PILImage
from sqlalchemy import or_, select

from src.auth.iam_signer_credentials_service import IamSignerCredentials
from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from src.common.base_dto import (
    AspectRatioEnum,
    GenerationModelEnum,
    MimeTypeEnum,
    is_nano_banana_3_model,
    resolve_nano_banana_3_vertex_model,
)
from src.common.media_utils import (
    extract_youtube_video_id,
    generate_image_thumbnail_from_gcs,
)
from src.common.schema.genai_model_setup import GenAIModelSetup
from src.common.schema.media_item_model import (
    AssetRoleEnum,
    JobStatusEnum,
    MediaItem,
    MediaItemModel,
    SourceAssetLink,
    SourceMediaItemLink,
)
from src.common.storage_service import (
    GcsService,
    validate_app_gcs_uri,
)
from src.common.vertex_error_utils import format_vertex_model_error
from src.config.config_service import config_service
from src.database import WorkerDatabase
from src.galleries.dto.gallery_response_dto import MediaItemResponse
from src.galleries.revision_lineage import (
    RevisionLineage,
    effective_revision_folder,
    resolve_revision_lineage,
)
from src.images.dto.clean_upscale_dto import (
    CleanUpscaleDto,
    CleanUpscaleResponseDto,
)
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.dto.upscale_imagen_dto import UpscaleImagenDto
from src.images.dto.vto_dto import VtoDto
from src.images.nano_banana_3_adapter import scrub_auth_secrets
from src.images.nb3_generation_handlers import (
    format_nb3_vertex_error,
    maybe_rollback,
    start_nb3_generation_job,
    validate_nb3_request,
)
from src.images.nb3_upscale_handlers import (
    start_clean_upscale_job as nb3_start_clean_upscale_job,
    upscale_bytes_via_nb3,
)
from src.images.nb3_validation import (
    is_downscale_or_noop,
    map_legacy_upscale_factor_to_tier,
    validate_upscale_input_bounds,
)
from src.images.repository.media_item_repository import MediaRepository
from src.workspaces.generation_workspace import (
    GenerationContext,
    WorkerReferenceAuthorizer,
    ensure_can_reference_inputs,
    get_active_media_item,
    is_asset_deleted,
    resolve_generation_context,
)
from src.workspaces.repository.workspace_repository import WorkspaceRepository
from src.workspaces.workspace_auth_guard import WorkspaceAuth
from src.images.schema.imagen_result_model import (
    CustomImagenResult,
    ImageGenerationResult,
)
from src.lineage.lineage_builder import ExplicitPrimarySpec
from src.lineage.lineage_service import record_lineage_safely
from src.lineage.schema.item_lineage_model import (
    LineageItemTypeEnum,
    LineageRoleEnum,
)
from src.multimodal.gemini_service import (
    GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE,
    GEMINI_I2I_TEXT_PRESERVATION_HEADER,
    GeminiService,
    PromptTargetEnum,
)
from src.source_assets.repository.source_asset_repository import (
    SourceAssetRepository,
)
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    AssetTypeEnum,
    SourceAsset,
    SourceAssetModel,
)
from src.users.repository.user_repository import UserRepository
from src.users.user_model import UserModel

logger = logging.getLogger(__name__)


def _resolve_upscale_mime_type(
    mime_type: MimeTypeEnum | str | None,
    gcs_uri: str | None = None,
) -> MimeTypeEnum:
    """Resolves upscale input MIME strictly within {IMAGE_JPEG, IMAGE_PNG}."""
    uri_lower = (gcs_uri or "").strip().lower()
    if uri_lower.endswith(".png"):
        return MimeTypeEnum.IMAGE_PNG
    if uri_lower.endswith((".jpg", ".jpeg")):
        return MimeTypeEnum.IMAGE_JPEG

    raw_value = ""
    if isinstance(mime_type, MimeTypeEnum):
        raw_value = mime_type.value
    elif isinstance(mime_type, str):
        raw_value = mime_type
    normalized = raw_value.strip().lower()
    if normalized in (MimeTypeEnum.IMAGE_JPEG.value, "image/jpg"):
        return MimeTypeEnum.IMAGE_JPEG
    return MimeTypeEnum.IMAGE_PNG


def optimize_image_bytes(data: bytes, max_size: int = 1024) -> bytes:
    """Resizes image to a max dimension of `max_size` (maintaining aspect ratio)
    and compresses it as JPEG to optimize Vertex API payload size.
    """
    try:
        img = PILImage.open(io.BytesIO(data))
        # Convert RGBA to RGB (JPEG doesn't support transparency/alpha channel)
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        elif img.mode != "RGB":
            img = img.convert("RGB")

        # Resize if larger than max_size
        if max(img.width, img.height) > max_size:
            img.thumbnail((max_size, max_size), PILImage.Resampling.LANCZOS)

        out_buf = io.BytesIO()
        img.save(out_buf, format="JPEG", quality=90)
        return out_buf.getvalue()
    except Exception as e:
        logger.warning(
            "Failed to optimize image bytes: %s. Using original bytes.", e
        )
        return data


# --- STANDALONE WORKER FUNCTION FOR VTO ---
def _process_vto_in_background(
    media_item_id: int,
    request_dto: VtoDto,
    current_user: UserModel,
):  # type: ignore
    """Long-running worker task for VTO generation. Creates its own service
    instances because it runs in a completely separate process.
    """
    import asyncio
    import os
    import sys

    # google.cloud.logging moved to top level

    worker_logger = logging.getLogger(f"vto_worker.{media_item_id}")
    worker_logger.setLevel(logging.INFO)

    try:
        # Clear any handlers that might be inherited from the parent process
        if worker_logger.hasHandlers():
            worker_logger.handlers.clear()

        if os.getenv("ENVIRONMENT") == "production":
            log_client = LoggerClient()
            handler = CloudLoggingHandler(
                log_client,
                name=f"vto_worker.{media_item_id}",
            )
            worker_logger.addHandler(handler)
        else:
            handler = logging.StreamHandler(sys.stdout)
            formatter = logging.Formatter(
                "%(asctime)s - [VTO_WORKER] - %(levelname)s - %(message)s",
            )
            handler.setFormatter(formatter)
            worker_logger.addHandler(handler)

        # Create a new event loop for this process
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        # WorkerDatabase moved to top level

        async def _async_worker():
            async with WorkerDatabase() as db_factory:
                async with db_factory() as db:
                    # Create new instances of dependencies within this process
                    media_repo = MediaRepository(db)
                    iam_signer_credentials = IamSignerCredentials()
                    source_asset_repo = SourceAssetRepository(db)
                    gcs_service = GcsService()
                    cfg = config_service

                    try:
                        start_time = time.monotonic()
                        client = GenAIModelSetup.get_regional_client()
                        gcs_output_directory = (
                            f"gs://{cfg.IMAGE_BUCKET}/"
                            f"{cfg.IMAGEN_RECONTEXT_SUBFOLDER}"
                        )

                        source_media_items: list[
                            SourceMediaItemLink
                        ] = []  # type: ignore
                        source_assets: list[SourceAssetLink] = []

                        # --- Resolve all input links sequentially to avoid concurrent DB sessions ---
                        garment_inputs = [
                            (request_dto.top_image, AssetRoleEnum.VTO_TOP),
                            (
                                request_dto.bottom_image,
                                AssetRoleEnum.VTO_BOTTOM,
                            ),
                            (request_dto.dress_image, AssetRoleEnum.VTO_DRESS),
                            (request_dto.shoe_image, AssetRoleEnum.VTO_SHOE),
                        ]

                        active_garment_inputs = [
                            (inp, role)
                            for inp, role in garment_inputs
                            if inp is not None
                        ]

                        inputs_to_resolve = [
                            (request_dto.person_image, AssetRoleEnum.VTO_PERSON)
                        ]
                        for inp, role in active_garment_inputs:
                            inputs_to_resolve.append((inp, role))

                        authorizer = WorkerReferenceAuthorizer(
                            db,
                            request_dto.workspace_id,
                            context_workspace_id=request_dto.context_workspace_id,
                            user=current_user,
                        )
                        gcs_uris_with_roles = []
                        for inp, role in inputs_to_resolve:
                            if inp.source_asset_id:
                                asset = await source_asset_repo.get_by_id(
                                    inp.source_asset_id,
                                )
                                if (
                                    not asset
                                    or is_asset_deleted(asset)
                                    or not await authorizer.is_allowed(
                                        asset, allow_system_scope=True
                                    )
                                ):
                                    raise ValueError(
                                        f"Source asset {inp.source_asset_id} "
                                        "not found or not accessible."
                                    )
                                source_assets.append(
                                    SourceAssetLink(
                                        asset_id=asset.id, role=role
                                    )
                                )
                                gcs_uri = asset.gcs_uri
                            elif inp.source_media_item:
                                media_item_link = inp.source_media_item
                                parent_item = await get_active_media_item(
                                    media_repo,
                                    media_item_link.media_item_id,
                                )
                                if (
                                    not parent_item
                                    or not await authorizer.is_allowed(
                                        parent_item
                                    )
                                    or not parent_item.gcs_uris
                                    or not (
                                        0
                                        <= media_item_link.media_index
                                        < len(parent_item.gcs_uris)
                                    )
                                ):
                                    raise ValueError(
                                        f"Source media item {media_item_link.media_item_id} "
                                        f"not found or index is invalid."
                                    )
                                source_media_items.append(
                                    SourceMediaItemLink(
                                        media_item_id=media_item_link.media_item_id,
                                        media_index=media_item_link.media_index,
                                        role=role,
                                    )
                                )
                                gcs_uri = parent_item.gcs_uris[
                                    media_item_link.media_index
                                ]
                            else:
                                raise ValueError("Invalid VTO input provided.")

                            gcs_uris_with_roles.append((gcs_uri, role))

                        # --- Download & Optimize all inputs in parallel ---
                        async def download_and_optimize_uri(
                            gcs_uri: str, role: AssetRoleEnum
                        ) -> bytes:
                            img_bytes = await asyncio.to_thread(
                                gcs_service.download_bytes_from_gcs, gcs_uri
                            )
                            if not img_bytes:
                                raise ValueError(
                                    f"Failed to download bytes from GCS: {gcs_uri}"
                                )
                            return await asyncio.to_thread(
                                optimize_image_bytes, img_bytes
                            )

                        tasks = []
                        for gcs_uri, role in gcs_uris_with_roles:
                            tasks.append(
                                download_and_optimize_uri(gcs_uri, role)
                            )

                        downloaded_results = await asyncio.gather(*tasks)

                        current_person_bytes = downloaded_results[0]
                        active_garments_bytes = downloaded_results[1:]

                        final_response = None

                        # --- Loop through each garment and apply it sequentially ---
                        for i, (garment_input, role) in enumerate(
                            active_garment_inputs
                        ):
                            garment_bytes = active_garments_bytes[i]
                            person_image_part = types.Image(
                                image_bytes=current_person_bytes,
                            )
                            product_image_part = types.ProductImage(
                                product_image=types.Image(
                                    image_bytes=garment_bytes
                                ),
                            )

                            worker_logger.info(
                                "Applying garment %s/%s with role %s",
                                i + 1,
                                len(active_garment_inputs),
                                role,
                            )

                            # Run sync API call in thread to avoid blocking
                            # the loop
                            response = await asyncio.to_thread(
                                client.models.recontext_image,
                                model=cfg.VTO_MODEL_ID,
                                source=types.RecontextImageSource(
                                    person_image=person_image_part,
                                    product_images=[product_image_part],
                                ),
                                config=types.RecontextImageConfig(
                                    number_of_images=(
                                        request_dto.number_of_media
                                    ),
                                ),
                            )

                            if i == len(active_garment_inputs) - 1:
                                final_response = response
                            elif (
                                response.generated_images
                                and response.generated_images[0].image
                                and response.generated_images[
                                    0
                                ].image.image_bytes
                            ):
                                current_person_bytes = (
                                    response.generated_images[
                                        0
                                    ].image.image_bytes
                                )

                        if not final_response:
                            raise ValueError(
                                "VTO generation failed to produce a final "
                                "result."
                            )

                        all_generated_images = (
                            final_response.generated_images or []
                        )

                        if not all_generated_images:
                            raise ValueError(
                                "No images generated from VTO process."
                            )

                        # Process results
                        valid_generated_images = [
                            img
                            for img in all_generated_images
                            if img.image and img.image.image_bytes
                        ]
                        if not valid_generated_images:
                            raise ValueError(
                                "No valid images returned from VTO process."
                            )

                        mime_type: MimeTypeEnum = (
                            MimeTypeEnum.IMAGE_PNG
                            if valid_generated_images[0].image.mime_type
                            == MimeTypeEnum.IMAGE_PNG
                            else MimeTypeEnum.IMAGE_JPEG
                        )

                        # Save final images to GCS and get permanent URIs
                        permanent_gcs_uris = []
                        for img in valid_generated_images:
                            import uuid

                            ext = (
                                "png"
                                if mime_type == MimeTypeEnum.IMAGE_PNG
                                else "jpg"
                            )
                            file_name = f"{str(uuid.uuid4())}.{ext}"
                            gcs_uri = gcs_service.store_to_gcs(
                                folder=f"images/{cfg.IMAGEN_RECONTEXT_SUBFOLDER}",
                                file_name=file_name,
                                mime_type=mime_type.value,
                                contents=img.image.image_bytes,
                                decode=False,
                                bucket_name=cfg.GENMEDIA_BUCKET,
                            )
                            if gcs_uri:
                                permanent_gcs_uris.append(gcs_uri)

                        if not permanent_gcs_uris:
                            raise ValueError(
                                "Failed to save generated images to GCS."
                            )

                        # Generate thumbnails
                        thumbnail_uris = []
                        for uri in permanent_gcs_uris:
                            thumb_uri = generate_image_thumbnail_from_gcs(
                                gcs_service,
                                uri,
                            )
                            if thumb_uri:
                                thumbnail_uris.append(thumb_uri)
                            else:
                                thumbnail_uris.append(uri)

                        end_time = time.monotonic()
                        generation_time = end_time - start_time

                        # Update the document with completed status
                        update_data = {
                            "status": JobStatusEnum.COMPLETED,
                            "gcs_uris": permanent_gcs_uris,
                            "thumbnail_uris": thumbnail_uris,
                            "generation_time": generation_time,
                            "num_media": len(permanent_gcs_uris),
                            "mime_type": mime_type,
                            "source_assets": (
                                [item.model_dump() for item in source_assets]
                                if source_assets
                                else None
                            ),
                            "source_media_items": (
                                [
                                    item.model_dump()
                                    for item in source_media_items
                                ]
                                if source_media_items
                                else None
                            ),
                        }
                        await media_repo.update(media_item_id, update_data)
                        await record_lineage_safely(
                            getattr(media_repo, "db", None),
                            workspace_id=request_dto.workspace_id,
                            child_type=LineageItemTypeEnum.MEDIA_ITEM,
                            child_id=media_item_id,
                            child_mime_type=mime_type,
                            source_assets=source_assets,
                            source_media_items=source_media_items,
                        )
                        worker_logger.info(
                            "Successfully processed VTO job.",
                            extra={
                                "json_fields": {
                                    "media_id": media_item_id,
                                    "generation_time_seconds": generation_time,
                                    "images_generated": len(permanent_gcs_uris),
                                },
                            },
                        )

                    except Exception as e:
                        worker_logger.error(
                            "VTO generation task failed.",
                            extra={
                                "json_fields": {
                                    "media_id": media_item_id,
                                    "error": str(e),
                                },
                            },
                            exc_info=True,
                        )
                        friendly_error = format_vertex_model_error(
                            e,
                            model_name=cfg.VTO_MODEL_ID,
                            location=GenAIModelSetup.resolve_regional_location(),
                        )
                        error_update_data = {
                            "status": JobStatusEnum.FAILED,
                            "error_message": friendly_error or str(e),
                        }
                        await media_repo.update(
                            media_item_id, error_update_data
                        )

        loop.run_until_complete(_async_worker())
        loop.close()

    except Exception as e:
        worker_logger.error(
            "VTO worker failed to initialize.",
            extra={"json_fields": {"media_id": media_item_id, "error": str(e)}},
            exc_info=True,
        )


def _has_reference_image_input(
    reference_images: list[types.Image] | None,
    reference_parts: list[types.Part] | None,
) -> bool:
    """Returns True when reference inputs include at least one image."""
    if any(img.gcs_uri or img.image_bytes for img in reference_images or ()):
        return True
    for part in reference_parts or ():
        file_mime = part.file_data.mime_type if part.file_data else None
        inline_mime = part.inline_data.mime_type if part.inline_data else None
        if (
            isinstance(file_mime, str)
            and file_mime.lower().startswith("image/")
        ) or (
            isinstance(inline_mime, str)
            and inline_mime.lower().startswith("image/")
        ):
            return True
    return False


def build_gemini_image_prompt(
    prompt: str,
    *,
    has_reference_images: bool,
    preserve_reference_text: bool = True,
) -> str:
    """Appends verbatim label/typography fidelity guidance for Gemini i2i.

    Leaves text-to-image prompts, opted-out callers (e.g. upscaling), and
    prompts that already contain the fidelity directive untouched.
    """
    if not has_reference_images or not preserve_reference_text:
        return prompt
    if GEMINI_I2I_TEXT_PRESERVATION_HEADER in prompt:
        return prompt
    if not prompt.strip():
        return GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE
    return f"{prompt}\n\n{GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE}"


def gemini_generate_image(
    gcs_service: GcsService,
    vertexai_client: Client,
    prompt: str,
    model: GenerationModelEnum,
    bucket_name: str,
    reference_images: list[types.Image] | None = None,
    reference_parts: list[types.Part] | None = None,
    aspect_ratio: str | None = None,
    google_search: bool = False,
    resolution: str | None = None,
    preserve_reference_text: bool = True,
) -> types.GeneratedImage | None:
    """Generates an image using the Gemini API for text-to-image or
    image-to-image.
    This is a blocking function.

    Returns:
        A types.GeneratedImage object, or None if failed.

    """
    if not model.is_gemini_image_model:
        raise ValueError(f"Model {model.value} is not a Gemini image model.")
    effective_prompt = build_gemini_image_prompt(
        prompt,
        has_reference_images=_has_reference_image_input(
            reference_images, reference_parts
        ),
        preserve_reference_text=preserve_reference_text,
    )
    for attempt in range(3):
        try:
            # Build the parts for the content, including the prompt and any
            # reference images
            parts = [types.Part.from_text(text=effective_prompt)]
            if reference_images:
                for img in reference_images:
                    # The from_image helper was removed. We now use from_uri
                    # for GCS paths or from_bytes for raw image bytes.
                    # The mime_type is automatically inferred by the SDK if
                    # not provided.
                    if img.gcs_uri:
                        parts.append(
                            types.Part.from_uri(
                                file_uri=img.gcs_uri,
                                mime_type=img.mime_type,
                            ),
                        )
                    elif img.image_bytes:
                        parts.append(
                            types.Part.from_bytes(
                                data=img.image_bytes,
                                mime_type=img.mime_type or "image/png",
                            ),
                        )
            if reference_parts:
                parts.extend(reference_parts)

            contents: list[types.ContentUnionDict] = [
                types.Content(role="user", parts=parts),
            ]

            aspect_ratio_val = getattr(aspect_ratio, "value", aspect_ratio)

            if aspect_ratio_val in ("auto", AspectRatioEnum.AUTO):
                aspect_ratio_val = None

            image_config = types.ImageConfig(
                aspect_ratio=aspect_ratio_val,
                image_size=resolution,
            )

            tools = []

            if google_search:
                tools.append(types.Tool(google_search=types.GoogleSearch()))

            generate_content_config = types.GenerateContentConfig(
                response_modalities=["Text", "Image"],
                image_config=image_config,
                tools=tools if tools else None,
            )
            client_to_use = (
                vertexai_client
                if vertexai_client is not None
                else GenAIModelSetup.get_global_client()
            )
            response: types.GenerateContentResponse = (
                client_to_use.models.generate_content(
                    model=model.value,
                    contents=contents,
                    config=generate_content_config,
                )
            )

            grounding_metadata = None

            for candidate in response.candidates or []:
                if (
                    candidate.grounding_metadata
                    and candidate.grounding_metadata.grounding_chunks
                ):
                    # Capture grounding metadata if present
                    grounding_metadata = (
                        candidate.grounding_metadata.model_dump()
                    )

                if candidate.content and candidate.content.parts:
                    selected_inline_data = None
                    for part in candidate.content.parts:
                        if isinstance(part.thought, bool) and part.thought:
                            continue
                        if part.inline_data and part.inline_data.data:
                            selected_inline_data = part.inline_data

                    if selected_inline_data:
                        image_data = selected_inline_data.data
                        content_type = (
                            selected_inline_data.mime_type or "image/png"
                        )

                        # Upload using our GCS service
                        image_url = gcs_service.store_to_gcs(
                            folder="gemini_images",
                            file_name=str(uuid.uuid4()),
                            mime_type=content_type,
                            contents=image_data,
                            bucket_name=bucket_name,
                        )
                        if not image_url:
                            logger.debug("Error: image url not generated ")
                            return None, None

                        # Create a standard types.Image object
                        image_object = types.Image(
                            gcs_uri=image_url,
                            mime_type=content_type,
                        )
                        # Wrap it in a types.GeneratedImage and return
                        # along with grounding metadata
                        return (
                            types.GeneratedImage(image=image_object),
                            grounding_metadata,
                        )

            logger.debug("No image data found in the API response stream.")
            return None, None  # Return None if no image was found
        except Exception as e:
            if "429" in str(e) and attempt < 2:
                time.sleep(2**attempt + random.random())
                continue
            raise e


# --- STANDALONE WORKER FUNCTION ---
def _process_image_in_background(
    media_item_id: int,
    request_dto: CreateImagenDto,
    current_user: UserModel,
):
    """Background worker to handle image generation, GCS upload, and DB
    update."""
    import asyncio
    import os
    import sys

    # google.cloud.logging moved to top level

    from src.brand_guidelines.repository.brand_guideline_repository import (
        BrandGuidelineRepository,
    )

    worker_logger = logging.getLogger(f"image_worker.{media_item_id}")
    worker_logger.setLevel(logging.INFO)

    try:
        # Configure logging for the worker process
        if worker_logger.hasHandlers():
            worker_logger.handlers.clear()

        if os.getenv("ENVIRONMENT") == "production":
            log_client = LoggerClient()
            handler = CloudLoggingHandler(
                log_client,
                name=f"image_worker.{media_item_id}",
            )
            worker_logger.addHandler(handler)
        else:
            handler = logging.StreamHandler(sys.stdout)
            formatter = logging.Formatter(
                "%(asctime)s - [IMAGE_WORKER] - %(levelname)s - %(message)s",
            )
            handler.setFormatter(formatter)
            worker_logger.addHandler(handler)

        # Create a new event loop for this process
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        # WorkerDatabase moved to top level

        async def _async_worker():
            async with WorkerDatabase() as db_factory:
                async with db_factory() as db:
                    # Create new instances of dependencies within this process
                    media_repo = MediaRepository(db)
                    source_asset_repo = SourceAssetRepository(db)
                    user_repo = UserRepository(db)
                    brand_guideline_repo = BrandGuidelineRepository(db)
                    gemini_service = GeminiService(
                        brand_guideline_repo=brand_guideline_repo,
                    )
                    gcs_service = GcsService()
                    iam_signer_credentials = IamSignerCredentials()
                    cfg = config_service

                    # Initialize GenAI client in the worker process:
                    # Gemini image models require the global endpoint, while
                    # regional Imagen models require a regional endpoint.
                    is_gemini_image = (
                        request_dto.generation_model.is_gemini_image_model
                    )
                    client = (
                        GenAIModelSetup.get_global_client()
                        if is_gemini_image
                        else GenAIModelSetup.get_regional_client()
                    )
                    active_model = request_dto.generation_model.value
                    active_location = (
                        "global"
                        if is_gemini_image
                        else GenAIModelSetup.resolve_regional_location()
                    )

                    # --- GENERATION LOGIC ---
                    start_time = time.monotonic()
                    gcs_output_directory = f"gs://{cfg.GENMEDIA_BUCKET}"

                    raw_user_prompt = request_dto.prompt
                    if request_dto.enhance_prompt:
                        rewritten_prompt = (
                            await gemini_service.enhance_prompt_from_dto(
                                dto=request_dto,
                                target_type=PromptTargetEnum.IMAGE,
                            )
                        )
                        request_dto.prompt = rewritten_prompt
                    elif request_dto.use_brand_guidelines:
                        rewritten_prompt = request_dto.prompt = (
                            await gemini_service.apply_brand_guidelines_to_dto(
                                request_dto
                            )
                        )
                    else:
                        rewritten_prompt = request_dto.prompt

                    source_assets: list[SourceAssetLink] = []
                    source_media_items_list: list[SourceMediaItemLink] = []
                    reference_images_for_api: list[types.Image] = []
                    reference_parts_for_api: list[types.Part] = []
                    grounding_metadata = None
                    authorizer = WorkerReferenceAuthorizer(
                        db,
                        request_dto.workspace_id,
                        context_workspace_id=request_dto.context_workspace_id,
                        user=current_user,
                    )

                    try:
                        if request_dto.source_asset_ids:
                            for asset_id in request_dto.source_asset_ids:
                                source_asset = (
                                    await source_asset_repo.get_by_id(asset_id)
                                )
                                if (
                                    not source_asset
                                    or is_asset_deleted(source_asset)
                                    or not await authorizer.is_allowed(
                                        source_asset, allow_system_scope=True
                                    )
                                ):
                                    raise ValueError(
                                        f"Source asset {asset_id} not found or not accessible."
                                    )
                                is_youtube = (
                                    source_asset.asset_type
                                    == AssetTypeEnum.YOUTUBE_VIDEO
                                    or (
                                        isinstance(
                                            source_asset.external_url, str
                                        )
                                        and bool(
                                            extract_youtube_video_id(
                                                source_asset.external_url
                                            )
                                        )
                                    )
                                )
                                if is_youtube and source_asset.external_url:
                                    source_assets.append(
                                        SourceAssetLink(
                                            asset_id=asset_id,
                                            role=AssetRoleEnum.YOUTUBE_VIDEO_REFERENCE,
                                        ),
                                    )
                                    reference_parts_for_api.append(
                                        types.Part.from_uri(
                                            file_uri=source_asset.external_url,
                                            mime_type="video/mp4",
                                        )
                                    )
                                elif source_asset.gcs_uri:
                                    source_assets.append(
                                        SourceAssetLink(
                                            asset_id=asset_id,
                                            role=AssetRoleEnum.INPUT,
                                        ),
                                    )
                                    reference_images_for_api.append(
                                        types.Image(
                                            gcs_uri=source_asset.gcs_uri,
                                            mime_type=source_asset.mime_type,
                                        ),
                                    )
                                else:
                                    worker_logger.warning(
                                        "Source asset with ID %s has no GCS URI or external URL.",
                                        asset_id,
                                    )

                        if request_dto.source_media_items:
                            for gen_input in request_dto.source_media_items:
                                parent_item = await get_active_media_item(
                                    media_repo,
                                    gen_input.media_item_id,
                                )
                                if (
                                    not parent_item
                                    or not await authorizer.is_allowed(
                                        parent_item
                                    )
                                    or not parent_item.gcs_uris
                                    or not (
                                        0
                                        <= gen_input.media_index
                                        < len(parent_item.gcs_uris)
                                    )
                                ):
                                    raise ValueError(
                                        f"Source media item {gen_input.media_item_id} at index "
                                        f"{gen_input.media_index} is missing or not accessible."
                                    )
                                source_media_items_list.append(gen_input)
                                gcs_uri = parent_item.gcs_uris[
                                    gen_input.media_index
                                ]
                                is_youtube = isinstance(gcs_uri, str) and bool(
                                    extract_youtube_video_id(gcs_uri)
                                )
                                if is_youtube:
                                    reference_parts_for_api.append(
                                        types.Part.from_uri(
                                            file_uri=gcs_uri,
                                            mime_type="video/mp4",
                                        )
                                    )
                                else:
                                    reference_images_for_api.append(
                                        types.Image(
                                            gcs_uri=gcs_uri,
                                            mime_type=parent_item.mime_type,
                                        ),
                                    )

                        if request_dto.reference_video:
                            ref = request_dto.reference_video
                            if ref.type == "media_item":
                                parent_item = await get_active_media_item(
                                    media_repo, ref.id
                                )
                                if (
                                    not parent_item
                                    or not await authorizer.is_allowed(
                                        parent_item
                                    )
                                    or not parent_item.gcs_uris
                                ):
                                    worker_logger.warning(
                                        "Reference media item %s not found, not accessible, or has no uris.",
                                        ref.id,
                                    )
                                    raise ValueError(
                                        f"Reference media item {ref.id} not found or has no uris."
                                    )
                                index = ref.index or 0
                                if not 0 <= index < len(parent_item.gcs_uris):
                                    worker_logger.warning(
                                        "Reference media item %s index %s out of bounds.",
                                        ref.id,
                                        index,
                                    )
                                    raise ValueError(
                                        f"Reference media item {ref.id} index {index} is out of bounds."
                                    )
                                ref_uri = parent_item.gcs_uris[index]
                                is_youtube = isinstance(ref_uri, str) and bool(
                                    extract_youtube_video_id(ref_uri)
                                )
                                if is_youtube:
                                    reference_parts_for_api.append(
                                        types.Part.from_uri(
                                            file_uri=ref_uri,
                                            mime_type="video/mp4",
                                        )
                                    )
                                    source_media_items_list.append(
                                        SourceMediaItemLink(
                                            media_item_id=ref.id,
                                            media_index=index,
                                            role=AssetRoleEnum.YOUTUBE_VIDEO_REFERENCE,
                                        )
                                    )
                                else:
                                    reference_parts_for_api.append(
                                        types.Part.from_uri(
                                            file_uri=ref_uri,
                                            mime_type=parent_item.mime_type,
                                        )
                                    )
                                    source_media_items_list.append(
                                        SourceMediaItemLink(
                                            media_item_id=ref.id,
                                            media_index=index,
                                            role=AssetRoleEnum.VIDEO_REFERENCE,
                                        )
                                    )
                            else:
                                video_asset = await source_asset_repo.get_by_id(
                                    ref.id
                                )
                                if (
                                    not video_asset
                                    or is_asset_deleted(video_asset)
                                    or not await authorizer.is_allowed(
                                        video_asset, allow_system_scope=True
                                    )
                                ):
                                    worker_logger.warning(
                                        "Reference video asset %s not found or not accessible.",
                                        ref.id,
                                    )
                                    raise ValueError(
                                        f"Reference video asset {ref.id} not found."
                                    )
                                is_youtube = (
                                    video_asset.asset_type
                                    == AssetTypeEnum.YOUTUBE_VIDEO
                                    or (
                                        isinstance(
                                            video_asset.external_url, str
                                        )
                                        and bool(
                                            extract_youtube_video_id(
                                                video_asset.external_url
                                            )
                                        )
                                    )
                                )
                                if is_youtube and video_asset.external_url:
                                    reference_parts_for_api.append(
                                        types.Part.from_uri(
                                            file_uri=video_asset.external_url,
                                            mime_type="video/mp4",
                                        )
                                    )
                                    source_assets.append(
                                        SourceAssetLink(
                                            asset_id=ref.id,
                                            role=AssetRoleEnum.YOUTUBE_VIDEO_REFERENCE,
                                        )
                                    )
                                elif video_asset.gcs_uri:
                                    reference_parts_for_api.append(
                                        types.Part.from_uri(
                                            file_uri=video_asset.gcs_uri,
                                            mime_type=video_asset.mime_type,
                                        )
                                    )
                                    source_assets.append(
                                        SourceAssetLink(
                                            asset_id=ref.id,
                                            role=AssetRoleEnum.VIDEO_REFERENCE,
                                        )
                                    )
                                else:
                                    worker_logger.warning(
                                        "Reference video asset %s has no GCS URI or external URL.",
                                        ref.id,
                                    )
                                    raise ValueError(
                                        f"Reference video asset {ref.id} has no valid URI/URL."
                                    )
                    except Exception as ref_err:
                        worker_logger.error(
                            "Image reference resolution failed: %s",
                            ref_err,
                        )
                        await media_repo.update(
                            media_item_id,
                            {
                                "status": JobStatusEnum.FAILED,
                                "error_message": str(ref_err),
                            },
                        )
                        return

                    if request_dto.external_url:
                        youtube_url = request_dto.external_url

                        # Retrieve user_id and workspace_id from the MediaItem being created
                        media_item_obj = await media_repo.get_by_id(
                            media_item_id
                        )
                        if not media_item_obj:
                            worker_logger.error(
                                "MediaItem %s not found in background task.",
                                media_item_id,
                            )
                            raise ValueError(
                                f"MediaItem {media_item_id} not found."
                            )

                        user_id = media_item_obj.user_id
                        if not user_id and media_item_obj.user_email:
                            user = await user_repo.get_by_email(
                                media_item_obj.user_email,
                            )
                            if user:
                                user_id = user.id

                        if not user_id:
                            worker_logger.error(
                                "User ID could not be determined for MediaItem %s.",
                                media_item_id,
                            )
                            raise ValueError("User ID could not be determined.")

                        # Find if there is an existing YouTube SourceAsset for this user
                        youtube_asset = (
                            await source_asset_repo.find_by_external_url(
                                user_id=user_id,
                                external_url=youtube_url,
                            )
                        )
                        if not youtube_asset:
                            # Create a new SourceAsset for this YouTube video
                            from src.common.media_utils import (
                                get_youtube_aspect_ratio,
                            )

                            new_asset_model = SourceAssetModel(
                                workspace_id=media_item_obj.workspace_id,
                                user_id=user_id,
                                gcs_uri=None,
                                original_filename="YouTube Video",
                                mime_type=MimeTypeEnum.VIDEO_MP4,
                                aspect_ratio=get_youtube_aspect_ratio(
                                    youtube_url
                                ),
                                file_hash=None,
                                scope=AssetScopeEnum.PRIVATE,
                                asset_type=AssetTypeEnum.YOUTUBE_VIDEO,
                                external_url=youtube_url,
                            )
                            youtube_asset = await source_asset_repo.create(
                                new_asset_model
                            )

                        source_assets.append(
                            SourceAssetLink(
                                asset_id=youtube_asset.id,
                                role=AssetRoleEnum.YOUTUBE_VIDEO_REFERENCE,
                            )
                        )

                        reference_parts_for_api.append(
                            types.Part.from_uri(
                                file_uri=youtube_url,
                                mime_type="video/mp4",
                            )
                        )

                    all_generated_images: list[types.GeneratedImage] = []

                    try:
                        # --- PATH 1: TEXT-TO-IMAGE GENERATION ---
                        if (
                            not reference_images_for_api
                            and not reference_parts_for_api
                        ):
                            model = request_dto.generation_model
                            if model.is_gemini_image_model:
                                # --- GEMINI FLASH TEXT-TO-IMAGE ---
                                # Run async tasks in the worker's event loop
                                tasks = [
                                    asyncio.to_thread(
                                        gemini_generate_image,
                                        gcs_service=gcs_service,
                                        vertexai_client=client,
                                        prompt=request_dto.prompt,
                                        model=request_dto.generation_model,
                                        bucket_name=gcs_service.bucket_name,
                                        aspect_ratio=request_dto.aspect_ratio,
                                        google_search=request_dto.google_search,
                                        resolution=request_dto.resolution,
                                    )
                                    for _ in range(request_dto.number_of_media)
                                ]
                                gemini_images_response = await asyncio.gather(
                                    *tasks
                                )
                                all_generated_images = [
                                    img
                                    for img, _ in gemini_images_response
                                    if img
                                ]
                                # Store grounding metadata from the first image
                                # (assuming it applies to all in the batch for
                                # now)
                                if (
                                    gemini_images_response
                                    and gemini_images_response[0][1]
                                ):
                                    grounding_metadata = gemini_images_response[
                                        0
                                    ][1]
                            else:
                                # --- OTHER IMAGEN MODELS (TEXT-TO-IMAGE):
                                # Single Batch API Call ---
                                for attempt in range(3):
                                    try:
                                        images_imagen_response = await asyncio.to_thread(
                                            client.models.generate_images,
                                            model=request_dto.generation_model,
                                            prompt=request_dto.prompt,
                                            config=types.GenerateImagesConfig(
                                                number_of_images=(
                                                    request_dto.number_of_media
                                                ),
                                                output_gcs_uri=(
                                                    gcs_output_directory
                                                ),
                                                aspect_ratio=getattr(
                                                    request_dto.aspect_ratio,
                                                    "value",
                                                    request_dto.aspect_ratio,
                                                ),
                                                negative_prompt=(
                                                    request_dto.negative_prompt
                                                ),
                                                add_watermark=(
                                                    request_dto.add_watermark
                                                ),
                                                image_size=request_dto.resolution,
                                            ),
                                        )
                                        break
                                    except Exception as e:
                                        if "429" in str(e) and attempt < 2:
                                            time.sleep(
                                                2**attempt + random.random()
                                            )
                                            continue
                                        raise e
                                all_generated_images = (
                                    images_imagen_response.generated_images
                                    or []
                                )
                        # --- PATH 2: IMAGE EDITING (IMAGE-TO-IMAGE) ---
                        elif request_dto.generation_model.is_gemini_image_model:
                            # --- GEMINI FLASH IMAGE-TO-IMAGE ---
                            tasks = [
                                asyncio.to_thread(
                                    gemini_generate_image,
                                    gcs_service=gcs_service,
                                    vertexai_client=client,
                                    model=request_dto.generation_model,
                                    prompt=request_dto.prompt,
                                    bucket_name=gcs_service.bucket_name,
                                    reference_images=reference_images_for_api,
                                    reference_parts=reference_parts_for_api,
                                    aspect_ratio=request_dto.aspect_ratio,
                                    google_search=request_dto.google_search,
                                    resolution=request_dto.resolution,
                                )
                                for _ in range(request_dto.number_of_media)
                            ]
                            gemini_images_response = await asyncio.gather(
                                *tasks
                            )
                            all_generated_images = [
                                img for img, _ in gemini_images_response if img
                            ]
                            # Store grounding metadata from the first image
                            if (
                                gemini_images_response
                                and gemini_images_response[0][1]
                            ):
                                grounding_metadata = gemini_images_response[0][
                                    1
                                ]
                        else:
                            # --- IMAGEN MODELS (IMAGE-TO-IMAGE) ---
                            # The DTO validation ensures we only have one
                            # source image here.
                            raw_ref_image = types._ReferenceImageAPI(
                                reference_id=1,
                                reference_image=reference_images_for_api[0],
                            )
                            for attempt in range(3):
                                try:
                                    response = await asyncio.to_thread(
                                        client.models.edit_image,
                                        model=request_dto.generation_model,
                                        prompt=request_dto.prompt,
                                        reference_images=[raw_ref_image],
                                        config=types.EditImageConfig(
                                            edit_mode=(
                                                types.EditMode.EDIT_MODE_DEFAULT
                                            ),
                                            number_of_images=(
                                                request_dto.number_of_media
                                            ),
                                            output_gcs_uri=gcs_output_directory,
                                        ),
                                    )
                                    break
                                except Exception as e:
                                    if "429" in str(e) and attempt < 2:
                                        time.sleep(2**attempt + random.random())
                                        continue
                                    raise e
                            all_generated_images.extend(
                                response.generated_images or [],
                            )

                        if not all_generated_images:
                            await media_repo.update(
                                media_item_id,
                                {
                                    "status": JobStatusEnum.FAILED,
                                    "error_message": "No images generated",
                                },
                            )
                            return

                        # --- UNIFIED PROCESSING AND SAVING ---
                        # Create the list of permanent GCS URIs and the
                        # response for the frontend
                        valid_generated_images = [
                            img
                            for img in all_generated_images
                            if img.image and img.image.gcs_uri
                        ]
                        mime_type: MimeTypeEnum = (
                            MimeTypeEnum.IMAGE_PNG
                            if valid_generated_images[0].image
                            and valid_generated_images[0].image.mime_type
                            == MimeTypeEnum.IMAGE_PNG
                            else MimeTypeEnum.IMAGE_JPEG
                        )

                        # 1. Upscale images if needed
                        if request_dto.upscale_factor:
                            active_model = (
                                GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE.value
                            )
                            active_location = "global"
                            upscale_dtos: list[UpscaleImagenDto] = [
                                UpscaleImagenDto(
                                    generation_model=(
                                        GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE
                                    ),
                                    user_image=img.image.gcs_uri or "",
                                    mime_type=(
                                        MimeTypeEnum.IMAGE_PNG
                                        if img.image.mime_type
                                        == MimeTypeEnum.IMAGE_PNG.value
                                        else MimeTypeEnum.IMAGE_JPEG
                                    ),
                                    upscale_factor=request_dto.upscale_factor,
                                )
                                for img in valid_generated_images
                                if img.image
                            ]
                            # Instantiate a temporary service to use its
                            # upscale_image method
                            service = ImagenService(
                                media_repo=media_repo,
                                source_asset_repo=source_asset_repo,
                                gemini_service=gemini_service,
                                gcs_service=gcs_service,
                                iam_signer_credentials=iam_signer_credentials,
                            )
                            tasks = [
                                service.upscale_image(request_dto=dto)
                                for dto in upscale_dtos
                            ]
                            upscale_images = await asyncio.gather(*tasks)

                            permanent_gcs_uris = [
                                img.image.gcs_uri
                                for img in upscale_images
                                if img and img.image and img.image.gcs_uri
                            ]
                        else:
                            permanent_gcs_uris = [
                                img.image.gcs_uri
                                for img in valid_generated_images
                                if img.image and img.image.gcs_uri
                            ]

                        # Generate thumbnails
                        thumbnail_uris = []
                        for uri in permanent_gcs_uris:
                            thumb_uri = generate_image_thumbnail_from_gcs(
                                gcs_service,
                                uri,
                            )
                            if thumb_uri:
                                thumbnail_uris.append(thumb_uri)
                            else:
                                thumbnail_uris.append(uri)

                        end_time = time.monotonic()
                        generation_time = end_time - start_time

                        # Update the MediaItem in Firestore
                        update_data = {
                            "status": JobStatusEnum.COMPLETED,
                            "prompt": rewritten_prompt,
                            "gcs_uris": permanent_gcs_uris,
                            "thumbnail_uris": thumbnail_uris,
                            "generation_time": generation_time,
                            "num_media": len(permanent_gcs_uris),
                            "grounding_metadata": grounding_metadata,
                            "source_assets": (
                                [sa.model_dump() for sa in source_assets]
                                if source_assets
                                else None
                            ),
                            "source_media_items": (
                                [
                                    smi.model_dump()
                                    for smi in source_media_items_list
                                ]
                                if source_media_items_list
                                else None
                            ),
                            "mime_type": mime_type,
                        }

                        if (
                            request_dto.metadata_generation_model
                            and permanent_gcs_uris
                        ):
                            try:
                                metadata = await asyncio.to_thread(
                                    gemini_service.generate_media_metadata,
                                    prompt=(
                                        "Describe these generated images based"
                                        f" on prompt: {rewritten_prompt}"
                                    ),
                                    media_uris=permanent_gcs_uris,
                                    model_name=request_dto.metadata_generation_model,
                                    mime_type=(
                                        mime_type.value
                                        if hasattr(mime_type, "value")
                                        else mime_type
                                    ),
                                )
                                if "titles" in metadata:
                                    update_data["titles"] = metadata["titles"]
                                if "descriptions" in metadata:
                                    update_data["descriptions"] = metadata[
                                        "descriptions"
                                    ]
                            except Exception as e:
                                worker_logger.warning(
                                    "Failed to generate media metadata: %s",
                                    e,
                                )

                        await media_repo.update(media_item_id, update_data)
                        await record_lineage_safely(
                            getattr(media_repo, "db", None),
                            workspace_id=request_dto.workspace_id,
                            child_type=LineageItemTypeEnum.MEDIA_ITEM,
                            child_id=media_item_id,
                            child_mime_type=mime_type,
                            user_prompt=raw_user_prompt,
                            source_assets=source_assets,
                            source_media_items=source_media_items_list,
                        )
                        worker_logger.info(
                            "Successfully processed image job %s",
                            media_item_id,
                        )

                    except Exception as e:
                        worker_logger.error(
                            "Image generation API call failed: %s",
                            e,
                            exc_info=True,
                        )
                        friendly_error = format_vertex_model_error(
                            e,
                            model_name=active_model,
                            location=active_location,
                        )
                        await media_repo.update(
                            media_item_id,
                            {
                                "status": JobStatusEnum.FAILED,
                                "error_message": friendly_error or str(e),
                            },
                        )

        loop.run_until_complete(_async_worker())
        loop.close()

    except Exception as e:
        worker_logger.error(
            "Image generation task failed: %s", e, exc_info=True
        )
        # We can't easily update DB here if the loop failed or session failed,
        # but we can try to create a fresh one if needed, or just log.
        # For now, just log as we might not have a loop.


# --- STANDALONE WORKER FUNCTION ---
def _process_upload_upscale_in_background(
    media_item_id: int,
    workspace_id: int,
    user: UserModel,
    gcs_uri: str | None,
    file_bytes: bytes | None,
    filename: str | None,
    upscale_factor: str | None,
    # original_filename is unused
    aspect_ratio: AspectRatioEnum | None,
    asset_type: AssetTypeEnum | None = None,
    source_asset_id: int | str | None = None,
    media_item_id_existing: int | None = None,
    mime_type: str | None = None,
    scope: AssetScopeEnum | None = None,
    enhance_input_image: bool | None = None,
    image_preservation_factor: float | None = None,
    media_index: int = 0,
):
    """Background worker to handle image upscale, GCS upload, and DB update."""
    # time is removed

    # google.cloud.logging moved to top level

    # Inner imports moved or removed
    # Remaining redundant inner imports removed
    # Redundant inner imports removed
    from src.source_assets.source_asset_service import SourceAssetService

    worker_logger = logging.getLogger(f"upscale_worker.{media_item_id}")
    worker_logger.setLevel(logging.INFO)

    try:
        # Configure logging for the worker process
        if worker_logger.hasHandlers():
            worker_logger.handlers.clear()

        if os.getenv("ENVIRONMENT") == "production":
            log_client = LoggerClient()
            handler = CloudLoggingHandler(
                log_client,
                name=f"upscale_worker.{media_item_id}",
            )
            worker_logger.addHandler(handler)
        else:
            handler = logging.StreamHandler(sys.stdout)
            formatter = logging.Formatter(
                "%(asctime)s - [UPSCLAE_WORKER] - %(levelname)s - %(message)s",
            )
            handler.setFormatter(formatter)
            worker_logger.addHandler(handler)

        # Create a new event loop for this process
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        # WorkerDatabase moved to top level

        async def _async_worker():
            async with WorkerDatabase() as db_factory:
                async with db_factory() as db:
                    # Instantiate Repositories
                    media_repo = MediaRepository(db)
                    source_asset_repo = SourceAssetRepository(db)
                    brand_repo = BrandGuidelineRepository(db)

                    # Instantiate Services
                    iam_signer = IamSignerCredentials()
                    gcs_service = GcsService()
                    gemini_service = GeminiService(
                        brand_guideline_repo=brand_repo
                    )

                    # Instantiate ImagenService
                    imagen_service = ImagenService(
                        iam_signer_credentials=iam_signer,
                        media_repo=media_repo,
                        gemini_service=gemini_service,
                        gcs_service=gcs_service,
                        source_asset_repo=source_asset_repo,
                    )

                    # Instantiate SourceAssetService for upload handling
                    source_asset_service = SourceAssetService(
                        repo=source_asset_repo,
                        gcs_service=gcs_service,
                        iam_signer=iam_signer,
                        imagen_service=imagen_service,
                    )

                    _ = gcs_uri  # Caller-supplied URIs must not be used directly
                    final_upscaled_uri = None
                    final_original_uri = None
                    resolved_input_mime = _resolve_upscale_mime_type(mime_type)
                    used_source_asset_id = None
                    used_media_index = max(0, int(media_index or 0))

                    inherited_titles = None
                    inherited_descriptions = None
                    active_upscale_model = (
                        GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE.value
                    )

                    try:
                        start_time = time.monotonic()
                        authorizer = WorkerReferenceAuthorizer(
                            db, workspace_id, user=user
                        )

                        # --- Case 1: New file upload ---
                        if file_bytes:
                            if not filename:
                                raise ValueError(
                                    "Filename is required for new file "
                                    "uploads.",
                                )

                            nb3_enabled = bool(
                                (
                                    config_service.NANO_BANANA_3_MODEL_ID or ""
                                ).strip()
                            )
                            asset_response = (
                                await source_asset_service.upload_asset(
                                    user=user,
                                    file_bytes=file_bytes,
                                    filename=filename,
                                    workspace_id=workspace_id,
                                    mime_type=mime_type,
                                    scope=scope,
                                    asset_type=asset_type,
                                    aspect_ratio=aspect_ratio,
                                    upscale_factor=(
                                        None if nb3_enabled else upscale_factor
                                    ),
                                    enhance_input_image=enhance_input_image,
                                    image_preservation_factor=(
                                        image_preservation_factor
                                    ),
                                )
                            )

                            final_original_uri = (
                                asset_response.original_gcs_uri
                                or asset_response.gcs_uri
                            )
                            used_source_asset_id = asset_response.id
                            inherited_titles = asset_response.titles
                            inherited_descriptions = asset_response.descriptions

                            if nb3_enabled and upscale_factor:
                                active_upscale_model = (
                                    GenerationModelEnum.GEMINI_NANO_BANANA_3.value
                                )
                                _, _, final_upscaled_uri = (
                                    await upscale_bytes_via_nb3(
                                        gcs_service,
                                        file_bytes,
                                        resolved_input_mime.value,
                                        upscale_factor,
                                    )
                                )
                                if not final_upscaled_uri:
                                    raise ValueError(
                                        "Upscaling returned no URI"
                                    )
                            elif nb3_enabled:
                                final_upscaled_uri = final_original_uri
                            else:
                                final_upscaled_uri = asset_response.gcs_uri

                        # --- Case 2: Existing SourceAsset ---
                        elif (
                            source_asset_id is not None
                            and source_asset_id != ""
                        ):
                            try:
                                parsed_asset_id = int(source_asset_id)
                            except (ValueError, TypeError) as exc:
                                raise ValueError(
                                    f"Invalid source asset id: {source_asset_id}"
                                ) from exc
                            existing_asset = (
                                await source_asset_repo.get_by_id(
                                    parsed_asset_id,
                                )
                                if parsed_asset_id > 0
                                else None
                            )
                            if (
                                not existing_asset
                                or is_asset_deleted(existing_asset)
                                or not await authorizer.is_allowed(
                                    existing_asset, allow_system_scope=True
                                )
                            ):
                                raise ValueError(
                                    f"Source asset {source_asset_id} not found "
                                    "or not accessible",
                                )
                            final_original_uri = existing_asset.gcs_uri
                            resolved_input_mime = _resolve_upscale_mime_type(
                                existing_asset.mime_type or mime_type,
                                final_original_uri,
                            )
                            used_source_asset_id = existing_asset.id
                            inherited_titles = existing_asset.titles
                            inherited_descriptions = existing_asset.descriptions
                            if (
                                not inherited_titles
                                and existing_asset.original_filename
                            ):
                                inherited_titles = [
                                    existing_asset.original_filename
                                ]

                        # --- Case 3: Existing MediaItem ---
                        elif media_item_id_existing:
                            existing_media = await get_active_media_item(
                                media_repo,
                                media_item_id_existing,
                            )
                            if (
                                not existing_media
                                or not await authorizer.is_allowed(
                                    existing_media
                                )
                            ):
                                raise ValueError(
                                    f"Media item {media_item_id_existing} "
                                    "not found or not accessible",
                                )

                            if existing_media.original_gcs_uris:
                                safe_orig_idx = (
                                    used_media_index
                                    if 0
                                    <= used_media_index
                                    < len(existing_media.original_gcs_uris)
                                    else 0
                                )
                                final_original_uri = (
                                    existing_media.original_gcs_uris[
                                        safe_orig_idx
                                    ]
                                )
                                used_media_index = safe_orig_idx
                            elif existing_media.gcs_uris:
                                safe_gen_idx = (
                                    used_media_index
                                    if 0
                                    <= used_media_index
                                    < len(existing_media.gcs_uris)
                                    else 0
                                )
                                final_original_uri = existing_media.gcs_uris[
                                    safe_gen_idx
                                ]
                                used_media_index = safe_gen_idx
                            else:
                                raise ValueError(
                                    f"Media item {media_item_id_existing} "
                                    "has no usable URIs",
                                )
                            resolved_input_mime = _resolve_upscale_mime_type(
                                existing_media.mime_type or mime_type,
                                final_original_uri,
                            )
                            inherited_titles = existing_media.titles
                            inherited_descriptions = existing_media.descriptions

                        else:
                            raise ValueError(
                                "Either file_bytes, source_asset_id, or "
                                "media_item_id_existing is required."
                            )

                        # --- Perform Upscaling ---
                        if not final_original_uri and not final_upscaled_uri:
                            raise ValueError(
                                "No valid source URI found for upscaling."
                            )

                        if not final_upscaled_uri:
                            # Only upscale if we haven't already done it via
                            # upload_asset
                            # And only if upscale_factor is provided
                            if upscale_factor:
                                preview_model = (
                                    GenerationModelEnum.GEMINI_NANO_BANANA_3
                                    if (
                                        config_service.NANO_BANANA_3_MODEL_ID
                                        or ""
                                    ).strip()
                                    else GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE
                                )
                                active_upscale_model = preview_model.value
                                raw_bucket = (
                                    imagen_service.gcs_service.bucket_name
                                )
                                target_bucket = (
                                    raw_bucket.strip()
                                    if isinstance(raw_bucket, str)
                                    and raw_bucket.strip()
                                    else None
                                )
                                validate_app_gcs_uri(
                                    final_original_uri,
                                    target_bucket,
                                    strict=False,
                                )
                                upscale_dto = UpscaleImagenDto.model_construct(
                                    user_image=final_original_uri,
                                    upscale_factor=upscale_factor,
                                    include_rai_reason=True,
                                    mime_type=resolved_input_mime,
                                    generation_model=preview_model,
                                    enhance_input_image=enhance_input_image
                                    or False,
                                    image_preservation_factor=(
                                        image_preservation_factor
                                    ),
                                )

                                upscaled_result = (
                                    await imagen_service.upscale_image(
                                        upscale_dto,
                                    )
                                )

                                if (
                                    upscaled_result
                                    and upscaled_result.image
                                    and upscaled_result.image.gcs_uri
                                ):
                                    final_upscaled_uri = (
                                        upscaled_result.image.gcs_uri
                                    )
                                else:
                                    raise ValueError(
                                        "Upscaling returned no URI"
                                    )
                            else:
                                # No upscale requested, use original as the
                                # result
                                final_upscaled_uri = final_original_uri

                        # --- Finalize ---
                        source_assets_list = []
                        source_media_items_list = []
                        if used_source_asset_id:
                            source_assets_list.append(
                                SourceAssetLink(
                                    asset_id=int(used_source_asset_id),
                                    role=AssetRoleEnum.INPUT,
                                ).model_dump(),
                            )
                        elif media_item_id_existing:
                            source_media_items_list.append(
                                SourceMediaItemLink(
                                    media_item_id=int(media_item_id_existing),
                                    media_index=used_media_index,
                                    role=AssetRoleEnum.INPUT,
                                ).model_dump(),
                            )

                        # Generate thumbnail
                        thumbnail_uris = []
                        if final_upscaled_uri:
                            thumb_uri = generate_image_thumbnail_from_gcs(
                                gcs_service,
                                final_upscaled_uri,
                            )
                            if thumb_uri:
                                thumbnail_uris.append(thumb_uri)
                            else:
                                thumbnail_uris.append(final_upscaled_uri)

                        # Determine titles & descriptions
                        final_titles = inherited_titles
                        final_descriptions = inherited_descriptions

                        uri_for_metadata = (
                            final_original_uri or final_upscaled_uri
                        )
                        if (
                            not final_titles or not final_descriptions
                        ) and uri_for_metadata:
                            try:
                                metadata = await asyncio.to_thread(
                                    gemini_service.generate_media_metadata,
                                    prompt="Describe this image in detail.",
                                    media_uris=[uri_for_metadata],
                                    model_name=config_service.GEMINI_MODEL_ID,
                                    mime_type=_resolve_upscale_mime_type(
                                        resolved_input_mime,
                                        uri_for_metadata,
                                    ).value,
                                )
                                if not final_titles and "titles" in metadata:
                                    final_titles = metadata["titles"]
                                if (
                                    not final_descriptions
                                    and "descriptions" in metadata
                                ):
                                    final_descriptions = metadata[
                                        "descriptions"
                                    ]
                            except Exception as e:
                                worker_logger.warning(
                                    "Failed to generate media metadata for upscaled image: %s",
                                    e,
                                )

                        end_time = time.monotonic()
                        generation_time = end_time - start_time

                        update_data = {
                            "status": JobStatusEnum.COMPLETED,
                            "gcs_uris": [final_upscaled_uri],
                            "original_gcs_uris": (
                                [final_original_uri]
                                if final_original_uri
                                else []
                            ),
                            "thumbnail_uris": thumbnail_uris,
                            "generation_time": generation_time,
                            "num_media": 1,
                            "mime_type": MimeTypeEnum.IMAGE_PNG,
                            "titles": final_titles,
                            "descriptions": final_descriptions,
                            "source_assets": (
                                source_assets_list
                                if source_assets_list
                                else None
                            ),
                        }
                        if source_media_items_list:
                            update_data["source_media_items"] = (
                                source_media_items_list
                            )
                        await media_repo.update(media_item_id, update_data)

                        upscale_summary = (
                            f"Upscaled ({upscale_factor})"
                            if upscale_factor
                            else "Upscaled image"
                        )
                        upscale_primary: ExplicitPrimarySpec | None = None
                        if media_item_id_existing:
                            upscale_primary = ExplicitPrimarySpec(
                                parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                                parent_id=int(media_item_id_existing),
                                parent_index=used_media_index,
                                role=LineageRoleEnum.UPSCALE_SOURCE.value,
                                action_summary=upscale_summary,
                            )
                        elif used_source_asset_id:
                            upscale_primary = ExplicitPrimarySpec(
                                parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                                parent_id=int(used_source_asset_id),
                                parent_index=0,
                                role=LineageRoleEnum.UPSCALE_SOURCE.value,
                                action_summary=upscale_summary,
                            )
                        await record_lineage_safely(
                            getattr(media_repo, "db", None),
                            workspace_id=workspace_id,
                            child_type=LineageItemTypeEnum.MEDIA_ITEM,
                            child_id=media_item_id,
                            child_mime_type=MimeTypeEnum.IMAGE_PNG,
                            source_assets=source_assets_list,
                            source_media_items=source_media_items_list,
                            explicit_primary=upscale_primary,
                        )
                        worker_logger.info(
                            "Upscale job %s completed successfully.",
                            media_item_id,
                        )

                    except Exception as e:
                        worker_logger.error(
                            "Upscale job failure: %s",
                            e,
                            exc_info=True,
                        )
                        friendly_error = (
                            format_nb3_vertex_error(
                                e,
                                model_name=resolve_nano_banana_3_vertex_model(
                                    config_service.NANO_BANANA_3_MODEL_ID
                                ),
                                location=config_service.NANO_BANANA_3_LOCATION,
                            )
                            if is_nano_banana_3_model(active_upscale_model)
                            else format_vertex_model_error(
                                e,
                                model_name=active_upscale_model,
                                location="global",
                            )
                        )
                        await maybe_rollback(media_repo.db)
                        await media_repo.update(
                            media_item_id,
                            {
                                "status": JobStatusEnum.FAILED,
                                "error_message": friendly_error
                                or scrub_auth_secrets(str(e)),
                            },
                        )

        loop.run_until_complete(_async_worker())
        loop.close()

    except Exception as e:
        worker_logger.error(
            "Image generation task failed: %s", e, exc_info=True
        )


class ImagenService:
    """Service for handling image generation and upscaling."""

    def __init__(
        self,
        iam_signer_credentials: IamSignerCredentials = Depends(),
        media_repo: MediaRepository = Depends(),
        gemini_service: GeminiService = Depends(),
        gcs_service: GcsService = Depends(),
        source_asset_repo: SourceAssetRepository = Depends(),
    ):
        """Initializes the service with its dependencies."""
        self.iam_signer_credentials = iam_signer_credentials
        self.media_repo = media_repo
        self.gemini_service = gemini_service
        self.gcs_service = gcs_service
        self.source_asset_repo = source_asset_repo
        self.cfg = config_service

    @staticmethod
    def _collect_imagen_input_ids(
        request_dto: CreateImagenDto,
    ) -> tuple[list[int], list[int]]:
        media_ids = [
            item.media_item_id
            for item in (request_dto.source_media_items or [])
        ]
        asset_ids = list(request_dto.source_asset_ids or [])
        if request_dto.parent_media_item_id is not None:
            media_ids.append(request_dto.parent_media_item_id)
        if request_dto.reference_video is not None:
            if request_dto.reference_video.type == "media_item":
                media_ids.append(request_dto.reference_video.id)
            else:
                asset_ids.append(request_dto.reference_video.id)
        return media_ids, asset_ids

    @staticmethod
    def _collect_vto_input_ids(
        request_dto: VtoDto,
    ) -> tuple[list[int], list[int]]:
        media_ids: list[int] = []
        asset_ids: list[int] = []
        for link in (
            request_dto.person_image,
            request_dto.top_image,
            request_dto.bottom_image,
            request_dto.dress_image,
            request_dto.shoe_image,
        ):
            if link is None:
                continue
            if link.source_asset_id is not None:
                asset_ids.append(link.source_asset_id)
            if link.source_media_item is not None:
                media_ids.append(link.source_media_item.media_item_id)
        if request_dto.parent_media_item_id is not None:
            media_ids.append(request_dto.parent_media_item_id)
        return media_ids, asset_ids

    async def _authorize_generation_target(
        self,
        *,
        user: UserModel,
        workspace_id: int,
        folder_id: int | None,
        context_workspace_id: int | None = None,
        media_ids: list[int] | tuple[int, ...] = (),
        asset_ids: list[int] | tuple[int, ...] = (),
    ) -> GenerationContext:
        await ensure_can_reference_inputs(
            self.media_repo.db,
            user,
            media_item_ids=media_ids,
            source_asset_ids=asset_ids,
        )
        return await resolve_generation_context(
            self.media_repo.db,
            workspace_id,
            user,
            requested_folder_id=folder_id,
            context_workspace_id=context_workspace_id,
        )

    async def _prepare_generation_target(
        self,
        *,
        user: UserModel,
        workspace_id: int,
        folder_id: int | None,
        context_workspace_id: int | None = None,
        media_ids: list[int] | tuple[int, ...] = (),
        asset_ids: list[int] | tuple[int, ...] = (),
        explicit_parent_id: int | None = None,
        source_media_items: list[SourceMediaItemLink] | None = None,
    ) -> tuple[GenerationContext, RevisionLineage, int | None]:
        ctx = await self._authorize_generation_target(
            user=user,
            workspace_id=workspace_id,
            folder_id=folder_id,
            context_workspace_id=context_workspace_id,
            media_ids=media_ids,
            asset_ids=asset_ids,
        )
        lineage = await resolve_revision_lineage(
            self.media_repo.db,
            user,
            ctx.output_workspace_id,
            explicit_parent_id=explicit_parent_id,
            source_media_items=source_media_items,
            requested_folder_id=folder_id,
            resolved_folder_id=ctx.resolved_folder_id,
        )
        effective_folder = effective_revision_folder(
            folder_id, ctx.resolved_folder_id, lineage
        )
        return ctx, lineage, effective_folder

    async def start_upload_upscale_job(
        self,
        user: UserModel,
        executor: ThreadPoolExecutor,
        workspace_id: int,
        mime_type: str,
        # original_filename is removed
        scope: AssetScopeEnum | None = None,
        file_bytes: bytes | None = None,
        filename: str | None = None,
        source_asset_id: int | None = None,
        media_item_id_existing: int | None = None,
        upscale_factor: str | None = None,
        aspect_ratio: AspectRatioEnum | None = None,
        asset_type: AssetTypeEnum | None = None,
        enhance_input_image: bool | None = None,
        image_preservation_factor: float | None = None,
        folder_id: int | None = None,
        parent_media_item_id: int | None = None,
        media_index: int = 0,
    ) -> MediaItemResponse:
        """Starts a background job to upload and/or upscale an image.

        Args:
            user: The current user.
            executor: ThreadPoolExecutor for background tasks.
            workspace_id: The ID of the workspace.
            mime_type: The MIME type of the image.
            # original_filename is removed
            scope: The scope of the asset (e.g., WORKSPACE, USER).
            file_bytes: The bytes of the file if it's a new upload.
            filename: The filename for a new upload.
            source_asset_id: The ID of an existing source asset to upscale.
            media_item_id_existing: The ID of an existing media item to upscale.
            upscale_factor: The factor to upscale the image by (e.g., "x2", "x4").
            aspect_ratio: The aspect ratio of the image.
            asset_type: The type of asset (e.g., IMAGE).
            enhance_input_image: Whether to enhance the input image before upscaling.
            image_preservation_factor: Factor for image preservation during upscaling.
            folder_id: Optional gallery folder of the workspace to save the
                result into; the root folder when omitted.
            parent_media_item_id: Optional parent MediaItem ID for revision lineage.
            media_index: Index of the image within ``media_item_id_existing``.

        Returns:
            A MediaItemResponse representing the placeholder item.
        """

        if source_asset_id is not None and source_asset_id <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid source asset id: {source_asset_id}",
            )
        if media_item_id_existing is not None and media_item_id_existing <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid media item id: {media_item_id_existing}",
            )

        parsed_asset_id: int | None = None
        if not file_bytes:
            if source_asset_id is not None:
                parsed_asset_id = source_asset_id
            if parsed_asset_id is None and not media_item_id_existing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Either a file upload, source_asset_id, or "
                        "media_item_id_existing is required."
                    ),
                )

        ctx = await self._authorize_generation_target(
            user=user,
            workspace_id=workspace_id,
            folder_id=folder_id,
            media_ids=[
                mid
                for mid in (media_item_id_existing, parent_media_item_id)
                if mid
            ],
            asset_ids=(
                [parsed_asset_id] if parsed_asset_id is not None else ()
            ),
        )

        # --- Validation for Existing Assets (Sync Check) ---
        target_gcs_uri = None
        effective_mime_type = mime_type
        if not file_bytes:
            if parsed_asset_id is not None:
                asset = await self.source_asset_repo.get_by_id(parsed_asset_id)
                if not asset or is_asset_deleted(asset):
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Source asset {parsed_asset_id} not found",
                    )
                target_gcs_uri = asset.gcs_uri
                effective_mime_type = _resolve_upscale_mime_type(
                    asset.mime_type, target_gcs_uri
                ).value

            elif media_item_id_existing:
                # It's an existing MediaItem
                media = await get_active_media_item(
                    self.media_repo, media_item_id_existing
                )
                if not media:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Media item {media_item_id_existing} not found",
                    )
                safe_idx = (
                    media_index
                    if media.gcs_uris and 0 <= media_index < len(media.gcs_uris)
                    else 0
                )
                target_gcs_uri = (
                    media.gcs_uris[safe_idx] if media.gcs_uris else None
                )
                effective_mime_type = _resolve_upscale_mime_type(
                    media.mime_type, target_gcs_uri
                ).value

        nb3_enabled = bool(
            (config_service.NANO_BANANA_3_MODEL_ID or "").strip()
        )
        raw_to_check = file_bytes
        if not raw_to_check and target_gcs_uri:
            # Download bytes for validation to ensure error feedback
            raw_to_check = self.gcs_service.download_bytes_from_gcs(
                target_gcs_uri
            )
        if raw_to_check:
            try:
                pil_image = PILImage.open(io.BytesIO(raw_to_check))
                if nb3_enabled and upscale_factor in ("x2", "x3", "x4"):
                    try:
                        validate_upscale_input_bounds(
                            pil_image.width, pil_image.height
                        )
                        tier = map_legacy_upscale_factor_to_tier(
                            pil_image.width,
                            pil_image.height,
                            upscale_factor,
                        )
                        if is_downscale_or_noop(
                            pil_image.width, pil_image.height, tier
                        ):
                            raise ValueError(
                                f"Image ({pil_image.width}x{pil_image.height}) "
                                f"is already at or above {tier}."
                            )
                    except ValueError as err:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail=str(err),
                        ) from err
                elif not nb3_enabled:
                    max_output_pixels = (
                        40000000  # ~40MP limit for Imagen 4 Upscale
                    )

                    current_pixels = pil_image.width * pil_image.height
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
                                f"Image is too large for upscaling to "
                                f"{upscale_factor} times, reduce the Upscale "
                                f"Factor and try again."
                            ),
                        )
            except HTTPException:
                raise
            except Exception as e:
                logger.warning(
                    "Failed to validate existing image resolution for user %s: %s",
                    user.email,
                    e,
                )

        # Acquire stack-root FOR UPDATE lock only after external GCS I/O completes.
        lineage = await resolve_revision_lineage(
            self.media_repo.db,
            user,
            ctx.output_workspace_id,
            explicit_parent_id=parent_media_item_id or media_item_id_existing,
            requested_folder_id=folder_id,
            resolved_folder_id=ctx.resolved_folder_id,
        )
        effective_folder_id = effective_revision_folder(
            folder_id, ctx.resolved_folder_id, lineage
        )

        upload_model = (
            GenerationModelEnum.GEMINI_NANO_BANANA_3
            if nb3_enabled
            else GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE
        )
        # 1. Create Placeholder
        placeholder_item = MediaItemModel(
            workspace_id=ctx.output_workspace_id,
            folder_id=effective_folder_id,
            revision_root_id=lineage.revision_root_id,
            revision_parent_id=lineage.revision_parent_id,
            revision_number=lineage.revision_number,
            user_email=user.email,
            user_id=user.id,
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=upload_model,
            status=JobStatusEnum.PROCESSING,
            aspect_ratio=aspect_ratio or AspectRatioEnum.RATIO_1_1,
            gcs_uris=[],
            original_gcs_uris=[],
            prompt="",
            original_prompt="Upscale Job",
        )

        # Use the returned item which includes the DB-generated ID
        created_item = await self.media_repo.create(placeholder_item)
        media_item_id = created_item.id

        # 3. Submit to Executor
        executor.submit(
            _process_upload_upscale_in_background,
            media_item_id=media_item_id,
            workspace_id=ctx.output_workspace_id,
            user=user,
            gcs_uri=None,
            file_bytes=file_bytes,
            filename=filename,
            upscale_factor=upscale_factor,
            # original_filename=original_filename,
            aspect_ratio=aspect_ratio,
            asset_type=asset_type,
            source_asset_id=parsed_asset_id,
            media_item_id_existing=media_item_id_existing,
            mime_type=effective_mime_type,
            scope=scope,
            enhance_input_image=enhance_input_image,
            image_preservation_factor=image_preservation_factor,
            **({"media_index": media_index} if media_index else {}),
        )

        logger.info(
            "Image upscale job successfully queued.",
            extra={
                "json_fields": {
                    "media_id": created_item.id,
                    "user_email": user.email,
                    "model": upload_model.value,
                },
            },
        )

        return MediaItemResponse(
            **created_item.model_dump(),
            presigned_urls=[],
            original_presigned_urls=[],
        )

    async def start_image_generation_job(
        self,
        request_dto: CreateImagenDto,
        user: UserModel,
        executor: ThreadPoolExecutor,
    ) -> MediaItemResponse:
        """Immediately creates a placeholder MediaItem and starts the image
        generation in the background.
        """
        media_ids, asset_ids = self._collect_imagen_input_ids(request_dto)
        if is_nano_banana_3_model(request_dto.generation_model):
            await ensure_can_reference_inputs(
                self.media_repo.db,
                user,
                media_item_ids=media_ids,
                source_asset_ids=asset_ids,
            )
            ctx = await resolve_generation_context(
                self.media_repo.db,
                request_dto.workspace_id,
                user,
                requested_folder_id=request_dto.folder_id,
                context_workspace_id=request_dto.context_workspace_id,
            )
            folder_parent = await validate_nb3_request(self, request_dto)
            multi_nb3 = request_dto.number_of_media > 1
            lineage = await resolve_revision_lineage(
                self.media_repo.db,
                user,
                ctx.output_workspace_id,
                explicit_parent_id=(
                    None if multi_nb3 else request_dto.parent_media_item_id
                ),
                source_media_items=(
                    None if multi_nb3 else request_dto.source_media_items
                ),
                requested_folder_id=request_dto.folder_id,
                resolved_folder_id=ctx.resolved_folder_id,
            )
            effective_folder_id = effective_revision_folder(
                request_dto.folder_id, ctx.resolved_folder_id, lineage
            )
            return await start_nb3_generation_job(
                self,
                request_dto,
                user,
                executor,
                ctx=ctx,
                lineage=lineage,
                effective_folder_id=effective_folder_id,
                folder_parent=folder_parent,
                validated=True,
            )
        ctx, lineage, effective_folder_id = (
            await self._prepare_generation_target(
                user=user,
                workspace_id=request_dto.workspace_id,
                folder_id=request_dto.folder_id,
                context_workspace_id=request_dto.context_workspace_id,
                media_ids=media_ids,
                asset_ids=asset_ids,
                explicit_parent_id=request_dto.parent_media_item_id,
                source_media_items=request_dto.source_media_items,
            )
        )
        # Create a placeholder document
        placeholder_item = MediaItemModel(
            workspace_id=ctx.output_workspace_id,
            folder_id=effective_folder_id,
            revision_root_id=lineage.revision_root_id,
            revision_parent_id=lineage.revision_parent_id,
            revision_number=lineage.revision_number,
            user_email=user.email,
            user_id=user.id,
            # Default to PNG, will update if needed
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=request_dto.generation_model,
            original_prompt=request_dto.prompt,
            status=JobStatusEnum.PROCESSING,
            aspect_ratio=request_dto.aspect_ratio,
            style=request_dto.style,
            lighting=request_dto.lighting,
            color_and_tone=request_dto.color_and_tone,
            composition=request_dto.composition,
            negative_prompt=request_dto.negative_prompt,
            google_search=request_dto.google_search,
            resolution=request_dto.resolution,
            comment=request_dto.file_name,
            titles=request_dto.titles,
            descriptions=request_dto.descriptions,
            gcs_uris=[],
        )

        # Save the placeholder to the database immediately
        placeholder_item = await self.media_repo.create(placeholder_item)
        worker_dto = request_dto.model_copy(
            update={
                "workspace_id": ctx.output_workspace_id,
                "context_workspace_id": ctx.brand_workspace_id,
            }
        )

        # Submit the long-running function to the process pool
        executor.submit(
            _process_image_in_background,
            media_item_id=placeholder_item.id,
            request_dto=worker_dto,
            current_user=user,
        )

        logger.info(
            "Image generation job successfully queued.",
            extra={
                "json_fields": {
                    "media_id": placeholder_item.id,
                    "user_email": user.email,
                    "model": request_dto.generation_model,
                },
            },
        )

        return MediaItemResponse(
            **placeholder_item.model_dump(),
            presigned_urls=[],
            presigned_thumbnail_urls=[],
        )

    async def start_vto_generation_job(
        self,
        request_dto: VtoDto,
        user: UserModel,
        executor: ThreadPoolExecutor,
    ) -> MediaItemResponse:
        """Immediately creates a placeholder MediaItem and starts the VTO
        generation in the background.

        Returns:
            The initial MediaItem with a 'processing' status and a
            pre-generated ID.

        """
        media_ids, asset_ids = self._collect_vto_input_ids(request_dto)
        person_source_media = (
            [
                SourceMediaItemLink(
                    media_item_id=request_dto.person_image.source_media_item.media_item_id,
                    media_index=request_dto.person_image.source_media_item.media_index,
                    role=AssetRoleEnum.INPUT,
                )
            ]
            if request_dto.person_image
            and request_dto.person_image.source_media_item
            else None
        )
        ctx, lineage, effective_folder_id = (
            await self._prepare_generation_target(
                user=user,
                workspace_id=request_dto.workspace_id,
                folder_id=request_dto.folder_id,
                context_workspace_id=request_dto.context_workspace_id,
                media_ids=media_ids,
                asset_ids=asset_ids,
                explicit_parent_id=request_dto.parent_media_item_id,
                source_media_items=person_source_media,
            )
        )
        # 2. Create a placeholder document
        # Do not allow manually setting ID for auto-increment columns
        placeholder_item = MediaItemModel(
            workspace_id=ctx.output_workspace_id,
            folder_id=effective_folder_id,
            revision_root_id=lineage.revision_root_id,
            revision_parent_id=lineage.revision_parent_id,
            revision_number=lineage.revision_number,
            user_email=user.email,
            user_id=user.id,
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.VTO,
            aspect_ratio=AspectRatioEnum.RATIO_9_16,
            original_prompt="",
            prompt="",
            status=JobStatusEnum.PROCESSING,
            gcs_uris=[],
        )

        # 3. Save the placeholder to the database immediately
        created_item = await self.media_repo.create(placeholder_item)
        worker_dto = request_dto.model_copy(
            update={
                "workspace_id": ctx.output_workspace_id,
                "context_workspace_id": ctx.brand_workspace_id,
            }
        )

        # 4. Submit the long-running function to the process pool
        executor.submit(
            _process_vto_in_background,
            media_item_id=created_item.id,
            request_dto=worker_dto,
            current_user=user,
        )

        logger.info(
            "VTO generation job successfully queued.",
            extra={
                "json_fields": {
                    "message": "VTO generation job successfully queued.",
                    "media_id": created_item.id,
                    "user_email": user.email,
                    "user_id": user.id,
                },
            },
        )

        # 5. Return the placeholder to the frontend
        return MediaItemResponse(
            **created_item.model_dump(),
            presigned_urls=[],
        )

    async def get_media_item_with_presigned_urls(
        self,
        media_id: str,
    ) -> MediaItemResponse | None:
        """Fetches a MediaItem by its ID and enriches it with presigned URLs.

        Args:
            media_id: The unique ID of the media item.

        Returns:
            A MediaItemResponse object with presigned URLs, or None if
            not found.

        """
        # 1. Fetch the base document from Firestore
        media_item = await self.media_repo.get_by_id(media_id)
        if not media_item:
            return None

        # 2. Create tasks to generate all presigned URLs in parallel
        presigned_url_tasks = [
            asyncio.to_thread(
                self.iam_signer_credentials.generate_presigned_url, uri
            )
            for uri in media_item.gcs_uris
        ]

        # 3. Execute all URL generation tasks concurrently
        presigned_urls = await asyncio.gather(*presigned_url_tasks)

        # 4. Construct the final response DTO
        return MediaItemResponse(
            **media_item.model_dump(),
            presigned_urls=presigned_urls,
        )

    async def _authorize_upscale_gcs_uri(
        self,
        gcs_uri: str,
        user: UserModel,
    ) -> None:
        """Verifies that a caller-supplied gs:// URI belongs to an authorized record."""
        bucket_name = (self.gcs_service.bucket_name or "").strip()
        if not bucket_name:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Storage bucket is not configured.",
            )
        expected_prefix = f"gs://{bucket_name}/"
        if not gcs_uri.startswith(expected_prefix):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this image URI.",
            )

        try:
            validate_app_gcs_uri(gcs_uri, bucket_name)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid GCS URI path.",
            ) from exc

        db = self.media_repo.db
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
        ws_auth = WorkspaceAuth(WorkspaceRepository(db))
        for ws_id in candidate_ws_ids:
            try:
                await ws_auth.authorize(ws_id, user)
                return
            except HTTPException:
                continue

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this image URI.",
        )

    @staticmethod
    def _normalize_upscale_input(raw_image: str | None) -> tuple[str, bool]:
        """Normalizes upscale image input and validates its URI scheme."""
        user_image_input = (raw_image or "").strip()
        if not user_image_input:
            raise ValueError("Image input is required.")
        lower_input = user_image_input.lower()
        if lower_input.startswith(("http://", "https://")):
            raise ValueError(
                "HTTP/HTTPS image URIs are not supported for upscaling."
            )
        if lower_input.startswith("gs://"):
            if not user_image_input.startswith("gs://"):
                raise ValueError("GCS URI scheme must be lowercase gs://.")
            return user_image_input, True
        return user_image_input, False

    async def upscale_image_for_user(
        self,
        request_dto: UpscaleImagenDto,
        user: UserModel,
    ) -> ImageGenerationResult | None:
        """Authorizes a caller-supplied image input and upscales it."""
        user_image_input, is_gcs_uri = self._normalize_upscale_input(
            request_dto.user_image
        )
        if is_gcs_uri:
            await self._authorize_upscale_gcs_uri(user_image_input, user)

        try:
            return await self.upscale_image(request_dto=request_dto)
        except HTTPException:
            raise
        except Exception as e:
            friendly_error = (
                format_nb3_vertex_error(
                    e,
                    model_name=resolve_nano_banana_3_vertex_model(
                        config_service.NANO_BANANA_3_MODEL_ID
                    ),
                    location=config_service.NANO_BANANA_3_LOCATION,
                )
                if is_nano_banana_3_model(request_dto.generation_model)
                else format_vertex_model_error(
                    e,
                    model_name=request_dto.generation_model.value,
                    location="global",
                )
            )
            if friendly_error:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=friendly_error,
                ) from e
            raise

    async def upscale_image(
        self,
        request_dto: UpscaleImagenDto,
    ) -> ImageGenerationResult | None:
        """Upscale an image."""
        try:
            # Handle user_image as GCS URI or base64 and retrieve original dimensions
            orig_bytes: bytes | None = None
            mime_type_str = (
                request_dto.mime_type.value
                if hasattr(request_dto.mime_type, "value")
                else request_dto.mime_type
            )
            user_image_input, is_gcs_uri = self._normalize_upscale_input(
                request_dto.user_image
            )
            if is_gcs_uri:
                validate_app_gcs_uri(
                    user_image_input,
                    self.gcs_service.bucket_name,
                    strict=False,
                )
                image_for_api = types.Image(
                    gcs_uri=user_image_input,
                    mime_type=mime_type_str,
                )
                orig_bytes = self.gcs_service.download_bytes_from_gcs(
                    user_image_input,
                )
            else:
                try:
                    orig_bytes = base64.b64decode(
                        user_image_input, validate=True
                    )
                except (binascii.Error, ValueError) as exc:
                    raise ValueError("Invalid base64 image payload.") from exc
                if not orig_bytes:
                    raise ValueError("Invalid base64 image payload.")
                image_for_api = types.Image(
                    image_bytes=orig_bytes,
                    mime_type=mime_type_str,
                )

            if is_nano_banana_3_model(request_dto.generation_model):
                if not orig_bytes:
                    raise ValueError(
                        "Upscale source image could not be loaded."
                    )
                _, out_mime, nb3_uri = await upscale_bytes_via_nb3(
                    self.gcs_service,
                    orig_bytes,
                    mime_type_str,
                    request_dto.upscale_factor or "x2",
                )
                return ImageGenerationResult(
                    enhanced_prompt="NB3 Clean Upscale",
                    rai_filtered_reason="",
                    image=CustomImagenResult(
                        gcs_uri=nb3_uri,
                        encoded_image="",
                        mime_type=MimeTypeEnum(out_mime),
                        presigned_url="",
                    ),
                )

            # Determine original dimensions
            orig_w, orig_h = None, None
            if orig_bytes:
                try:
                    with PILImage.open(io.BytesIO(orig_bytes)) as raw_pil:
                        orig_w, orig_h = raw_pil.size
                        if raw_pil.getexif().get(274) in (5, 6, 7, 8):
                            orig_w, orig_h = orig_h, orig_w
                except Exception as dim_err:
                    logger.warning(
                        "Could not read input image dimensions: %s", dim_err
                    )

            # Calculate target dimensions based on upscale factor and 4K limit
            factor_map = {"x2": 2, "x3": 3, "x4": 4}
            factor = factor_map.get(request_dto.upscale_factor or "x2", 2)

            target_w, target_h = None, None
            if orig_w and orig_h:
                raw_target_w = orig_w * factor
                raw_target_h = orig_h * factor
                max_4k_dim = 4096
                if max(raw_target_w, raw_target_h) > max_4k_dim:
                    scale = max_4k_dim / max(raw_target_w, raw_target_h)
                    target_w = max(1, round(raw_target_w * scale))
                    target_h = max(1, round(raw_target_h * scale))
                else:
                    target_w = raw_target_w
                    target_h = raw_target_h

            resolution = (
                "4K"
                if (target_w and target_h and max(target_w, target_h) > 2048)
                or request_dto.upscale_factor in ("x3", "x4")
                else "2K"
            )
            prompt_parts = [
                "Upscale and enhance this image to ultra-high resolution."
            ]

            if request_dto.enhance_input_image:
                prompt_parts.append(
                    "Apply active enhancement: aggressively suppress noise, eliminate JPEG and compression artifacts, "
                    "deblur, and clean up compression distortions while restoring sharp clarity."
                )

            if request_dto.image_preservation_factor is not None:
                preservation = request_dto.image_preservation_factor
                if preservation >= 0.75:
                    prompt_parts.append(
                        f"Image preservation factor is {preservation:.2f} (strict preservation): "
                        "Strictly and faithfully preserve the exact pixel structure, composition, colors, lighting, "
                        "subjects, textures, background, and text with minimal deviation from the original image."
                    )
                elif preservation >= 0.4:
                    prompt_parts.append(
                        f"Image preservation factor is {preservation:.2f} (balanced preservation): "
                        "Maintain high fidelity to the original composition, colors, and subject matter while "
                        "rendering enhanced high-frequency details and clarity."
                    )
                else:
                    prompt_parts.append(
                        f"Image preservation factor is {preservation:.2f} (creative detail generation): "
                        "Prioritize synthesizing rich, crisp, and high-frequency textures and details while "
                        "respecting the general structure and subject of the original image."
                    )
            else:
                prompt_parts.append(
                    "Faithfully preserve the exact composition, colors, lighting, subjects, "
                    "background, and text from the original image while increasing sharpness, "
                    "removing noise and compression artifacts, and rendering crisp high-frequency details."
                )

            upscale_prompt = " ".join(prompt_parts)

            global_client = GenAIModelSetup.get_global_client()
            generated_image_tuple = await asyncio.to_thread(
                gemini_generate_image,
                gcs_service=self.gcs_service,
                vertexai_client=global_client,
                prompt=upscale_prompt,
                model=request_dto.generation_model,
                bucket_name=self.gcs_service.bucket_name,
                reference_images=[image_for_api],
                resolution=resolution,
                preserve_reference_text=False,
            )

            generated_image = (
                generated_image_tuple[0]
                if isinstance(generated_image_tuple, tuple)
                else generated_image_tuple
            )

            if (
                generated_image
                and generated_image.image
                and generated_image.image.gcs_uri
            ):
                final_gcs_uri = generated_image.image.gcs_uri

                # Resize the generated image to target dimensions if needed
                if target_w and target_h:
                    gen_bytes = self.gcs_service.download_bytes_from_gcs(
                        final_gcs_uri,
                    )
                    if gen_bytes:
                        try:
                            with PILImage.open(
                                io.BytesIO(gen_bytes)
                            ) as gen_pil:
                                if gen_pil.size != (target_w, target_h):
                                    if gen_pil.mode not in ("RGB", "RGBA"):
                                        gen_pil = gen_pil.convert("RGB")
                                    resized_pil = gen_pil.resize(
                                        (target_w, target_h),
                                        PILImage.Resampling.LANCZOS,
                                    )
                                    out_io = io.BytesIO()
                                    resized_pil.save(out_io, format="PNG")
                                    stored_uri = self.gcs_service.store_to_gcs(
                                        folder="upscaled_images",
                                        file_name=f"upscaled_{request_dto.upscale_factor}_{uuid.uuid4().hex[:8]}.png",
                                        mime_type=MimeTypeEnum.IMAGE_PNG,
                                        contents=out_io.getvalue(),
                                        bucket_name=self.gcs_service.bucket_name,
                                        decode=False,
                                    )
                                    if stored_uri:
                                        final_gcs_uri = stored_uri
                        except Exception as resize_err:
                            logger.warning(
                                "Failed to resize upscaled image to target dimensions: %s",
                                resize_err,
                            )

                return ImageGenerationResult(
                    enhanced_prompt=upscale_prompt,
                    rai_filtered_reason="",
                    image=CustomImagenResult(
                        gcs_uri=final_gcs_uri,
                        encoded_image="",
                        mime_type=MimeTypeEnum.IMAGE_PNG,
                        presigned_url="",
                    ),
                )
            raise ValueError(
                "Image upscaling generation failed or returned no data."
            )

        except Exception as e:
            logger.error("Image upscaling generation API call failed: %s", e)
            raise

    async def start_clean_upscale_job(
        self,
        request_dto: CleanUpscaleDto,
        user: UserModel,
        executor: ThreadPoolExecutor,
    ) -> CleanUpscaleResponseDto:
        return await nb3_start_clean_upscale_job(
            self, request_dto, user, executor
        )
