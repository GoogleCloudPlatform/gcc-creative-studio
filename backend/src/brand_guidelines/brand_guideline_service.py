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
from concurrent.futures import (
    ThreadPoolExecutor,
)

from fastapi import Depends, HTTPException, status
from google.cloud.logging import Client as LoggerClient
from google.cloud.logging.handlers import CloudLoggingHandler
from pypdf import PdfReader, PdfWriter

from src.auth.iam_signer_credentials_service import IamSignerCredentials
from src.brand_guidelines.dto.brand_guideline_editor_dto import (
    CONTENT_FIELDS,
    CreateManualBrandGuidelineDto,
    UpdateBrandGuidelineDto,
)
from src.brand_guidelines.dto.brand_guideline_response_dto import (
    BrandGuidelineResponseDto,
    EffectiveBrandGuidelineDto,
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
)
from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandGuidelineModel,
)
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.schema.media_item_model import JobStatusEnum
from src.common.storage_service import GcsService
from src.multimodal.gemini_service import GeminiService
from src.users.user_model import UserModel, UserRoleEnum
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
) -> None:
    """Persists completed extraction results, then applies default/replace transitions.

    Deferring both default switching and old-kit deletion until COMPLETED guarantees
    that an extraction failure never leaves the workspace without its previous kit
    or disrupts default-based generations while processing.
    """
    final_update = dict(update_data)
    if parent_guideline_id is not None:
        final_update["inheritance_modes"] = infer_pdf_sub_guideline_modes(
            final_update, initial_inheritance_modes
        )
    await repo.update(guideline_id, _sanitize_pg_update_data(final_update))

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
        await repo.repoint_children(replaced_kit.id, guideline_id, workspace_id)
        await repo.delete(replaced_kit.id)
        if replaced_kit.source_pdf_gcs_uris:
            delete_tasks = [
                asyncio.to_thread(gcs_service.delete_blob_from_uri, uri)
                for uri in replaced_kit.source_pdf_gcs_uris
            ]
            await asyncio.gather(*delete_tasks, return_exceptions=True)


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

        # Delete all associated PDF chunks from GCS concurrently
        delete_tasks = [
            asyncio.to_thread(self.gcs_service.delete_blob_from_uri, uri)
            for uri in guideline.source_pdf_gcs_uris
        ]
        await asyncio.gather(*delete_tasks)

        # Delete the Firestore document
        if guideline.id:
            await self.repo.delete(guideline.id)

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

    async def _create_brand_guideline_response(
        self,
        guideline: BrandGuidelineModel,
        *,
        include_presigned_urls: bool = True,
        parent: BrandGuidelineModel | None = None,
        parent_resolved: bool = False,
        child_count: int | None = None,
    ) -> BrandGuidelineResponseDto:
        """Enriches a BrandGuidelineModel with presigned URLs and live inheritance preview."""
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

        effective_dto: EffectiveBrandGuidelineDto | None = None
        parent_name: str | None = None
        if resolved_parent is not None:
            parent_name = resolved_parent.name
            resolved_fields, field_sources = resolve_effective_fields(
                guideline, resolved_parent
            )
            if resolved_fields:
                effective_dto = EffectiveBrandGuidelineDto(
                    **resolved_fields,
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
    ) -> None:
        """Validates that gcs_uri belongs to the configured bucket and upload prefix."""
        bucket_name = self._configured_bucket_name()
        scope_segment = (
            str(workspace_id) if workspace_id is not None else "global"
        )
        expected_prefix = (
            f"gs://{bucket_name}/brand-guidelines/{scope_segment}/uploads/"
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
        if isinstance(parent, BrandGuidelineModel):
            resolved_fields, _ = resolve_effective_fields(guideline, parent)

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
        return await self._create_brand_guideline_response(
            updated, parent=None, parent_resolved=True, child_count=0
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
