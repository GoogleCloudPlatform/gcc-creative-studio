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

import asyncio
import datetime
import io
import logging
import math
import os
import sys
import uuid
from collections.abc import Iterable
from concurrent.futures import (
    ThreadPoolExecutor,
)

from fastapi import Depends, HTTPException, status
from google.cloud.logging import Client as LoggerClient
from google.cloud.logging.handlers import CloudLoggingHandler
from pypdf import PdfReader, PdfWriter

from src.auth.iam_signer_credentials_service import IamSignerCredentials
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
from src.brand_guidelines.dto.brand_guideline_editor_dto import (
    CONTENT_FIELDS,
    CreateManualBrandGuidelineDto,
    UpdateBrandGuidelineDto,
)
from src.brand_guidelines.dto.brand_guideline_response_dto import (
    BrandGuidelineAssetListResponseDto,
    BrandGuidelineAssetResponseDto,
    BrandGuidelineResponseDto,
    EffectiveBrandGuidelineDto,
    ExtractBrandAssetsFromPdfResponseDto,
)
from src.brand_guidelines.dto.brand_guideline_search_dto import (
    BrandGuidelineSearchDto,
)
from src.brand_guidelines.dto.generate_upload_url_dto import (
    GenerateUploadUrlDto,
    GenerateUploadUrlResponseDto,
)
from src.brand_guidelines.inheritance import (
    infer_pdf_sub_guideline_modes,
    normalize_inheritance_modes,
    resolve_effective_brand_guideline,
    resolve_effective_fields,
    resolve_effective_visual_assets,
)
from src.brand_guidelines.pdf_asset_extractor import (
    MAX_BRAND_ASSET_UPLOAD_BYTES,
    PDF_ASSET_ONLY_MAX_CANDIDATES,
    PDF_ASSET_ONLY_VECTOR_MAX_PAGES,
    PDF_ASSET_ONLY_VECTOR_SCAN_MAX_PAGES,
    PDF_MAX_CANDIDATES,
    PDF_MAX_CURATED_ASSETS,
    PDF_VECTOR_MAX_PAGES,
    PDF_VECTOR_SCAN_MAX_PAGES,
    NormalizedImageAsset,
    build_extracted_asset_filename,
    curate_pdf_candidates_with_gemini,
    extract_candidate_images_from_pdf,
    extract_vector_assets_from_pdf_with_gemini,
    normalize_and_thumbnail_image,
)
from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandAssetOriginEnum,
    BrandAssetRoleEnum,
    BrandGuidelineAssetModel,
    BrandGuidelineModel,
)
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.schema.media_item_model import JobStatusEnum
from src.common.storage_service import GcsService
from src.images.repository.media_item_repository import MediaRepository
from src.multimodal.gemini_service import GeminiService
from src.source_assets.repository.source_asset_repository import (
    SourceAssetRepository,
)
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.generation_workspace import ensure_can_reference_inputs
from src.workspaces.repository.workspace_repository import WorkspaceRepository
from src.workspaces.schema.workspace_model import (
    WorkspaceModel,
    WorkspaceScopeEnum,
)
from src.workspaces.workspace_auth_guard import (
    WorkspaceAuth,
    is_workspace_manager,
)

logger = logging.getLogger(__name__)

# Gemini API has a 50 MiB limit for PDF files.
GEMINI_PDF_LIMIT_BYTES = 50 * 1024 * 1024


def _sanitize_pg_value(value):
    """Strips embedded NUL bytes that PostgreSQL UTF-8 text columns reject."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_sanitize_pg_value(item) for item in value]
    return value


def _sanitize_pg_update_data(update_data: dict) -> dict:
    return {k: _sanitize_pg_value(v) for k, v in update_data.items()}


async def _mark_guideline_failed(
    repo: BrandGuidelineRepository,
    db,
    guideline_id: int,
    error: Exception,
    worker_logger: logging.Logger,
) -> None:
    """Rolls back any failed transaction and persists FAILED status safely."""
    rollback_fn = getattr(db, "rollback", None)
    if callable(rollback_fn):
        try:
            await rollback_fn()
        except Exception:  # pylint: disable=broad-exception-caught
            worker_logger.warning(
                "Failed to roll back DB session before marking guideline %s failed.",
                guideline_id,
                exc_info=True,
            )

    error_message = (
        _sanitize_pg_value(str(error)) or "Brand guideline processing failed."
    )
    error_update_data = {
        "status": JobStatusEnum.FAILED,
        "error_message": error_message,
    }
    await repo.update(guideline_id, error_update_data)


async def _cleanup_unreferenced_asset_blobs(
    repo: BrandGuidelineRepository,
    gcs_service: GcsService,
    assets: list[BrandGuidelineAssetModel],
    *,
    exclude_guideline_id: int | None = None,
) -> None:
    """Deletes asset GCS blobs that are no longer referenced by any other row."""
    uris: set[str] = set()
    for asset in assets:
        if asset.gcs_uri:
            uris.add(asset.gcs_uri)
        if asset.thumbnail_gcs_uri:
            uris.add(asset.thumbnail_gcs_uri)
    if not uris:
        return

    deletable: list[str] = []
    for uri in uris:
        ref_count = await repo.count_uri_references(
            uri, exclude_guideline_id=exclude_guideline_id
        )
        if not isinstance(ref_count, int) or ref_count == 0:
            deletable.append(uri)

    if deletable:
        await asyncio.gather(
            *(
                asyncio.to_thread(gcs_service.delete_blob_from_uri, uri)
                for uri in deletable
            ),
            return_exceptions=True,
        )


async def _upload_normalized_brand_asset_to_gcs(
    gcs_service: GcsService,
    normalized: NormalizedImageAsset,
    workspace_id: int | None,
    filename: str,
) -> tuple[str, str | None]:
    """Uploads normalized full-size image and thumbnail into the brand-guidelines prefix."""
    scope_segment = str(workspace_id) if workspace_id is not None else "global"
    timestamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d%H%M%S")
    asset_uuid = uuid.uuid4().hex[:12]
    safe_base = BrandGuidelineService._sanitize_upload_filename(
        filename, fallback=f"brand-asset.{normalized.extension}"
    )
    stem, _ = os.path.splitext(safe_base)
    safe_stem = (stem or "brand-asset")[:80]

    main_blob = (
        f"brand-guidelines/{scope_segment}/assets/"
        f"{timestamp}-{asset_uuid}-{safe_stem}.{normalized.extension}"
    )
    thumb_blob = (
        f"brand-guidelines/{scope_segment}/assets/"
        f"{timestamp}-{asset_uuid}-thumb-{safe_stem}.{normalized.thumbnail_extension}"
    )

    main_uri, thumb_uri = await asyncio.gather(
        asyncio.to_thread(
            gcs_service.upload_bytes_to_gcs,
            normalized.image_bytes,
            destination_blob_name=main_blob,
            mime_type=normalized.mime_type,
        ),
        asyncio.to_thread(
            gcs_service.upload_bytes_to_gcs,
            normalized.thumbnail_bytes,
            destination_blob_name=thumb_blob,
            mime_type=normalized.thumbnail_mime_type,
        ),
    )
    if not main_uri:
        raise RuntimeError("Failed to upload brand visual asset to GCS.")
    return main_uri, thumb_uri


async def _extract_and_upload_pdf_visual_assets_with_stats(
    pdf_bytes: bytes,
    *,
    guideline_id: int,
    brand_name: str,
    visual_style_summary: str | None,
    workspace_id: int | None,
    gcs_service: GcsService,
    gemini_service: GeminiService,
    worker_logger: logging.Logger,
    max_assets: int = PDF_MAX_CURATED_ASSETS,
    allow_primary_logo: bool = True,
    asset_only_mode: bool = False,
    starting_display_order: int = 0,
    created_by: int | None = None,
) -> tuple[list[BrandGuidelineAssetModel], int]:
    """Hybrid extraction (embedded raster + vector page fallback) returning (assets, skipped_due_to_limit)."""
    if not pdf_bytes or max_assets <= 0:
        return [], 0
    try:
        genai_client = getattr(gemini_service, "client", None)
        model_name = getattr(
            getattr(gemini_service, "cfg", None),
            "GEMINI_MODEL_ID",
            "gemini-2.5-flash",
        )

        # Stage 1: Lossless embedded raster image extraction via pypdf
        candidate_cap = (
            PDF_ASSET_ONLY_MAX_CANDIDATES
            if asset_only_mode
            else PDF_MAX_CANDIDATES
        )
        candidates = await asyncio.to_thread(
            extract_candidate_images_from_pdf,
            pdf_bytes,
            max_candidates=candidate_cap,
        )
        curated_raster = []
        if candidates:
            curated_raster = await asyncio.to_thread(
                curate_pdf_candidates_with_gemini,
                candidates,
                brand_name=brand_name,
                visual_style_summary=visual_style_summary,
                genai_client=genai_client,
                model_name=model_name,
                max_selected=max_assets,
                allow_primary_logo=allow_primary_logo,
            )
        worker_logger.info(
            "PDF visual asset extraction (Stage 1 raster, asset_only=%s) for guideline %s: "
            "%d candidate(s) -> %d curated.",
            asset_only_mode,
            guideline_id,
            len(candidates),
            len(curated_raster),
        )

        # Stage 2: Vector PDF extraction
        # - During full brandbook import: runs when no raster logo was found (cap 6 pages / 6 crops).
        # - During explicit asset-only extraction: also runs on mixed/sparse raster PDFs (up to 18 pages)
        #   so vector logo sheets, packaging diagrams, and lookbooks are captured thoroughly.
        has_raster_logo = any(sel.role == "logo" for _, sel in curated_raster)
        has_primary_logo = (not allow_primary_logo) or any(
            sel.is_primary_logo for _, sel in curated_raster
        )
        vector_assets = []
        remaining_slots = max(0, max_assets - len(curated_raster))
        should_run_vector = remaining_slots > 0 and (
            (not has_raster_logo)
            or (asset_only_mode and len(curated_raster) < 4)
        )
        if should_run_vector:
            vector_cap = (
                remaining_slots if asset_only_mode else min(6, remaining_slots)
            )
            vector_assets, rendered_pages = await asyncio.to_thread(
                extract_vector_assets_from_pdf_with_gemini,
                pdf_bytes,
                brand_name=brand_name,
                visual_style_summary=visual_style_summary,
                genai_client=genai_client,
                model_name=model_name,
                max_selected=vector_cap,
                allow_primary_logo=not has_primary_logo,
                max_pages=(
                    PDF_ASSET_ONLY_VECTOR_MAX_PAGES
                    if asset_only_mode
                    else PDF_VECTOR_MAX_PAGES
                ),
                max_scan_pages=(
                    PDF_ASSET_ONLY_VECTOR_SCAN_MAX_PAGES
                    if asset_only_mode
                    else PDF_VECTOR_SCAN_MAX_PAGES
                ),
                include_all_non_misuse=asset_only_mode,
            )
            worker_logger.info(
                "PDF visual asset extraction (Stage 2 vector, asset_only=%s) for guideline %s: "
                "rendered %d page(s) -> %d cropped asset(s).",
                asset_only_mode,
                guideline_id,
                rendered_pages,
                len(vector_assets),
            )

        # Combine Stage 1 + Stage 2 with primary logo prioritized first
        combined_specs: list[tuple[bytes, str, bool, str, str | None, bool]] = (
            []
        )
        for candidate, selection in curated_raster:
            combined_specs.append(
                (
                    candidate.raw_bytes,
                    selection.role,
                    selection.is_primary_logo,
                    selection.label,
                    selection.notes,
                    selection.role == "logo" or candidate.has_alpha,
                )
            )
        for v_asset in vector_assets:
            combined_specs.append(
                (
                    v_asset.raw_bytes,
                    v_asset.role,
                    v_asset.is_primary_logo,
                    v_asset.label,
                    v_asset.notes,
                    True,
                )
            )
        if not combined_specs:
            return [], 0

        combined_specs.sort(key=lambda item: (0 if item[2] else 1))
        skipped_due_to_limit = max(0, len(combined_specs) - max_assets)
        combined_specs = combined_specs[:max_assets]

        # Pre-resolve primary flag deterministically before concurrent GCS uploads
        prepared_specs: list[
            tuple[int, bytes, BrandAssetRoleEnum, bool, str, str | None, bool]
        ] = []
        primary_saved = not allow_primary_logo
        for idx, (
            raw_bytes,
            role_str,
            is_primary,
            label,
            notes,
            prefer_png,
        ) in enumerate(combined_specs):
            effective_primary = bool(is_primary) and not primary_saved
            if effective_primary:
                primary_saved = True
            effective_role = (
                BrandAssetRoleEnum.LOGO
                if effective_primary
                else BrandAssetRoleEnum(role_str)
            )
            prepared_specs.append(
                (
                    idx,
                    raw_bytes,
                    effective_role,
                    effective_primary,
                    label,
                    notes,
                    prefer_png,
                )
            )

        sem = asyncio.Semaphore(4)

        async def _process_one(
            spec: tuple[
                int, bytes, BrandAssetRoleEnum, bool, str, str | None, bool
            ],
        ) -> tuple[int, BrandGuidelineAssetModel] | None:
            (
                idx,
                raw_bytes,
                effective_role,
                effective_primary,
                label,
                notes,
                prefer_png,
            ) = spec
            async with sem:
                try:
                    normalized = await asyncio.to_thread(
                        normalize_and_thumbnail_image,
                        raw_bytes,
                        prefer_png=prefer_png,
                    )
                    asset_filename = build_extracted_asset_filename(
                        label, normalized.extension
                    )
                    main_uri, thumb_uri = (
                        await _upload_normalized_brand_asset_to_gcs(
                            gcs_service,
                            normalized,
                            workspace_id,
                            asset_filename,
                        )
                    )
                    return idx, BrandGuidelineAssetModel(
                        guideline_id=guideline_id,
                        gcs_uri=main_uri,
                        thumbnail_gcs_uri=thumb_uri,
                        original_filename=asset_filename,
                        mime_type=normalized.mime_type,
                        role=effective_role,
                        is_primary_logo=effective_primary,
                        display_order=starting_display_order + idx,
                        notes=notes,
                        origin=BrandAssetOriginEnum.PDF_EXTRACTED,
                        created_by=created_by,
                    )
                except Exception:  # pylint: disable=broad-exception-caught
                    worker_logger.warning(
                        "Skipping extracted PDF asset '%s' for guideline %s.",
                        label,
                        guideline_id,
                        exc_info=True,
                    )
                    return None

        processed = await asyncio.gather(
            *(_process_one(spec) for spec in prepared_specs)
        )
        extracted_models = [
            item[1]
            for item in sorted(
                (p for p in processed if p is not None),
                key=lambda pair: pair[0],
            )
        ]
        worker_logger.info(
            "PDF visual asset extraction completed for guideline %s: saved %d asset(s).",
            guideline_id,
            len(extracted_models),
        )
        return extracted_models, skipped_due_to_limit
    except Exception:  # pylint: disable=broad-exception-caught
        worker_logger.warning(
            "Best-effort PDF visual asset extraction failed for guideline %s.",
            guideline_id,
            exc_info=True,
        )
        return [], 0


async def _extract_and_upload_pdf_visual_assets(
    pdf_bytes: bytes,
    *,
    guideline_id: int,
    brand_name: str,
    visual_style_summary: str | None,
    workspace_id: int | None,
    gcs_service: GcsService,
    gemini_service: GeminiService,
    worker_logger: logging.Logger,
) -> list[BrandGuidelineAssetModel]:
    """Best-effort hybrid extraction (embedded raster + vector page fallback) from a brand PDF."""
    assets, _ = await _extract_and_upload_pdf_visual_assets_with_stats(
        pdf_bytes,
        guideline_id=guideline_id,
        brand_name=brand_name,
        visual_style_summary=visual_style_summary,
        workspace_id=workspace_id,
        gcs_service=gcs_service,
        gemini_service=gemini_service,
        worker_logger=worker_logger,
    )
    return assets


async def _finalize_processed_guideline(
    repo: BrandGuidelineRepository,
    gcs_service: GcsService,
    guideline_id: int,
    workspace_id: int | None,
    update_data: dict,
    *,
    is_default_preference: bool | None = None,
    replace_guideline_id: int | None = None,
    parent_guideline_id: int | None = None,
    initial_inheritance_modes: dict[str, str] | None = None,
    extracted_assets: list[BrandGuidelineAssetModel] | None = None,
) -> None:
    """Persists completed extraction results, then applies default/replace transitions.

    Deferring both default switching and old-kit deletion until COMPLETED guarantees
    that an extraction failure never leaves the workspace without its previous kit
    or disrupts default-based generations while processing.
    """
    final_update = dict(update_data)
    if parent_guideline_id is not None:
        mode_probe = dict(final_update)
        if extracted_assets:
            mode_probe["visual_assets"] = extracted_assets
        final_update["inheritance_modes"] = infer_pdf_sub_guideline_modes(
            mode_probe, initial_inheritance_modes
        )
    await repo.update(guideline_id, _sanitize_pg_update_data(final_update))

    if extracted_assets:
        await repo.replace_assets_for_guideline(guideline_id, extracted_assets)

    if workspace_id is None:
        return

    replaced_kit: BrandGuidelineModel | None = None
    if replace_guideline_id is not None:
        candidate = await repo.get_by_id(replace_guideline_id)
        if candidate is not None and candidate.workspace_id == workspace_id:
            replaced_kit = candidate

    replaced_was_default = bool(replaced_kit and replaced_kit.is_default)

    if is_default_preference is True or (
        is_default_preference is None and replaced_was_default
    ):
        await repo.set_default(workspace_id, guideline_id)
    elif is_default_preference is None:
        await repo.set_default_if_none(workspace_id, guideline_id)

    if replaced_kit is not None and replaced_kit.id is not None:
        replaced_assets_raw = await repo.list_assets_for_guideline(
            replaced_kit.id
        )
        replaced_assets = (
            replaced_assets_raw if isinstance(replaced_assets_raw, list) else []
        )
        await repo.repoint_children(replaced_kit.id, guideline_id, workspace_id)
        await repo.delete(replaced_kit.id)
        if replaced_kit.source_pdf_gcs_uris:
            delete_tasks = [
                asyncio.to_thread(gcs_service.delete_blob_from_uri, uri)
                for uri in replaced_kit.source_pdf_gcs_uris
            ]
            await asyncio.gather(*delete_tasks, return_exceptions=True)
        if replaced_assets:
            await _cleanup_unreferenced_asset_blobs(
                repo, gcs_service, replaced_assets
            )


def _process_brand_guideline_in_background(
    guideline_id: int,
    name: str,
    original_filename: str,
    source_gcs_uri: str,
    workspace_id: int | None,
    is_default_preference: bool | None = None,
    replace_guideline_id: int | None = None,
    parent_guideline_id: int | None = None,
    initial_inheritance_modes: dict[str, str] | None = None,
):
    """This is the long-running worker task that runs in a separate thread.
    It handles PDF splitting, uploading, AI extraction, and database updates.
    """
    import asyncio

    from src.database import WorkerDatabase

    worker_logger = logging.getLogger(f"brand_guideline_worker.{guideline_id}")
    worker_logger.setLevel(logging.INFO)

    try:
        # --- HYBRID LOGGING SETUP FOR THE WORKER PROCESS ---
        if worker_logger.hasHandlers():
            worker_logger.handlers.clear()

        if os.getenv("ENVIRONMENT") == "production":
            log_client = LoggerClient()
            handler = CloudLoggingHandler(
                log_client,
                name=f"brand_guideline_worker.{guideline_id}",
            )
            worker_logger.addHandler(handler)
        else:
            handler = logging.StreamHandler(sys.stdout)
            formatter = logging.Formatter(
                "%(asctime)s - [BRAND_GUIDELINE_WORKER] - %(levelname)s - %(message)s",
            )
            handler.setFormatter(formatter)
            worker_logger.addHandler(handler)

        # Create a new event loop for this process
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def _async_worker():
            async with WorkerDatabase() as db_factory:
                async with db_factory() as db:
                    # Create new instances of dependencies within this process
                    repo = BrandGuidelineRepository(db)
                    gcs_service = GcsService()
                    # GeminiService needs brand_guideline_repo
                    gemini_service = GeminiService(brand_guideline_repo=repo)

                    try:
                        # 0. Download the source PDF from GCS
                        worker_logger.info(
                            f"Downloading source PDF from {source_gcs_uri}",
                        )
                        file_contents = gcs_service.download_bytes_from_gcs(
                            source_gcs_uri,
                        )

                        # 1. Split if necessary and upload file(s) to GCS
                        gcs_uris = (
                            await BrandGuidelineService._split_and_upload_pdf(
                                gcs_service,
                                file_contents or b"",
                                workspace_id,
                                original_filename,
                            )
                        )

                        if not gcs_uris:
                            raise Exception(
                                "Failed to upload PDF chunk(s) to Google Cloud Storage.",
                            )

                        worker_logger.info(
                            f"PDF(s) uploaded to {gcs_uris}. Starting AI extraction.",
                        )

                        # 2. Call Gemini for each chunk to extract structured data
                        # Use a ThreadPoolExecutor to run extractions in parallel if needed,
                        # but here we use asyncio.gather with run_in_executor for potentially sync parts
                        # or just await if they are async.
                        # Assuming extract_brand_info_from_pdf is synchronous (based on previous usage),
                        # we run it in an executor.

                        loop = asyncio.get_running_loop()
                        tasks = [
                            loop.run_in_executor(
                                None,
                                gemini_service.extract_brand_info_from_pdf,
                                uri,
                            )
                            for uri in gcs_uris
                        ]
                        results = await asyncio.gather(
                            *tasks, return_exceptions=True
                        )

                        successful_partial_results = []
                        for i, result in enumerate(results):
                            if isinstance(result, Exception):
                                worker_logger.error(
                                    f"Extraction for PDF chunk {gcs_uris[i]} failed: {result}",
                                )
                            elif result:
                                successful_partial_results.append(result)

                        # 3. Aggregate the results
                        extracted_data: BrandGuidelineModel | None = (
                            gemini_service.aggregate_brand_info(
                                successful_partial_results,
                            )
                        )

                        if not extracted_data:
                            worker_logger.error(
                                f"Failed to extract data from PDF at {gcs_uris}.",
                            )
                            raise Exception(
                                "AI processing failed to extract data from the PDF.",
                            )

                        # 3.5. Best-effort extraction & Gemini curation of embedded PDF visual assets
                        extracted_assets = await _extract_and_upload_pdf_visual_assets(
                            file_contents or b"",
                            guideline_id=guideline_id,
                            brand_name=name,
                            visual_style_summary=extracted_data.visual_style_summary,
                            workspace_id=workspace_id,
                            gcs_service=gcs_service,
                            gemini_service=gemini_service,
                            worker_logger=worker_logger,
                        )

                        # 4. Update the final record, then promote default / remove replaced kit
                        update_data = {
                            "status": JobStatusEnum.COMPLETED,
                            "source_pdf_gcs_uris": gcs_uris,
                            "color_palette": extracted_data.color_palette,
                            "tone_of_voice_summary": extracted_data.tone_of_voice_summary,
                            "visual_style_summary": extracted_data.visual_style_summary,
                            "guideline_text": extracted_data.guideline_text,
                            "brand_donts": extracted_data.brand_donts,
                            "image_guidance": extracted_data.image_guidance,
                            "video_guidance": extracted_data.video_guidance,
                            "audio_guidance": extracted_data.audio_guidance,
                            "copy_guidance": extracted_data.copy_guidance,
                        }
                        await _finalize_processed_guideline(
                            repo=repo,
                            gcs_service=gcs_service,
                            guideline_id=guideline_id,
                            workspace_id=workspace_id,
                            update_data=update_data,
                            is_default_preference=is_default_preference,
                            replace_guideline_id=replace_guideline_id,
                            parent_guideline_id=parent_guideline_id,
                            initial_inheritance_modes=initial_inheritance_modes,
                            extracted_assets=extracted_assets,
                        )
                        worker_logger.info(
                            f"Successfully processed brand guideline: {guideline_id}",
                        )

                    except Exception as e:
                        worker_logger.error(
                            "Brand guideline processing task failed.",
                            extra={
                                "json_fields": {
                                    "guideline_id": guideline_id,
                                    "error": str(e),
                                },
                            },
                            exc_info=True,
                        )
                        # --- ON FAILURE, ROLL BACK AND MARK THE DOCUMENT FAILED ---
                        await _mark_guideline_failed(
                            repo=repo,
                            db=db,
                            guideline_id=guideline_id,
                            error=e,
                            worker_logger=worker_logger,
                        )

        loop.run_until_complete(_async_worker())
        loop.close()

    except Exception as e:
        worker_logger.error(
            "Brand guideline worker failed to initialize.",
            extra={
                "json_fields": {"guideline_id": guideline_id, "error": str(e)}
            },
            exc_info=True,
        )


class BrandGuidelineService:
    """Handles the business logic for creating and managing brand guidelines,
    including PDF processing via background tasks.
    """

    def __init__(
        self,
        repo: BrandGuidelineRepository = Depends(),
        gcs_service: GcsService = Depends(),
        gemini_service: GeminiService = Depends(),
        workspace_repo: WorkspaceRepository = Depends(),
        iam_signer_credentials: IamSignerCredentials = Depends(),
    ):
        self.repo = repo
        self.gcs_service = gcs_service
        self.gemini_service = gemini_service
        self.workspace_repo = workspace_repo
        self.iam_signer_credentials = iam_signer_credentials

    @staticmethod
    async def _split_and_upload_pdf(
        gcs_service: GcsService,
        file_contents: bytes,
        workspace_id: int | None,
        original_filename: str,
    ) -> list[str]:
        """Splits a large PDF into chunks that are under the size limit,
        uploads them to GCS, and returns their GCS URIs.
        """
        file_size = len(file_contents)
        timestamp = datetime.datetime.now(datetime.UTC).strftime(
            "%Y%m%d%H%M%S",
        )
        file_uuid = uuid.uuid4()
        safe_filename = BrandGuidelineService._sanitize_upload_filename(
            original_filename, fallback="guideline.pdf"
        )
        scope_segment = (
            str(workspace_id) if workspace_id is not None else "global"
        )

        if file_size <= GEMINI_PDF_LIMIT_BYTES:
            # No splitting needed, upload the single file
            destination_blob_name = f"brand-guidelines/{scope_segment}/{timestamp}-{file_uuid}-{safe_filename}"
            # Run the single upload in a thread to keep the function async
            gcs_uri = await asyncio.to_thread(
                gcs_service.upload_bytes_to_gcs,
                file_contents,
                destination_blob_name=destination_blob_name,
                mime_type="application/pdf",
            )
            return [gcs_uri] if gcs_uri else []

        # Splitting is required
        logger.info(
            "PDF size (%s bytes) exceeds limit. Splitting file.", file_size
        )
        reader = PdfReader(io.BytesIO(file_contents))
        num_pages = len(reader.pages)
        num_chunks = math.ceil(file_size / GEMINI_PDF_LIMIT_BYTES)
        pages_per_chunk = math.ceil(num_pages / num_chunks)

        upload_tasks = []
        for i in range(num_chunks):
            writer = PdfWriter()
            start_page = i * pages_per_chunk
            end_page = min(start_page + pages_per_chunk, num_pages)
            for page_num in range(start_page, end_page):
                writer.add_page(reader.pages[page_num])

            with io.BytesIO() as chunk_bytes_io:
                writer.write(chunk_bytes_io)
                chunk_bytes = chunk_bytes_io.getvalue()

            chunk_filename = (
                f"{timestamp}-{file_uuid}-part-{i + 1}-{safe_filename}"
            )
            dest_blob_name = (
                f"brand-guidelines/{scope_segment}/{chunk_filename}"
            )
            upload_tasks.append(
                asyncio.to_thread(
                    gcs_service.upload_bytes_to_gcs,
                    chunk_bytes,
                    destination_blob_name=dest_blob_name,
                    mime_type="application/pdf",
                ),
            )

        return await asyncio.gather(*upload_tasks)

    async def _delete_guideline_and_assets(
        self, guideline: BrandGuidelineModel
    ):
        """Deletes a guideline document and all its associated GCS assets."""
        logger.info("Deleting old guideline '%s' and its assets.", guideline.id)

        attached_assets: list[BrandGuidelineAssetModel] = []
        if guideline.id is not None:
            raw_assets = await self.repo.list_assets_for_guideline(guideline.id)
            if isinstance(raw_assets, list):
                attached_assets = raw_assets

        # Delete all associated PDF chunks from GCS concurrently
        delete_tasks = [
            asyncio.to_thread(self.gcs_service.delete_blob_from_uri, uri)
            for uri in guideline.source_pdf_gcs_uris
        ]
        if delete_tasks:
            await asyncio.gather(*delete_tasks, return_exceptions=True)

        # Delete the DB record (cascades brand_guideline_assets rows)
        if guideline.id:
            await self.repo.delete(guideline.id)

        if attached_assets:
            await _cleanup_unreferenced_asset_blobs(
                self.repo, self.gcs_service, attached_assets
            )

    async def _validate_parent_guideline(
        self,
        parent_guideline_id: int,
        workspace_id: int | None,
        *,
        self_id: int | None = None,
    ) -> BrandGuidelineModel:
        """Validates V1 depth-1 same-workspace parent eligibility for a sub-guideline."""
        if workspace_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Sub-guidelines must belong to a shared workspace.",
            )
        if self_id is not None and parent_guideline_id == self_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A brand guideline cannot inherit from itself.",
            )
        parent = await self.repo.get_by_id(parent_guideline_id)
        if not parent:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Parent brand guideline not found.",
            )
        if parent.workspace_id != workspace_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Parent brand guideline must belong to the same shared workspace.",
            )
        parent_status = (
            parent.status.value
            if isinstance(parent.status, JobStatusEnum)
            else str(parent.status)
        )
        if parent_status != JobStatusEnum.COMPLETED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Parent brand guideline must be completed before creating a sub-guideline.",
            )
        if parent.parent_guideline_id is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Sub-guidelines cannot inherit from another sub-guideline. "
                    "Select a top-level brand kit as the parent."
                ),
            )
        return parent

    async def _presign_uris(
        self,
        uris: set[str],
        uri_cache: dict[str, str] | None = None,
    ) -> dict[str, str]:
        """Batch-signs unique GCS URIs, reusing any cached entries."""
        cache = uri_cache if uri_cache is not None else {}
        missing = [uri for uri in uris if uri and uri not in cache]
        if missing:
            signed_list = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        self.iam_signer_credentials.generate_presigned_url, uri
                    )
                    for uri in missing
                ),
                return_exceptions=True,
            )
            for uri, signed in zip(missing, signed_list):
                if isinstance(signed, str):
                    cache[uri] = signed
                else:
                    cache[uri] = ""
        return cache

    @staticmethod
    def _collect_asset_uris(
        assets: Iterable[BrandGuidelineAssetModel],
    ) -> set[str]:
        """Collects non-empty GCS and thumbnail URIs for batch presigning."""
        return {
            uri
            for asset in assets
            for uri in (asset.gcs_uri, asset.thumbnail_gcs_uri)
            if uri
        }

    @staticmethod
    def _to_asset_response_dto(
        asset: BrandGuidelineAssetModel,
        signed_urls: dict[str, str],
        *,
        inherited_from_parent: bool = False,
    ) -> BrandGuidelineAssetResponseDto:
        presigned_url = signed_urls.get(asset.gcs_uri, "")
        thumb_uri = asset.thumbnail_gcs_uri or asset.gcs_uri
        presigned_thumb = signed_urls.get(thumb_uri, "") or presigned_url
        return BrandGuidelineAssetResponseDto(
            id=int(asset.id or 0),
            guideline_id=asset.guideline_id,
            original_filename=asset.original_filename,
            mime_type=asset.mime_type,
            role=asset.role,
            is_primary_logo=bool(asset.is_primary_logo),
            is_pinned=bool(asset.is_pinned),
            display_order=asset.display_order,
            notes=asset.notes,
            origin=asset.origin,
            presigned_url=presigned_url,
            presigned_thumbnail_url=presigned_thumb or None,
            inherited_from_parent=inherited_from_parent,
        )

    async def _create_brand_guideline_response(
        self,
        guideline: BrandGuidelineModel,
        *,
        include_presigned_urls: bool = True,
        parent: BrandGuidelineModel | None = None,
        parent_resolved: bool = False,
        child_count: int | None = None,
        assets_by_guideline: (
            dict[int, list[BrandGuidelineAssetModel]] | None
        ) = None,
        signed_url_cache: dict[str, str] | None = None,
        visual_assets_preview_limit: int | None = None,
    ) -> BrandGuidelineResponseDto:
        """Enriches a BrandGuidelineModel with presigned URLs, visual assets, and inheritance preview."""
        presigned_urls: list[str] = []
        if include_presigned_urls and guideline.source_pdf_gcs_uris:
            presigned_url_tasks = [
                asyncio.to_thread(
                    self.iam_signer_credentials.generate_presigned_url, uri
                )
                for uri in guideline.source_pdf_gcs_uris
            ]
            presigned_urls = await asyncio.gather(*presigned_url_tasks)

        resolved_parent = parent
        if (
            not parent_resolved
            and resolved_parent is None
            and guideline.parent_guideline_id is not None
        ):
            fetched = await self.repo.get_by_id(guideline.parent_guideline_id)
            if isinstance(fetched, BrandGuidelineModel):
                resolved_parent = fetched

        # Load visual assets (batch map when provided, single query otherwise)
        own_assets: list[BrandGuidelineAssetModel] = []
        parent_assets: list[BrandGuidelineAssetModel] = []
        if assets_by_guideline is not None:
            if guideline.id is not None:
                own_assets = list(assets_by_guideline.get(guideline.id, []))
            if resolved_parent is not None and resolved_parent.id is not None:
                parent_assets = list(
                    assets_by_guideline.get(resolved_parent.id, [])
                )
        else:
            ids_to_load: list[int] = []
            if guideline.id is not None:
                ids_to_load.append(guideline.id)
            if resolved_parent is not None and resolved_parent.id is not None:
                ids_to_load.append(resolved_parent.id)
            if ids_to_load:
                raw_map = await self.repo.list_assets_for_guidelines(
                    ids_to_load
                )
                if isinstance(raw_map, dict):
                    if guideline.id is not None:
                        own_assets = list(raw_map.get(guideline.id, []))
                    if (
                        resolved_parent is not None
                        and resolved_parent.id is not None
                    ):
                        parent_assets = list(
                            raw_map.get(resolved_parent.id, [])
                        )

        own_total_count = len(own_assets)
        own_assets_slice = (
            own_assets[:visual_assets_preview_limit]
            if visual_assets_preview_limit is not None
            else own_assets
        )

        effective_asset_pairs: list[tuple[BrandGuidelineAssetModel, bool]] = []
        effective_total_count = 0
        assets_source = None
        if resolved_parent is not None:
            effective_asset_pairs, assets_source = (
                resolve_effective_visual_assets(
                    own_assets,
                    parent_assets,
                    (guideline.inheritance_modes or {}).get("visual_assets"),
                )
            )
            effective_total_count = len(effective_asset_pairs)

        effective_pairs_slice = (
            effective_asset_pairs[:visual_assets_preview_limit]
            if visual_assets_preview_limit is not None
            else effective_asset_pairs
        )

        own_primary_model = next(
            (a for a in own_assets if a.is_primary_logo), None
        )
        effective_primary_model = next(
            (a for a, _ in effective_asset_pairs if a.is_primary_logo), None
        )
        assets_to_sign: list[BrandGuidelineAssetModel] = [
            *own_assets_slice,
            *(a for a, _ in effective_pairs_slice),
        ]
        # Always include primary logos even if preview_limit == 0
        if own_primary_model is not None:
            assets_to_sign.append(own_primary_model)
        if effective_primary_model is not None:
            assets_to_sign.append(effective_primary_model)

        signed_urls = await self._presign_uris(
            self._collect_asset_uris(assets_to_sign), signed_url_cache
        )

        own_asset_dtos = [
            self._to_asset_response_dto(a, signed_urls)
            for a in own_assets_slice
        ]
        own_primary_logo = (
            self._to_asset_response_dto(own_primary_model, signed_urls)
            if own_primary_model is not None
            else None
        )

        effective_dto: EffectiveBrandGuidelineDto | None = None
        parent_name: str | None = None
        if resolved_parent is not None:
            parent_name = resolved_parent.name
            resolved_fields, field_sources = resolve_effective_fields(
                guideline, resolved_parent
            )
            effective_asset_dtos = [
                self._to_asset_response_dto(
                    asset,
                    signed_urls,
                    inherited_from_parent=from_parent,
                )
                for asset, from_parent in effective_pairs_slice
            ]
            eff_primary_pair = next(
                (
                    pair
                    for pair in effective_asset_pairs
                    if pair[0].is_primary_logo
                ),
                None,
            )
            effective_primary_logo = (
                self._to_asset_response_dto(
                    eff_primary_pair[0],
                    signed_urls,
                    inherited_from_parent=eff_primary_pair[1],
                )
                if eff_primary_pair is not None
                else None
            )
            if assets_source is not None:
                field_sources = {
                    **field_sources,
                    "visual_assets": assets_source,
                }
            if resolved_fields:
                effective_dto = EffectiveBrandGuidelineDto(
                    **resolved_fields,
                    visual_assets=effective_asset_dtos,
                    visual_asset_count=effective_total_count,
                    primary_logo=effective_primary_logo,
                    field_sources=field_sources,
                )

        resolved_child_count = child_count
        if resolved_child_count is None:
            if (
                guideline.parent_guideline_id is None
                and guideline.id is not None
            ):
                raw_count = await self.repo.count_children(guideline.id)
                resolved_child_count = (
                    raw_count if isinstance(raw_count, int) else 0
                )
            else:
                resolved_child_count = 0

        return BrandGuidelineResponseDto(
            **guideline.model_dump(),
            presigned_source_pdf_urls=presigned_urls,
            visual_assets=own_asset_dtos,
            visual_asset_count=own_total_count,
            primary_logo=own_primary_logo,
            parent_guideline_name=parent_name,
            child_count=resolved_child_count,
            effective=effective_dto,
        )

    async def _authorize_workspace_read(
        self,
        workspace_id: int,
        current_user: UserModel,
    ) -> WorkspaceModel:
        workspace = await WorkspaceAuth(
            workspace_repo=self.workspace_repo
        ).authorize(workspace_id, current_user)
        if workspace.scope == WorkspaceScopeEnum.PERSONAL:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Brand guidelines are only available in shared workspaces.",
            )
        return workspace

    async def _authorize_workspace_manage(
        self,
        workspace_id: int,
        current_user: UserModel,
    ) -> WorkspaceModel:
        workspace = await self._authorize_workspace_read(
            workspace_id, current_user
        )
        if not is_workspace_manager(current_user, workspace):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Only the workspace owner, a workspace admin, or a "
                    "system admin can manage brand guidelines."
                ),
            )
        return workspace

    @staticmethod
    def _sanitize_upload_filename(
        filename: str,
        *,
        fallback: str | None = None,
    ) -> str:
        """Extracts a safe single-segment filename for upload object paths."""
        safe_name = os.path.basename(
            (filename or "").strip().replace("\\", "/")
        )
        if safe_name in ("", ".", "..") or any(
            ord(ch) < 32 for ch in safe_name
        ):
            if fallback is not None:
                return fallback
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid filename.",
            )
        return safe_name

    def _configured_bucket_name(self) -> str:
        """Returns the configured GCS bucket name or fails closed with 500."""
        bucket_name = (self.gcs_service.bucket_name or "").strip()
        if not bucket_name:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Storage bucket is not configured.",
            )
        return bucket_name

    def _validate_upload_gcs_uri(
        self,
        gcs_uri: str,
        workspace_id: int | None,
        *,
        subprefix: str = "uploads",
    ) -> None:
        """Validates that gcs_uri belongs to the configured bucket and upload prefix."""
        bucket_name = self._configured_bucket_name()
        scope_segment = (
            str(workspace_id) if workspace_id is not None else "global"
        )
        expected_prefix = (
            f"gs://{bucket_name}/brand-guidelines/{scope_segment}/{subprefix}/"
        )
        if not gcs_uri.startswith(expected_prefix):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid GCS URI path.",
            )

        relative_path = gcs_uri[len(expected_prefix) :]
        if (
            not relative_path
            or "\\" in relative_path
            or any(ord(ch) < 32 for ch in relative_path)
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid GCS URI path.",
            )

        segments = relative_path.split("/")
        if len(segments) != 2 or any(
            seg in ("", ".", "..") for seg in segments
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid GCS URI path.",
            )

    async def generate_signed_upload_url(
        self,
        request_dto: GenerateUploadUrlDto,
        current_user: UserModel,
    ) -> GenerateUploadUrlResponseDto:
        """Generates a GCS v4 signed URL for a client-side upload."""
        if request_dto.workspace_id is not None:
            await self._authorize_workspace_manage(
                request_dto.workspace_id, current_user
            )
        elif UserRoleEnum.ADMIN not in (current_user.roles or []):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only a system admin can upload global brand guidelines.",
            )

        bucket_name = self._configured_bucket_name()
        safe_filename = self._sanitize_upload_filename(request_dto.filename)
        scope_segment = (
            str(request_dto.workspace_id)
            if request_dto.workspace_id is not None
            else "global"
        )
        file_uuid = uuid.uuid4()
        destination_blob_name = (
            f"brand-guidelines/{scope_segment}/uploads/"
            f"{file_uuid}/{safe_filename}"
        )

        signed_url, gcs_uri = await asyncio.to_thread(
            self.iam_signer_credentials.generate_v4_upload_signed_url,
            destination_blob_name,
            request_dto.content_type,
            bucket_name,
        )

        if not signed_url or not gcs_uri:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "Could not generate upload URL.",
            )

        return GenerateUploadUrlResponseDto(
            upload_url=signed_url, gcs_uri=gcs_uri
        )

    async def start_brand_guideline_processing_job(
        self,
        name: str,
        workspace_id: int | None,
        gcs_uri: str,
        original_filename: str,
        current_user: UserModel,
        executor: ThreadPoolExecutor,
        *,
        description: str | None = None,
        category: str | None = None,
        tags: list[str] | None = None,
        is_default: bool | None = None,
        replace_guideline_id: int | None = None,
        parent_guideline_id: int | None = None,
        inheritance_modes: dict[str, str] | None = None,
    ) -> BrandGuidelineResponseDto:
        """Creates a placeholder for a brand guideline and starts the processing
        in a background job.
        """
        # 1. Authorization Check
        is_system_admin = UserRoleEnum.ADMIN in (current_user.roles or [])

        if workspace_id is not None:
            await self._authorize_workspace_manage(workspace_id, current_user)
        elif not is_system_admin:
            # If no workspace is specified, it's a global guideline, which only admins can create.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only a system admin can create global brand guidelines.",
            )

        # 2. Validate that gcs_uri stays within the authorized upload prefix
        self._validate_upload_gcs_uri(gcs_uri, workspace_id)

        # 3. Validate replacement target without deleting it yet (worker deletes on COMPLETED)
        resolved_parent_id = parent_guideline_id
        resolved_modes = normalize_inheritance_modes(inheritance_modes)
        if replace_guideline_id is not None:
            if resolved_parent_id == replace_guideline_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A brand guideline cannot be both replaced and used as the parent.",
                )
            existing = await self.repo.get_by_id(replace_guideline_id)
            if not existing or existing.workspace_id != workspace_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Brand guideline to replace was not found in this workspace.",
                )
            if resolved_parent_id is not None:
                raw_children = await self.repo.count_children(
                    replace_guideline_id
                )
                if isinstance(raw_children, int) and raw_children > 0:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            "Cannot replace a parent brand kit that has active "
                            "sub-guidelines with a sub-guideline."
                        ),
                    )
            elif existing.parent_guideline_id is not None:
                resolved_parent_id = existing.parent_guideline_id
                if not resolved_modes:
                    resolved_modes = dict(existing.inheritance_modes or {})

        parent_model: BrandGuidelineModel | None = None
        if resolved_parent_id is not None:
            parent_model = await self._validate_parent_guideline(
                resolved_parent_id, workspace_id
            )

        cleaned_description = (description or "").strip() or None
        cleaned_category = (category or "").strip() or None
        cleaned_tags = list(
            dict.fromkeys(t.strip() for t in (tags or []) if t and t.strip())
        )

        # 4. Create placeholder with is_default=False (default promotion happens on COMPLETED)
        placeholder_guideline = BrandGuidelineModel(
            name=name.strip(),
            description=cleaned_description,
            category=cleaned_category,
            tags=cleaned_tags,
            is_default=False,
            created_by=current_user.id,
            workspace_id=workspace_id,
            parent_guideline_id=resolved_parent_id,
            inheritance_modes=resolved_modes,
            status=JobStatusEnum.PROCESSING,
            source_pdf_gcs_uris=[gcs_uri],  # Store the initial upload URI
        )
        placeholder_guideline = await self.repo.create(placeholder_guideline)

        # 5. Submit the job to the background process pool
        executor.submit(
            _process_brand_guideline_in_background,
            guideline_id=placeholder_guideline.id,
            name=name,
            original_filename=original_filename,
            workspace_id=workspace_id,
            source_gcs_uri=gcs_uri,
            is_default_preference=is_default,
            replace_guideline_id=replace_guideline_id,
            parent_guideline_id=resolved_parent_id,
            initial_inheritance_modes=resolved_modes,
        )

        logger.info(
            f"Brand guideline processing job queued: {placeholder_guideline.id}",
        )

        # 6. Return the placeholder DTO to the client
        return await self._create_brand_guideline_response(
            placeholder_guideline,
            parent=parent_model,
            parent_resolved=True,
            child_count=0,
        )

    async def create_manual_guideline(
        self,
        dto: CreateManualBrandGuidelineDto,
        current_user: UserModel,
    ) -> BrandGuidelineResponseDto:
        """Creates a COMPLETED brand guideline directly from manual inputs without a PDF."""
        is_system_admin = UserRoleEnum.ADMIN in (current_user.roles or [])
        if dto.workspace_id is not None:
            await self._authorize_workspace_manage(
                dto.workspace_id, current_user
            )
        elif not is_system_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only a system admin can create global brand guidelines.",
            )

        parent_model: BrandGuidelineModel | None = None
        if dto.parent_guideline_id is not None:
            parent_model = await self._validate_parent_guideline(
                dto.parent_guideline_id, dto.workspace_id
            )

        guideline = BrandGuidelineModel(
            name=dto.name,
            description=dto.description,
            category=dto.category,
            tags=dto.tags,
            is_default=False,
            created_by=current_user.id,
            workspace_id=dto.workspace_id,
            parent_guideline_id=dto.parent_guideline_id,
            inheritance_modes=dto.inheritance_modes,
            status=JobStatusEnum.COMPLETED,
            source_pdf_gcs_uris=[],
            color_palette=dto.color_palette,
            tone_of_voice_summary=dto.tone_of_voice_summary,
            visual_style_summary=dto.visual_style_summary,
            brand_donts=dto.brand_donts,
            image_guidance=dto.image_guidance,
            video_guidance=dto.video_guidance,
            audio_guidance=dto.audio_guidance,
            copy_guidance=dto.copy_guidance,
        )

        if parent_model is not None:
            effective_model = resolve_effective_brand_guideline(
                guideline, parent_model
            )
            if not any(
                (getattr(effective_model, field, None) or "").strip()
                for field in CONTENT_FIELDS
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Provide or inherit at least one style, voice, or per-medium guidance summary.",
                )

        created = await self.repo.create(guideline)

        if dto.workspace_id is not None and created.id is not None:
            if dto.is_default is True:
                promoted = await self.repo.set_default(
                    dto.workspace_id, created.id
                )
                if promoted is not None:
                    created = promoted
            elif dto.is_default is None:
                promoted = await self.repo.set_default_if_none(
                    dto.workspace_id, created.id
                )
                if promoted is not None:
                    created = promoted

        return await self._create_brand_guideline_response(
            created,
            include_presigned_urls=False,
            parent=parent_model,
            parent_resolved=True,
            child_count=0,
        )

    async def update_guideline(
        self,
        guideline_id: int,
        dto: UpdateBrandGuidelineDto,
        current_user: UserModel,
    ) -> BrandGuidelineResponseDto:
        """Updates metadata and/or brand content on an existing COMPLETED brand guideline."""
        guideline = await self.repo.get_by_id(guideline_id)
        if not guideline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )

        is_system_admin = UserRoleEnum.ADMIN in (current_user.roles or [])
        if guideline.workspace_id is None:
            if not is_system_admin:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only a system admin can update global brand guidelines.",
                )
        else:
            await self._authorize_workspace_manage(
                guideline.workspace_id, current_user
            )

        status_val = (
            guideline.status.value
            if isinstance(guideline.status, JobStatusEnum)
            else str(guideline.status)
        )
        if status_val != JobStatusEnum.COMPLETED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only completed brand guidelines can be edited.",
            )

        update_data = {
            field: getattr(dto, field) for field in dto.model_fields_set
        }
        if (
            "inheritance_modes" in update_data
            and guideline.parent_guideline_id is None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="inheritance_modes can only be set on a sub-guideline.",
            )

        parent_model: BrandGuidelineModel | None = None
        if guideline.parent_guideline_id is not None:
            fetched_parent = await self.repo.get_by_id(
                guideline.parent_guideline_id
            )
            if isinstance(fetched_parent, BrandGuidelineModel):
                parent_model = fetched_parent

        if (
            any(field in update_data for field in CONTENT_FIELDS)
            or "inheritance_modes" in update_data
        ):
            candidate_model = guideline.model_copy(update=update_data)
            effective_candidate = (
                resolve_effective_brand_guideline(candidate_model, parent_model)
                if parent_model is not None
                else candidate_model
            )
            has_any_content = any(
                (getattr(effective_candidate, field, None) or "").strip()
                for field in CONTENT_FIELDS
            )
            if not has_any_content:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Provide at least one style, voice, or per-medium guidance summary.",
                )

        updated = await self.repo.update(guideline_id, update_data)
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )
        return await self._create_brand_guideline_response(
            updated, parent=parent_model, parent_resolved=True
        )

    async def detach_guideline(
        self,
        guideline_id: int,
        current_user: UserModel,
    ) -> BrandGuidelineResponseDto:
        """Materializes effective inherited fields onto a sub-guideline and breaks the parent link."""
        guideline = await self.repo.get_by_id(guideline_id)
        if not guideline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )

        is_system_admin = UserRoleEnum.ADMIN in (current_user.roles or [])
        if guideline.workspace_id is None:
            if not is_system_admin:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only a system admin can detach global brand guidelines.",
                )
        else:
            await self._authorize_workspace_manage(
                guideline.workspace_id, current_user
            )

        status_val = (
            guideline.status.value
            if isinstance(guideline.status, JobStatusEnum)
            else str(guideline.status)
        )
        if status_val != JobStatusEnum.COMPLETED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only completed sub-guidelines can be detached.",
            )
        if guideline.parent_guideline_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This brand guideline is already standalone.",
            )

        parent = await self.repo.get_by_id(guideline.parent_guideline_id)
        resolved_fields: dict[str, object] = {}
        materialized_assets: list[BrandGuidelineAssetModel] | None = None
        previous_child_assets: list[BrandGuidelineAssetModel] = []
        if isinstance(parent, BrandGuidelineModel):
            resolved_fields, _ = resolve_effective_fields(guideline, parent)
            raw_assets_map = await self.repo.list_assets_for_guidelines(
                [gid for gid in (guideline_id, parent.id) if gid is not None]
            )
            if isinstance(raw_assets_map, dict):
                child_assets = list(raw_assets_map.get(guideline_id, []))
                previous_child_assets = child_assets
                parent_assets = (
                    list(raw_assets_map.get(parent.id, []))
                    if parent.id is not None
                    else []
                )
                effective_pairs, _ = resolve_effective_visual_assets(
                    child_assets,
                    parent_assets,
                    (guideline.inheritance_modes or {}).get("visual_assets"),
                )
                if effective_pairs or child_assets:
                    # Preserve up to MAX_PINNED_BRAND_ASSETS non-primary pins,
                    # prioritizing the sub-kit's own pins over inherited parent pins.
                    pinned_indices: set[int] = set()
                    for prefer_from_parent in (False, True):
                        for idx, (asset, from_parent) in enumerate(
                            effective_pairs
                        ):
                            if len(pinned_indices) >= MAX_PINNED_BRAND_ASSETS:
                                break
                            if (
                                from_parent == prefer_from_parent
                                and asset.is_pinned
                                and not asset.is_primary_logo
                            ):
                                pinned_indices.add(idx)

                    cloned_assets: list[BrandGuidelineAssetModel] = []
                    for idx, (asset, from_parent) in enumerate(effective_pairs):
                        gcs_uri = asset.gcs_uri
                        thumb_uri = asset.thumbnail_gcs_uri
                        if from_parent:
                            # Copy inherited blob into an independent GCS object so
                            # deleting either kit later never affects the other.
                            raw_bytes = await asyncio.to_thread(
                                self.gcs_service.download_bytes_from_gcs,
                                asset.gcs_uri,
                            )
                            if raw_bytes:
                                try:
                                    normalized = await asyncio.to_thread(
                                        normalize_and_thumbnail_image,
                                        raw_bytes,
                                        prefer_png=(
                                            asset.mime_type == "image/png"
                                        ),
                                    )
                                    (
                                        gcs_uri,
                                        thumb_uri,
                                    ) = await _upload_normalized_brand_asset_to_gcs(
                                        self.gcs_service,
                                        normalized,
                                        guideline.workspace_id,
                                        asset.original_filename,
                                    )
                                except (
                                    Exception
                                ):  # pylint: disable=broad-exception-caught
                                    logger.warning(
                                        "Falling back to shared GCS URI when detaching brand asset %s.",
                                        asset.id,
                                        exc_info=True,
                                    )
                        cloned_assets.append(
                            BrandGuidelineAssetModel(
                                guideline_id=guideline_id,
                                gcs_uri=gcs_uri,
                                thumbnail_gcs_uri=thumb_uri,
                                original_filename=asset.original_filename,
                                mime_type=asset.mime_type,
                                role=asset.role,
                                is_primary_logo=asset.is_primary_logo,
                                is_pinned=idx in pinned_indices,
                                display_order=idx,
                                notes=asset.notes,
                                origin=asset.origin,
                                created_by=asset.created_by,
                            )
                        )
                    materialized_assets = cloned_assets

        detach_update: dict[str, object] = {
            **resolved_fields,
            "parent_guideline_id": None,
            "inheritance_modes": {},
        }
        updated = await self.repo.update(guideline_id, detach_update)
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )
        if materialized_assets is not None:
            await self.repo.replace_assets_for_guideline(
                guideline_id, materialized_assets
            )
            if previous_child_assets:
                retained_uris = {
                    uri
                    for asset in materialized_assets
                    for uri in (asset.gcs_uri, asset.thumbnail_gcs_uri)
                    if uri
                }
                dropped_assets = [
                    asset
                    for asset in previous_child_assets
                    if (asset.gcs_uri and asset.gcs_uri not in retained_uris)
                    or (
                        asset.thumbnail_gcs_uri
                        and asset.thumbnail_gcs_uri not in retained_uris
                    )
                ]
                if dropped_assets:
                    await _cleanup_unreferenced_asset_blobs(
                        self.repo, self.gcs_service, dropped_assets
                    )
        return await self._create_brand_guideline_response(
            updated, parent=None, parent_resolved=True, child_count=0
        )

    async def _authorize_manage_completed_guideline(
        self,
        guideline_id: int,
        current_user: UserModel,
    ) -> BrandGuidelineModel:
        guideline = await self.repo.get_by_id(guideline_id)
        if not guideline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )
        is_system_admin = UserRoleEnum.ADMIN in (current_user.roles or [])
        if guideline.workspace_id is None:
            if not is_system_admin:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only a system admin can manage global brand guidelines.",
                )
        else:
            await self._authorize_workspace_manage(
                guideline.workspace_id, current_user
            )
        status_val = (
            guideline.status.value
            if isinstance(guideline.status, JobStatusEnum)
            else str(guideline.status)
        )
        if status_val != JobStatusEnum.COMPLETED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Visual assets can only be managed on completed brand guidelines.",
            )
        return guideline

    async def upload_brand_asset(
        self,
        guideline_id: int,
        *,
        file_bytes: bytes,
        filename: str,
        role: BrandAssetRoleEnum,
        is_primary_logo: bool,
        notes: str | None,
        current_user: UserModel,
    ) -> BrandGuidelineAssetResponseDto:
        """Uploads a dedicated image asset directly into a Brand Guideline."""
        guideline = await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        if len(file_bytes) > MAX_BRAND_ASSET_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=(
                    f"Image exceeds maximum size of "
                    f"{MAX_BRAND_ASSET_UPLOAD_BYTES // (1024 * 1024)} MB."
                ),
            )
        existing_count = await self.repo.count_assets_for_guideline(
            guideline_id
        )
        if existing_count >= MAX_BRAND_ASSETS_PER_KIT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"A brand guideline can have at most "
                    f"{MAX_BRAND_ASSETS_PER_KIT} visual assets."
                ),
            )
        try:
            normalized = await asyncio.to_thread(
                normalize_and_thumbnail_image,
                file_bytes,
                prefer_png=(role == BrandAssetRoleEnum.LOGO or is_primary_logo),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        safe_name = self._sanitize_upload_filename(
            filename, fallback=f"brand-asset.{normalized.extension}"
        )
        main_uri, thumb_uri = await _upload_normalized_brand_asset_to_gcs(
            self.gcs_service,
            normalized,
            guideline.workspace_id,
            safe_name,
        )
        effective_role = BrandAssetRoleEnum.LOGO if is_primary_logo else role
        clean_notes = (
            (notes.replace("\x00", "").strip()[:250] or None)
            if isinstance(notes, str)
            else None
        )
        created = await self.repo.create_asset(
            BrandGuidelineAssetModel(
                guideline_id=guideline_id,
                gcs_uri=main_uri,
                thumbnail_gcs_uri=thumb_uri,
                original_filename=safe_name[:255],
                mime_type=normalized.mime_type,
                role=effective_role,
                is_primary_logo=is_primary_logo,
                display_order=existing_count,
                notes=clean_notes,
                origin=BrandAssetOriginEnum.UPLOAD,
                created_by=current_user.id,
            )
        )
        signed = await self._presign_uris(self._collect_asset_uris([created]))
        return self._to_asset_response_dto(created, signed)

    async def import_brand_asset_from_gallery(
        self,
        guideline_id: int,
        dto: ImportBrandAssetDto,
        current_user: UserModel,
    ) -> BrandGuidelineAssetResponseDto:
        """Copies an authorized Gallery SourceAsset or MediaItem image into a Brand Kit."""
        guideline = await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        existing_count = await self.repo.count_assets_for_guideline(
            guideline_id
        )
        if existing_count >= MAX_BRAND_ASSETS_PER_KIT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"A brand guideline can have at most "
                    f"{MAX_BRAND_ASSETS_PER_KIT} visual assets."
                ),
            )
        effective_is_pinned = bool(dto.is_pinned and not dto.is_primary_logo)
        if effective_is_pinned:
            existing_assets = await self.repo.list_assets_for_guideline(
                guideline_id
            )
            pinned_count = sum(
                1
                for a in existing_assets
                if a.is_pinned and not a.is_primary_logo
            )
            if pinned_count >= MAX_PINNED_BRAND_ASSETS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"You can pin at most {MAX_PINNED_BRAND_ASSETS} "
                        "priority assets for Auto selection."
                    ),
                )

        source_gcs_uri: str | None = None
        source_filename = "gallery-asset.png"
        source_mime: str | None = None

        if dto.source_type == "source_asset":
            await ensure_can_reference_inputs(
                self.repo.db,
                current_user,
                source_asset_ids=[dto.source_id],
            )
            source_asset = await SourceAssetRepository(self.repo.db).get_by_id(
                dto.source_id
            )
            if (
                source_asset is None
                or getattr(source_asset, "deleted_at", None) is not None
                or not source_asset.gcs_uri
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Source asset not found.",
                )
            source_mime = (
                source_asset.mime_type.value
                if hasattr(source_asset.mime_type, "value")
                else str(source_asset.mime_type or "")
            )
            if not source_mime.startswith("image/"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Only image assets can be attached to a brand guideline.",
                )
            source_gcs_uri = source_asset.gcs_uri
            source_filename = (
                source_asset.original_filename or f"asset-{dto.source_id}.png"
            )
        else:
            await ensure_can_reference_inputs(
                self.repo.db,
                current_user,
                media_item_ids=[dto.source_id],
            )
            media_item = await MediaRepository(self.repo.db).get_by_id(
                dto.source_id
            )
            if (
                media_item is None
                or getattr(media_item, "deleted_at", None) is not None
                or not media_item.gcs_uris
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Media item not found.",
                )
            if not (0 <= dto.media_index < len(media_item.gcs_uris)):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected media index is out of range.",
                )
            source_mime = (
                media_item.mime_type.value
                if hasattr(media_item.mime_type, "value")
                else str(media_item.mime_type or "")
            )
            if not source_mime.startswith("image/"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Only image media items can be attached to a brand guideline.",
                )
            source_gcs_uri = media_item.gcs_uris[dto.media_index]
            source_filename = (
                media_item.file_name
                or f"media-{dto.source_id}-{dto.media_index}.png"
            )

        raw_bytes = await asyncio.to_thread(
            self.gcs_service.download_bytes_from_gcs, source_gcs_uri
        )
        if not raw_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to load image bytes from storage.",
            )
        try:
            normalized = await asyncio.to_thread(
                normalize_and_thumbnail_image,
                raw_bytes,
                prefer_png=(
                    dto.role == BrandAssetRoleEnum.LOGO
                    or dto.is_primary_logo
                    or source_mime == "image/png"
                ),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        safe_name = self._sanitize_upload_filename(
            source_filename, fallback=f"gallery-asset.{normalized.extension}"
        )
        main_uri, thumb_uri = await _upload_normalized_brand_asset_to_gcs(
            self.gcs_service,
            normalized,
            guideline.workspace_id,
            safe_name,
        )
        created = await self.repo.create_asset(
            BrandGuidelineAssetModel(
                guideline_id=guideline_id,
                gcs_uri=main_uri,
                thumbnail_gcs_uri=thumb_uri,
                original_filename=safe_name[:255],
                mime_type=normalized.mime_type,
                role=dto.role,
                is_primary_logo=dto.is_primary_logo,
                is_pinned=effective_is_pinned,
                display_order=existing_count,
                notes=dto.notes,
                origin=BrandAssetOriginEnum.GALLERY_IMPORT,
                created_by=current_user.id,
            )
        )
        signed = await self._presign_uris(self._collect_asset_uris([created]))
        return self._to_asset_response_dto(created, signed)

    async def list_brand_assets(
        self,
        guideline_id: int,
        current_user: UserModel,
        *,
        role: BrandAssetRoleEnum | None = None,
        q: str | None = None,
        effective: bool = False,
        limit: int = 40,
        offset: int = 0,
    ) -> BrandGuidelineAssetListResponseDto:
        """Lists, searches, and paginates visual assets for a brand guideline."""
        guideline = await self.repo.get_by_id(guideline_id)
        if not guideline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )
        if guideline.workspace_id is not None:
            await self._authorize_workspace_read(
                guideline.workspace_id, current_user
            )

        pairs: list[tuple[BrandGuidelineAssetModel, bool]] = []
        if effective and guideline.parent_guideline_id is not None:
            assets_map = await self.repo.list_assets_for_guidelines(
                [guideline_id, guideline.parent_guideline_id]
            )
            own_assets = assets_map.get(guideline_id, [])
            parent_assets = assets_map.get(guideline.parent_guideline_id, [])
            pairs, _ = resolve_effective_visual_assets(
                own_assets,
                parent_assets,
                (guideline.inheritance_modes or {}).get("visual_assets"),
            )
        else:
            own_assets = await self.repo.list_assets_for_guideline(guideline_id)
            pairs = [(a, False) for a in own_assets]

        counts_by_role: dict[str, int] = {
            "all": len(pairs),
            BrandAssetRoleEnum.LOGO.value: 0,
            BrandAssetRoleEnum.PRODUCT.value: 0,
            BrandAssetRoleEnum.STYLE_REFERENCE.value: 0,
        }
        for asset, _ in pairs:
            r_val = (
                asset.role.value
                if isinstance(asset.role, BrandAssetRoleEnum)
                else str(asset.role)
            )
            counts_by_role[r_val] = counts_by_role.get(r_val, 0) + 1

        needle = (q or "").strip().lower()
        filtered: list[tuple[BrandGuidelineAssetModel, bool]] = []
        for asset, from_parent in pairs:
            r_val = (
                asset.role.value
                if isinstance(asset.role, BrandAssetRoleEnum)
                else str(asset.role)
            )
            if role is not None and r_val != role.value:
                continue
            if needle:
                haystack = (
                    f"{asset.original_filename} {asset.notes or ''} {r_val}"
                ).lower()
                if needle not in haystack:
                    continue
            filtered.append((asset, from_parent))

        total = len(filtered)
        page_slice = filtered[offset : offset + limit]
        signed = await self._presign_uris(
            self._collect_asset_uris(asset for asset, _ in page_slice)
        )

        dtos = [
            self._to_asset_response_dto(
                asset, signed, inherited_from_parent=from_parent
            )
            for asset, from_parent in page_slice
        ]
        return BrandGuidelineAssetListResponseDto(
            data=dtos,
            total=total,
            counts_by_role=counts_by_role,
            limit=limit,
            offset=offset,
        )

    async def update_brand_asset(
        self,
        guideline_id: int,
        asset_id: int,
        dto: UpdateBrandAssetDto,
        current_user: UserModel,
    ) -> BrandGuidelineAssetResponseDto:
        """Updates metadata, role, primary logo flag, pin state, or sort order."""
        await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        if dto.is_pinned is True:
            existing_assets = await self.repo.list_assets_for_guideline(
                guideline_id
            )
            pinned_others = [
                a
                for a in existing_assets
                if a.is_pinned and not a.is_primary_logo and a.id != asset_id
            ]
            if len(pinned_others) >= MAX_PINNED_BRAND_ASSETS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"You can pin at most {MAX_PINNED_BRAND_ASSETS} "
                        "priority assets for Auto selection."
                    ),
                )
        update_data = {
            field: getattr(dto, field) for field in dto.model_fields_set
        }
        updated = await self.repo.update_asset(
            guideline_id, asset_id, update_data
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand visual asset not found.",
            )
        signed = await self._presign_uris(self._collect_asset_uris([updated]))
        return self._to_asset_response_dto(updated, signed)

    async def bulk_update_brand_assets(
        self,
        guideline_id: int,
        dto: BulkUpdateBrandAssetsDto,
        current_user: UserModel,
    ) -> list[BrandGuidelineAssetResponseDto]:
        """Bulk-updates role and/or Auto-priority pin across selected assets."""
        await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        if dto.is_pinned is True:
            existing_assets = await self.repo.list_assets_for_guideline(
                guideline_id
            )
            target_set = set(dto.asset_ids)
            demotes_primary = dto.role not in (None, BrandAssetRoleEnum.LOGO)
            resulting_pinned_count = 0
            for asset in existing_assets:
                will_be_primary = asset.is_primary_logo and not (
                    demotes_primary and asset.id in target_set
                )
                if not will_be_primary and (
                    asset.is_pinned or asset.id in target_set
                ):
                    resulting_pinned_count += 1
            if resulting_pinned_count > MAX_PINNED_BRAND_ASSETS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"You can pin at most {MAX_PINNED_BRAND_ASSETS} "
                        "priority assets for Auto selection."
                    ),
                )
        updated = await self.repo.bulk_update_assets(
            guideline_id,
            dto.asset_ids,
            role=dto.role,
            is_pinned=dto.is_pinned,
        )
        signed = await self._presign_uris(self._collect_asset_uris(updated))
        return [self._to_asset_response_dto(a, signed) for a in updated]

    async def bulk_delete_brand_assets(
        self,
        guideline_id: int,
        dto: BulkDeleteBrandAssetsDto,
        current_user: UserModel,
    ) -> int:
        """Bulk-deletes selected brand assets and cleans up unreferenced GCS blobs."""
        await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        deleted = await self.repo.bulk_delete_assets(
            guideline_id, dto.asset_ids
        )
        if deleted:
            await _cleanup_unreferenced_asset_blobs(
                self.repo, self.gcs_service, deleted
            )
        return len(deleted)

    async def generate_asset_pdf_upload_url(
        self,
        guideline_id: int,
        request_dto: ExtractPdfAssetsUploadUrlDto,
        current_user: UserModel,
    ) -> GenerateUploadUrlResponseDto:
        """Generates a signed GCS PUT URL for a temporary PDF used for visual-asset-only extraction."""
        guideline = await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        existing_count = await self.repo.count_assets_for_guideline(
            guideline_id
        )
        if existing_count >= MAX_BRAND_ASSETS_PER_KIT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"A brand guideline can have at most "
                    f"{MAX_BRAND_ASSETS_PER_KIT} visual assets."
                ),
            )

        bucket_name = self._configured_bucket_name()
        safe_filename = self._sanitize_upload_filename(
            request_dto.filename, fallback="brand-assets.pdf"
        )
        scope_segment = (
            str(guideline.workspace_id)
            if guideline.workspace_id is not None
            else "global"
        )
        file_uuid = uuid.uuid4()
        destination_blob_name = (
            f"brand-guidelines/{scope_segment}/tmp-extract/"
            f"{file_uuid}/{safe_filename}"
        )
        signed_url, gcs_uri = await asyncio.to_thread(
            self.iam_signer_credentials.generate_v4_upload_signed_url,
            destination_blob_name,
            request_dto.content_type,
            bucket_name,
        )
        if not signed_url or not gcs_uri:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "Could not generate upload URL.",
            )
        return GenerateUploadUrlResponseDto(
            upload_url=signed_url, gcs_uri=gcs_uri
        )

    async def extract_brand_assets_from_pdf(
        self,
        guideline_id: int,
        dto: ExtractBrandAssetsFromPdfDto,
        current_user: UserModel,
    ) -> ExtractBrandAssetsFromPdfResponseDto:
        """Extracts visual assets only from a temporary PDF and appends them to an existing kit."""
        guideline = await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        self._validate_upload_gcs_uri(
            dto.gcs_uri, guideline.workspace_id, subprefix="tmp-extract"
        )

        try:
            existing_assets = await self.repo.list_assets_for_guideline(
                guideline_id
            )
            remaining_slots = max(
                0, MAX_BRAND_ASSETS_PER_KIT - len(existing_assets)
            )
            if remaining_slots <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"A brand guideline can have at most "
                        f"{MAX_BRAND_ASSETS_PER_KIT} visual assets."
                    ),
                )

            blob_size = await asyncio.to_thread(
                self.gcs_service.get_blob_size, dto.gcs_uri
            )
            if (
                isinstance(blob_size, int)
                and blob_size > MAX_ASSET_PDF_UPLOAD_BYTES
            ):
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=(
                        f"PDF exceeds maximum size of "
                        f"{MAX_ASSET_PDF_UPLOAD_BYTES // (1024 * 1024)} MB "
                        "for visual asset extraction."
                    ),
                )

            pdf_bytes = await asyncio.to_thread(
                self.gcs_service.download_bytes_from_gcs, dto.gcs_uri
            )
            if not pdf_bytes:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Uploaded PDF file could not be read from storage.",
                )
            if len(pdf_bytes) > MAX_ASSET_PDF_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=(
                        f"PDF exceeds maximum size of "
                        f"{MAX_ASSET_PDF_UPLOAD_BYTES // (1024 * 1024)} MB "
                        "for visual asset extraction."
                    ),
                )

            has_existing_primary = any(
                a.is_primary_logo for a in existing_assets
            )
            (
                extracted_models,
                skipped_due_to_limit,
            ) = await _extract_and_upload_pdf_visual_assets_with_stats(
                pdf_bytes,
                guideline_id=guideline_id,
                brand_name=guideline.name,
                visual_style_summary=guideline.visual_style_summary,
                workspace_id=guideline.workspace_id,
                gcs_service=self.gcs_service,
                gemini_service=self.gemini_service,
                worker_logger=logger,
                max_assets=remaining_slots,
                allow_primary_logo=not has_existing_primary,
                asset_only_mode=True,
                starting_display_order=len(existing_assets),
                created_by=current_user.id,
            )

            created_rows: list[BrandGuidelineAssetModel] = []
            for model in extracted_models:
                created = await self.repo.create_asset(model)
                created_rows.append(created)

            signed = await self._presign_uris(
                self._collect_asset_uris(created_rows)
            )
            added_dtos = [
                self._to_asset_response_dto(a, signed) for a in created_rows
            ]
            return ExtractBrandAssetsFromPdfResponseDto(
                added_assets=added_dtos,
                extracted_count=len(added_dtos),
                skipped_due_to_limit=skipped_due_to_limit,
            )
        finally:
            try:
                await asyncio.to_thread(
                    self.gcs_service.delete_blob_from_uri, dto.gcs_uri
                )
            except Exception:  # pylint: disable=broad-exception-caught
                logger.warning(
                    "Failed to delete temporary asset-extraction PDF %s.",
                    dto.gcs_uri,
                    exc_info=True,
                )

    async def delete_brand_asset(
        self,
        guideline_id: int,
        asset_id: int,
        current_user: UserModel,
    ) -> None:
        """Deletes a brand visual asset and removes its GCS blobs if unreferenced."""
        await self._authorize_manage_completed_guideline(
            guideline_id, current_user
        )
        deleted = await self.repo.delete_asset(guideline_id, asset_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand visual asset not found.",
            )
        await _cleanup_unreferenced_asset_blobs(
            self.repo, self.gcs_service, [deleted]
        )

    async def get_guideline_by_id(
        self,
        guideline_id: int,
        current_user: UserModel,
    ) -> BrandGuidelineResponseDto | None:
        """Retrieves a single brand guideline and performs an authorization check."""
        guideline = await self.repo.get_by_id(guideline_id)

        if not guideline:
            return None

        # Global guidelines can be seen by any authenticated user
        if not guideline.workspace_id:
            return await self._create_brand_guideline_response(guideline)

        await self._authorize_workspace_read(
            guideline.workspace_id, current_user
        )

        return await self._create_brand_guideline_response(guideline)

    async def get_guideline_by_workspace_id(
        self,
        workspace_id: int,
        current_user: UserModel,
    ) -> BrandGuidelineResponseDto | None:
        """Retrieves the default (or latest) brand guideline for a workspace."""
        await self._authorize_workspace_read(workspace_id, current_user)

        search_dto = BrandGuidelineSearchDto(workspace_id=workspace_id, limit=1)
        response = await self.repo.query(search_dto, workspace_id=workspace_id)

        if not response.data:
            return None

        return await self._create_brand_guideline_response(response.data[0])

    async def list_guidelines_for_workspace(
        self,
        workspace_id: int,
        current_user: UserModel,
        *,
        q: str | None = None,
        category: str | None = None,
        status_filter: JobStatusEnum | None = None,
        limit: int = 24,
        offset: int = 0,
    ) -> PaginationResponseDto[BrandGuidelineResponseDto]:
        """Lists the brand guidelines catalogue for a shared workspace."""
        await self._authorize_workspace_read(workspace_id, current_user)

        search_dto = BrandGuidelineSearchDto(
            workspace_id=workspace_id,
            q=q,
            category=category,
            status=status_filter,
            limit=limit,
            offset=offset,
        )
        page = await self.repo.query(search_dto, workspace_id=workspace_id)
        rows = page.data or []
        by_id = {g.id: g for g in rows if g.id is not None}
        missing_parent_ids = {
            g.parent_guideline_id
            for g in rows
            if g.parent_guideline_id is not None
            and g.parent_guideline_id not in by_id
        }
        if missing_parent_ids:
            fetched_parents = await self.repo.get_by_ids(missing_parent_ids)
            if isinstance(fetched_parents, dict):
                by_id.update(fetched_parents)

        root_ids = [
            g.id
            for g in rows
            if g.id is not None and g.parent_guideline_id is None
        ]
        child_counts: dict[int, int] = {}
        if root_ids:
            raw_counts = await self.repo.count_children_by_parent_ids(root_ids)
            if isinstance(raw_counts, dict):
                child_counts = raw_counts

        all_guideline_ids = list(by_id.keys())
        raw_assets_map = await self.repo.list_assets_for_guidelines(
            all_guideline_ids
        )
        assets_by_guideline: dict[int, list[BrandGuidelineAssetModel]] = (
            raw_assets_map if isinstance(raw_assets_map, dict) else {}
        )
        catalogue_preview_limit = 6
        preview_assets = (
            asset
            for asset_list in assets_by_guideline.values()
            for idx, asset in enumerate(asset_list)
            if idx < catalogue_preview_limit or asset.is_primary_logo
        )
        signed_url_cache = await self._presign_uris(
            self._collect_asset_uris(preview_assets)
        )

        items = [
            await self._create_brand_guideline_response(
                g,
                include_presigned_urls=False,
                parent=(
                    by_id.get(g.parent_guideline_id)
                    if g.parent_guideline_id is not None
                    else None
                ),
                parent_resolved=True,
                child_count=(
                    child_counts.get(g.id, 0) if g.id is not None else 0
                ),
                assets_by_guideline=assets_by_guideline,
                signed_url_cache=signed_url_cache,
                visual_assets_preview_limit=catalogue_preview_limit,
            )
            for g in rows
        ]
        return PaginationResponseDto[BrandGuidelineResponseDto](
            data=items,
            count=page.count,
            page=page.page,
            page_size=page.page_size,
            total_pages=page.total_pages,
        )

    async def set_default_guideline(
        self,
        guideline_id: int,
        current_user: UserModel,
    ) -> BrandGuidelineResponseDto:
        """Marks a completed workspace brand guideline as the workspace default."""
        guideline = await self.repo.get_by_id(guideline_id)
        if not guideline:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )
        if guideline.workspace_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Global brand guidelines cannot be set as a workspace default.",
            )

        await self._authorize_workspace_manage(
            guideline.workspace_id, current_user
        )

        status_val = (
            guideline.status.value
            if isinstance(guideline.status, JobStatusEnum)
            else str(guideline.status)
        )
        if status_val != JobStatusEnum.COMPLETED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only completed brand guidelines can be set as the workspace default.",
            )

        updated = await self.repo.set_default(
            guideline.workspace_id, guideline_id
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Brand guideline not found.",
            )
        return await self._create_brand_guideline_response(updated)

    async def delete_guideline(
        self, guideline_id: int, current_user: UserModel
    ):
        """Deletes a brand guideline and all its associated assets after an
        authorization check.
        """
        # 1. Fetch the guideline
        guideline = await self.repo.get_by_id(guideline_id)
        if not guideline:
            # If it doesn't exist, we can consider the deletion successful.
            logger.warning(
                f"Attempted to delete non-existent guideline with ID: {guideline_id}",
            )
            return

        # 2. Authorization Check
        is_system_admin = UserRoleEnum.ADMIN in (current_user.roles or [])

        # Global guidelines can only be deleted by admins
        if not guideline.workspace_id:
            if not is_system_admin:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only a system admin can delete global brand guidelines.",
                )
        else:  # Workspace-specific guideline
            await self._authorize_workspace_manage(
                guideline.workspace_id, current_user
            )

        # 3. Block deletion if active sub-guidelines inherit from this kit
        child_count = await self.repo.count_children(guideline_id)
        if isinstance(child_count, int) and child_count > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Cannot delete '{guideline.name}' because {child_count} "
                    "sub-guideline(s) inherit from it. Detach or delete the "
                    "sub-guidelines first."
                ),
            )

        was_default = bool(guideline.is_default)
        workspace_id = guideline.workspace_id

        # 4. Perform deletion
        await self._delete_guideline_and_assets(guideline)

        # 5. Promote the newest remaining kit if the default was deleted
        if was_default and workspace_id is not None:
            await self.repo.promote_latest_default(workspace_id)
