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

"""Service layer for gallery search, enrichment, and bulk asset operations."""

import asyncio
import logging
import mimetypes
import tempfile
import zipfile

from fastapi import Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.audios.lyria3_text import normalize_audio_analysis
from src.auth.iam_signer_credentials_service import IamSignerCredentials
from src.database import get_db
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.schema.media_item_model import (
    JobStatusEnum,
    MediaItem,
    MediaItemModel,
    SourceAssetLink,
    SourceMediaItemLink,
)
from src.common.storage_service import GcsService
from src.galleries.dto.bulk_copy_dto import BulkCopyDto
from src.galleries.dto.bulk_delete_dto import BulkDeleteDto
from src.galleries.dto.bulk_download_dto import BulkDownloadDto
from src.galleries.dto.bulk_move_dto import BulkMoveDto
from src.galleries.dto.gallery_response_dto import (
    MediaItemResponse,
    SourceAssetLinkResponse,
    SourceMediaItemLinkResponse,
)
from src.galleries.dto.gallery_search_dto import GallerySearchDto
from src.galleries.dto.unified_gallery_response import (
    UnifiedGalleryItemResponse,
)
from src.galleries.repository.unified_gallery_repository import (
    UnifiedGalleryRepository,
)
from src.galleries.revision_lineage import (
    COPIED_ASSET_EXCLUDE_FIELDS,
    COPIED_MEDIA_EXCLUDE_FIELDS,
    sanitize_copied_media_kwargs,
    stack_root_expr,
)
from src.images.imagen_service import ImagenService
from src.images.repository.media_item_repository import MediaRepository
from src.source_assets.repository.source_asset_repository import (
    SourceAssetRepository,
)
from src.common.media_utils import extract_youtube_video_id
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    AssetTypeEnum,
    SourceAsset,
    SourceAssetModel,
)
from src.users.repository.user_repository import UserRepository
from src.users.user_model import User, UserModel, UserRoleEnum
from src.workspaces.repository.workspace_repository import WorkspaceRepository
from src.workspaces.schema.workspace_model import WorkspaceScopeEnum
from src.workspaces.workspace_auth_guard import (
    WorkspaceAuth,
    get_accessible_shared_workspace_ids,
    is_workspace_manager,
)
from src.tags.repository.tags_repository import TagsRepository
from src.tags.schema.tags_model import Tag, TagModel, media_item_tags
from src.folders.dto.folder_dto import ConflictStrategyEnum
from src.folders.folder_service import (
    FolderService,
    ITEMS_NOT_OWNED_DETAIL,
)
from src.folders.schema.folder_model import Folder
from src.folders.repository.folder_repository import FolderRepository

logger = logging.getLogger(__name__)


class GalleryService:
    """Provides business logic for querying media items and preparing them for the gallery."""

    def __init__(
        self,
        media_repo: MediaRepository = Depends(),
        source_asset_repo: SourceAssetRepository = Depends(),
        unified_gallery_repo: UnifiedGalleryRepository = Depends(),
        user_repo: UserRepository = Depends(),
        workspace_repo: WorkspaceRepository = Depends(),
        iam_signer_credentials: IamSignerCredentials = Depends(),
        workspace_auth: WorkspaceAuth = Depends(),
        imagen_service: ImagenService = Depends(),
        gcs_service: GcsService = Depends(),
        tags_repo: TagsRepository = Depends(),
        folder_repo: FolderRepository = Depends(),
        db: AsyncSession = Depends(get_db),
    ):
        """Initializes the service with its dependencies."""
        self.media_repo = media_repo
        self.source_asset_repo = source_asset_repo
        self.unified_gallery_repo = unified_gallery_repo
        self.user_repo = user_repo
        self.workspace_repo = workspace_repo
        self.iam_signer_credentials = iam_signer_credentials
        self.workspace_auth = workspace_auth
        self.imagen_service = imagen_service
        self.gcs_service = gcs_service
        self.tags_repo = tags_repo
        self.folder_repo = folder_repo
        self.db = db

    async def _sign_uri(self, uri: str | None) -> str:
        """Generates a presigned URL using the async signer."""
        return await self.iam_signer_credentials.generate_presigned_url_async(
            uri
        )

    async def _can_read_parent_workspace(
        self,
        parent_ws_id: int | None,
        item_ws_id: int,
        user: UserModel,
        is_system: bool = False,
    ) -> bool:
        if is_system or parent_ws_id == item_ws_id:
            return True
        if parent_ws_id is None:
            return False
        try:
            await self.workspace_auth.authorize(parent_ws_id, user)
            return True
        except HTTPException:
            return False

    async def _enrich_source_asset_link(
        self,
        link: SourceAssetLink,
        item_workspace_id: int,
        current_user: UserModel,
    ) -> SourceAssetLinkResponse | None:
        """Fetches the source asset document and generates a presigned URL for it."""
        asset_doc = await self.source_asset_repo.get_by_id(link.asset_id)

        if not asset_doc:
            return None

        is_sys = asset_doc.scope == AssetScopeEnum.SYSTEM
        if not await self._can_read_parent_workspace(
            asset_doc.workspace_id,
            item_workspace_id,
            current_user,
            is_system=is_sys,
        ):
            return None

        is_youtube = False
        if asset_doc.asset_type == AssetTypeEnum.YOUTUBE_VIDEO:
            is_youtube = True
        elif isinstance(
            asset_doc.external_url, str
        ) and extract_youtube_video_id(asset_doc.external_url):
            is_youtube = True

        if is_youtube:
            video_id = extract_youtube_video_id(asset_doc.external_url)
            presigned_url = asset_doc.external_url or ""
            presigned_thumbnail_url = (
                f"https://img.youtube.com/vi/{video_id}/mqdefault.jpg"
                if video_id
                else None
            )
            return SourceAssetLinkResponse(
                **link.model_dump(),
                presigned_url=presigned_url,
                presigned_thumbnail_url=presigned_thumbnail_url,
                gcs_uri=None,
                mime_type=asset_doc.mime_type,
                external_url=asset_doc.external_url,
            )

        tasks = [
            self._sign_uri(asset_doc.gcs_uri),
        ]

        # Check if the asset has a thumbnail and create a task for it.
        # This requires the SourceAsset model to have a `thumbnail_gcs_uri` field.
        if asset_doc.thumbnail_gcs_uri:
            tasks.append(
                self._sign_uri(asset_doc.thumbnail_gcs_uri),
            )

        results = await asyncio.gather(*tasks)
        presigned_url = results[0]
        presigned_thumbnail_url = results[1] if len(results) > 1 else None

        return SourceAssetLinkResponse(
            **link.model_dump(),
            presigned_url=presigned_url,
            presigned_thumbnail_url=presigned_thumbnail_url,
            gcs_uri=asset_doc.gcs_uri,
            mime_type=asset_doc.mime_type,
        )

    async def _enrich_source_media_item_link(
        self,
        link: SourceMediaItemLink,
        item_workspace_id: int,
        current_user: UserModel,
    ) -> SourceMediaItemLinkResponse | None:
        """Fetches the parent MediaItem document and generates a presigned URL
        for the specific image that was used as input.
        """
        parent_item = await self.media_repo.get_by_id(link.media_item_id)
        if (
            not parent_item
            or not parent_item.gcs_uris
            or not (0 <= link.media_index < len(parent_item.gcs_uris))
        ):
            return None

        if not await self._can_read_parent_workspace(
            parent_item.workspace_id,
            item_workspace_id,
            current_user,
        ):
            return None

        # Get the specific GCS URI of the parent image that was edited.
        parent_gcs_uri = parent_item.gcs_uris[link.media_index]

        # Prepare tasks for both the main media and its thumbnail
        tasks = [
            self._sign_uri(parent_gcs_uri),
        ]

        parent_thumbnail_gcs_uri = None
        if parent_item.thumbnail_uris and 0 <= link.media_index < len(
            parent_item.thumbnail_uris,
        ):
            parent_thumbnail_gcs_uri = parent_item.thumbnail_uris[
                link.media_index
            ]
            tasks.append(
                self._sign_uri(parent_thumbnail_gcs_uri),
            )

        results = await asyncio.gather(*tasks)
        presigned_url = results[0]
        presigned_thumbnail_url = results[1] if len(results) > 1 else None

        return SourceMediaItemLinkResponse(
            **link.model_dump(),
            presigned_url=presigned_url,
            presigned_thumbnail_url=presigned_thumbnail_url,
            gcs_uri=parent_gcs_uri,
            mime_type=parent_item.mime_type,
        )

    async def _create_gallery_response(
        self,
        item: MediaItemModel,
        current_user: UserModel,
    ) -> MediaItemResponse:
        """Helper function to convert a MediaItem into a GalleryItemResponse
        by generating presigned URLs in parallel for its GCS URIs.
        """
        all_gcs_uris = item.gcs_uris or []

        # 1. Create tasks for main media URLs
        main_url_tasks = [self._sign_uri(uri) for uri in all_gcs_uris if uri]

        # 1.5 Create tasks for original media URLs
        all_original_gcs_uris = item.original_gcs_uris or []
        original_url_tasks = [
            self._sign_uri(uri) for uri in all_original_gcs_uris if uri
        ]

        # 2. Create tasks for thumbnail URLs
        thumbnail_tasks = [
            self._sign_uri(uri) for uri in (item.thumbnail_uris or []) if uri
        ]

        # 3. Create tasks for source asset URLs
        source_asset_tasks = []
        if item.source_assets:
            source_asset_tasks = [
                self._enrich_source_asset_link(
                    link, item.workspace_id, current_user
                )
                for link in item.source_assets
            ]

        # 4. Create tasks for generated input asset URLs
        source_media_item_tasks = []
        if item.source_media_items:
            source_media_item_tasks = [
                self._enrich_source_media_item_link(
                    link, item.workspace_id, current_user
                )
                for link in item.source_media_items
            ]

        # 5. Gather all results concurrently
        (
            presigned_urls,
            original_presigned_urls,
            presigned_thumbnail_urls,
            enriched_source_assets_with_nones,
            enriched_source_media_items_with_nones,
        ) = await asyncio.gather(
            asyncio.gather(*main_url_tasks),
            asyncio.gather(*original_url_tasks),
            asyncio.gather(*thumbnail_tasks),
            asyncio.gather(*source_asset_tasks),
            asyncio.gather(*source_media_item_tasks),
        )

        enriched_source_assets = [
            asset for asset in enriched_source_assets_with_nones if asset
        ]
        enriched_source_media_items = [
            asset for asset in enriched_source_media_items_with_nones if asset
        ]

        # Create the response DTO, copying all original data and adding the new URLs
        return MediaItemResponse(
            **item.model_dump(exclude={"source_assets"}),
            presigned_urls=presigned_urls,
            original_presigned_urls=original_presigned_urls,
            presigned_thumbnail_urls=presigned_thumbnail_urls,
            enriched_source_assets=enriched_source_assets or None,
            enriched_source_media_items=enriched_source_media_items or None,
        )

    async def _enrich_unified_item(
        self,
        item: UnifiedGalleryItemResponse,
    ) -> UnifiedGalleryItemResponse:
        """Enriches a UnifiedGalleryItemResponse with presigned URLs."""

        is_youtube = False
        external_url = None
        if item.metadata:
            asset_type = item.metadata.get("assetType") or item.metadata.get(
                "asset_type"
            )
            external_url = item.metadata.get(
                "externalUrl"
            ) or item.metadata.get("external_url")
            if asset_type == AssetTypeEnum.YOUTUBE_VIDEO or (
                isinstance(external_url, str)
                and extract_youtube_video_id(external_url)
            ):
                is_youtube = True

        if is_youtube and external_url:
            video_id = extract_youtube_video_id(external_url)
            item.presigned_urls = [external_url]
            item.presigned_thumbnail_urls = (
                [f"https://img.youtube.com/vi/{video_id}/mqdefault.jpg"]
                if video_id
                else []
            )
            return item

        uris_to_sign = item.gcs_uris or []
        thumbnail_uris_to_sign = item.thumbnail_uris or []

        # Create tasks
        url_tasks = [self._sign_uri(uri) for uri in uris_to_sign if uri]

        thumbnail_tasks = [
            self._sign_uri(uri) for uri in thumbnail_uris_to_sign if uri
        ]

        (presigned_urls, presigned_thumbnail_urls) = await asyncio.gather(
            asyncio.gather(*url_tasks),
            asyncio.gather(*thumbnail_tasks),
        )

        item.presigned_urls = presigned_urls
        item.presigned_thumbnail_urls = presigned_thumbnail_urls
        return item

    @staticmethod
    def _extract_promotion_workspace_id(promo: object) -> int | None:
        if not isinstance(promo, dict):
            return None
        raw = promo.get("target_workspace_id")
        if raw is None:
            raw = promo.get("targetWorkspaceId")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            return raw
        return None

    async def _filter_accessible_promotions(
        self,
        items: list[UnifiedGalleryItemResponse],
        current_user: UserModel,
    ) -> None:
        """Strips promotions targeting workspaces the caller cannot read."""
        target_ids: set[int] = set()
        for item in items:
            promos = item.metadata.get("promotions") if item.metadata else None
            if not isinstance(promos, list):
                continue
            for promo in promos:
                target_ws_id = self._extract_promotion_workspace_id(promo)
                if target_ws_id is not None:
                    target_ids.add(target_ws_id)
        if not target_ids:
            return

        allowed_ids = await get_accessible_shared_workspace_ids(
            self.db, target_ids, current_user
        )
        for item in items:
            if not item.metadata or not isinstance(
                item.metadata.get("promotions"), list
            ):
                continue
            item.metadata["promotions"] = [
                promo
                for promo in item.metadata["promotions"]
                if self._extract_promotion_workspace_id(promo) in allowed_ids
            ]

    async def get_paginated_gallery(
        self,
        search_dto: GallerySearchDto,
        current_user: UserModel,
    ) -> PaginationResponseDto[UnifiedGalleryItemResponse]:
        """Performs a paginated and filtered search for media items.
        Authorization is handled by a dependency in the controller.
        """
        is_admin = UserRoleEnum.ADMIN in current_user.roles
        # If the user is not an admin, force the search to only show completed items
        if not is_admin:
            search_dto.status = JobStatusEnum.COMPLETED

        # If searching within a specific folder, validate the folder exists and belongs to this workspace
        if search_dto.folder_id is not None:
            folder = await self.folder_repo.get_folder_by_id(
                search_dto.folder_id
            )
            if not folder or (
                search_dto.workspace_id is not None
                and folder.workspace_id != search_dto.workspace_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Folder with ID {search_dto.folder_id} not found in this workspace.",
                )

        # Run the database query directly (it is async)
        # We assume UnifiedGalleryRepository.query handles filtering
        unified_items_query = await self.unified_gallery_repo.query(
            search_dto,
            requesting_user_id=current_user.id,
        )
        unified_items = unified_items_query.data or []
        await self._filter_accessible_promotions(unified_items, current_user)

        # Convert each MediaItem to a GalleryItemResponse in parallel
        response_tasks = [
            self._enrich_unified_item(item) for item in unified_items
        ]
        enriched_items = await asyncio.gather(*response_tasks)

        return PaginationResponseDto[UnifiedGalleryItemResponse](
            count=unified_items_query.count,
            page=unified_items_query.page,
            page_size=unified_items_query.page_size,
            total_pages=unified_items_query.total_pages,
            data=enriched_items,
        )

    async def _get_authorized_media_item(
        self,
        item_id: int,
        current_user: UserModel,
    ) -> MediaItemModel | None:
        """Fetches a media item and authorizes workspace access, or returns None if missing."""
        is_admin = UserRoleEnum.ADMIN in current_user.roles
        item = await self.media_repo.get_by_id(
            item_id, include_deleted=is_admin
        )
        if not item:
            return None

        workspace = await self.workspace_repo.get_by_id(item.workspace_id)
        if not workspace:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Parent workspace for this item not found.",
            )

        await self.workspace_auth.authorize(
            workspace_id=item.workspace_id,
            user=current_user,
        )
        return item

    async def get_media_audio_analysis(
        self,
        item_id: int,
        current_user: UserModel,
    ) -> dict | None:
        """Returns ``audio_analysis`` for a single authorized media item without signing URLs."""
        item = await self._get_authorized_media_item(item_id, current_user)
        if not item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Media item not found",
            )
        return normalize_audio_analysis(getattr(item, "audio_analysis", None))

    async def get_media_by_id(
        self,
        item_id: int,
        current_user: UserModel,
    ) -> MediaItemResponse | None:
        """Retrieves a single media item, performs an authorization check,
        and enriches it with presigned URLs.
        """
        item = await self._get_authorized_media_item(item_id, current_user)
        if not item:
            return None

        return await self.hydrate_media_item(item, current_user)

    async def hydrate_media_item(
        self,
        item: MediaItemModel,
        current_user: UserModel,
    ) -> MediaItemResponse:
        """Enriches a MediaItemModel with presigned URLs, tags, and user picture."""
        response = await self._create_gallery_response(item, current_user)
        if item.id is not None:
            response.tags = await self.tags_repo.get_tags_for_media_item(
                item.id
            )
        if item.user_id:
            user = await self.user_repo.get_by_id(item.user_id)
            if user:
                response.user_picture = user.picture
        return response

    async def hydrate_media_items(
        self,
        items: list[MediaItemModel],
        current_user: UserModel,
    ) -> list[MediaItemResponse]:
        """Batch-enriches MediaItemModels with presigned URLs, tags, and pictures."""
        if not items:
            return []
        if len(items) == 1:
            return [await self.hydrate_media_item(items[0], current_user)]

        item_ids = [m.id for m in items if m.id is not None]
        tags_by_id: dict[int, list[TagModel]] = {}
        if item_ids:
            tag_res = await self.db.execute(
                select(media_item_tags.c.media_item_id, Tag)
                .join(Tag, media_item_tags.c.tag_id == Tag.id)
                .where(media_item_tags.c.media_item_id.in_(item_ids))
            )
            for media_id, tag_row in tag_res.all():
                tags_by_id.setdefault(media_id, []).append(
                    TagModel.model_validate(tag_row)
                )

        user_ids = sorted({m.user_id for m in items if m.user_id})
        pictures_by_uid: dict[int, str | None] = {}
        if user_ids:
            user_res = await self.db.execute(
                select(User.id, User.picture).where(User.id.in_(user_ids))
            )
            for uid, pic in user_res.all():
                pictures_by_uid[uid] = pic

        responses = list(
            await asyncio.gather(
                *(self._create_gallery_response(m, current_user) for m in items)
            )
        )
        for item, response in zip(items, responses, strict=True):
            if item.id is not None:
                response.tags = tags_by_id.get(item.id, [])
            if item.user_id:
                response.user_picture = pictures_by_uid.get(item.user_id)
        return responses

    async def bulk_delete(
        self,
        bulk_delete_dto: BulkDeleteDto,
        current_user: UserModel,
    ) -> dict[str, int]:
        """Deletes multiple gallery items after authorizing the workspace access."""
        # 1. Authorize workspace access
        workspace = await self.workspace_auth.authorize_write(
            workspace_id=bulk_delete_dto.workspace_id,
            user=current_user,
        )
        is_admin = is_workspace_manager(current_user, workspace)

        deleted_count = 0
        for item in bulk_delete_dto.items:
            try:
                if item.type == "media_item":
                    media_item = await self.media_repo.get_by_id(item.id)
                    if not media_item:
                        continue

                    if media_item.workspace_id != bulk_delete_dto.workspace_id:
                        logger.warning(
                            f"Refusing to delete media_item {item.id} outside requested workspace bounds.",
                        )
                        continue

                    is_owner = media_item.user_id == current_user.id
                    if not is_admin and not is_owner:
                        logger.warning(
                            f"User {current_user.id} unauthorized to delete media {item.id}",
                        )
                        continue

                    await self.media_repo.soft_delete(
                        item.id,
                        deleted_by=current_user.id,
                    )
                    deleted_count += 1
                elif item.type == "source_asset":
                    asset = await self.source_asset_repo.get_by_id(item.id)
                    if not asset:
                        continue

                    if asset.workspace_id != bulk_delete_dto.workspace_id:
                        logger.warning(
                            f"Refusing to delete source_asset {item.id} outside requested workspace bounds.",
                        )
                        continue

                    is_owner = asset.user_id == current_user.id
                    if not is_admin and not is_owner:
                        logger.warning(
                            f"User {current_user.id} unauthorized to delete asset {item.id}",
                        )
                        continue

                    await self.source_asset_repo.soft_delete(
                        item.id,
                        deleted_by=current_user.id,
                    )
                    deleted_count += 1
            except Exception as e:
                logger.error(f"Error deleting {item.type} {item.id}: {e}")

        return {"deleted_count": deleted_count}

    async def restore_item(
        self,
        item_id: int,
        item_type: str,
        current_user: UserModel,
    ) -> bool:
        """Restores a soft-deleted item (media_item or source_asset) after authorizing roles."""
        is_admin = UserRoleEnum.ADMIN in (current_user.roles or [])
        if not is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can restore items.",
            )

        if item_type == "media_item":
            item = await self.media_repo.get_by_id(
                item_id, include_deleted=True
            )
            repo = self.media_repo
        elif item_type == "source_asset":
            item = await self.source_asset_repo.get_by_id(
                item_id, include_deleted=True
            )
            repo = self.source_asset_repo
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid item_type: {item_type}",
            )

        if not item:
            raise HTTPException(
                status_code=404,
                detail=f"{item_type} with ID {item_id} not found",
            )

        await self.workspace_auth.authorize_write(
            workspace_id=item.workspace_id,
            user=current_user,
        )
        result = await repo.restore(item_id)
        if not result:
            raise HTTPException(
                status_code=404,
                detail=f"{item_type} with ID {item_id} not found",
            )

        return True

    async def bulk_download(
        self,
        bulk_download_dto: BulkDownloadDto,
        current_user: UserModel,
    ) -> StreamingResponse:
        """Creates a ZIP archive of the selected media items and streams it to the client."""
        # 1. Authorize workspace access
        await self.workspace_auth.authorize(
            workspace_id=bulk_download_dto.workspace_id,
            user=current_user,
        )

        # Create a temporary file to hold the ZIP archive to avoid OOM
        temp_file = tempfile.TemporaryFile()
        downloads_log = []

        try:
            with zipfile.ZipFile(
                temp_file,
                "w",
                zipfile.ZIP_DEFLATED,
                True,
            ) as zip_file:
                for item in bulk_download_dto.items:
                    try:
                        gcs_uri = None
                        filename = None

                        if item.type == "media_item":
                            media_item = await self.media_repo.get_by_id(
                                item.id
                            )
                            if not media_item:
                                continue

                            # Authorize workspace access for this item
                            await self.workspace_auth.authorize(
                                workspace_id=media_item.workspace_id,
                                user=current_user,
                            )
                            if media_item.gcs_uris:
                                gcs_uri = media_item.gcs_uris[0]
                                mime_type = media_item.mime_type

                                # Use mimetypes library for guessing extension
                                ext = "bin"
                                if mime_type:
                                    ext = (
                                        mimetypes.guess_extension(
                                            str(mime_type)
                                        )
                                        or "bin"
                                    )
                                    if ext.startswith("."):
                                        ext = ext[1:]
                                elif "." in gcs_uri:
                                    ext = gcs_uri.split(".")[-1]

                                filename = f"media_{item.id}.{ext}"
                        elif item.type == "source_asset":
                            asset = await self.source_asset_repo.get_by_id(
                                item.id
                            )
                            if not asset:
                                continue

                            # Authorize workspace access for this asset
                            await self.workspace_auth.authorize(
                                workspace_id=asset.workspace_id,
                                user=current_user,
                            )
                            if asset.gcs_uri:
                                gcs_uri = asset.gcs_uri
                                ext = (
                                    gcs_uri.split(".")[-1]
                                    if "." in gcs_uri
                                    else "bin"
                                )
                                filename = f"asset_{item.id}.{ext}"

                        if gcs_uri and filename:
                            try:
                                # Stream from GCS directly into ZipFile.open() to avoid OOM
                                def stream_to_zip():
                                    with zip_file.open(filename, "w") as zf:
                                        for (
                                            chunk
                                        ) in self.gcs_service.download_stream_from_gcs(
                                            gcs_uri,
                                        ):
                                            zf.write(chunk)

                                await asyncio.to_thread(stream_to_zip)
                                downloads_log.append(f"- Success: {filename}")
                            except Exception as e:
                                downloads_log.append(
                                    f"- Failed: {filename} ({e})"
                                )
                                logger.error(
                                    f"Error streaming {item.type} {item.id} to ZIP: {e}",
                                )
                    except Exception as e:
                        logger.error(
                            f"Error processing {item.type} {item.id}: {e}"
                        )

                # Add failure / success manifest README
                if downloads_log:
                    manifest_content = (
                        "Bulk Download Manifest\n======================\n\n"
                        + "\n".join(downloads_log)
                    )
                    zip_file.writestr("manifest.txt", manifest_content)

            # Seek to beginning for streaming
            temp_file.seek(0)

            async def iter_file():
                try:
                    while True:
                        # Use asyncio.to_thread to read from disk without blocking the event loop
                        chunk = await asyncio.to_thread(temp_file.read, 8192)
                        if not chunk:
                            break
                        yield chunk
                finally:
                    temp_file.close()  # Delete TemporaryFile

            return StreamingResponse(
                iter_file(),
                media_type="application/zip",
                headers={
                    "Content-Disposition": f"attachment; filename=workspace_{bulk_download_dto.workspace_id}_bulk_download.zip",
                },
            )

        except Exception as e:
            temp_file.close()
            raise e

    async def _authorize_move_source(
        self,
        src_ws_id: int,
        tgt_ws_id: int,
        entity: Folder | MediaItemModel | SourceAssetModel,
        item_type: str,
        user: UserModel,
    ) -> None:
        src_ws = await self.workspace_auth.authorize_write(
            workspace_id=src_ws_id, user=user
        )
        if (
            src_ws_id != tgt_ws_id
            and src_ws.scope == WorkspaceScopeEnum.PERSONAL
        ):
            raise HTTPException(
                400,
                detail="Use Promote to share items from My Workspace.",
            )
        if item_type == "folder":
            assert isinstance(entity, Folder)
            await FolderService(
                folder_repo=self.folder_repo
            ).ensure_can_manage_folder(entity, user, src_ws, check_subtree=True)
            return
        if is_workspace_manager(user, src_ws):
            return
        if entity.user_id != user.id:
            raise HTTPException(403, detail=ITEMS_NOT_OWNED_DETAIL)

    async def bulk_copy(
        self,
        bulk_copy_dto: BulkCopyDto,
        current_user: UserModel,
    ) -> dict:
        """Copies multiple gallery items to a target workspace."""
        # 1. Authorize target workspace write access
        await self.workspace_auth.authorize_write(
            workspace_id=bulk_copy_dto.target_workspace_id,
            user=current_user,
        )

        folder_ids = [
            it.id for it in bulk_copy_dto.items if it.type == "folder"
        ]
        folder_map = {}
        if folder_ids:
            folders = await self.folder_repo.get_folders_by_ids(folder_ids)
            folder_map = {f.id: f for f in folders}

        if folder_ids and bulk_copy_dto.conflict_strategy is None:
            existing_map = await self.folder_repo.get_existing_folders_map(
                workspace_id=bulk_copy_dto.target_workspace_id,
                parent_id=None,
            )
            conflicts = []
            for f_id in folder_ids:
                f = folder_map.get(f_id)
                if f:
                    key = f.name.strip().lower()
                    if key in existing_map:
                        conflicts.append(
                            {
                                "folder_id": f.id,
                                "folder_name": f.name,
                                "target_folder_id": existing_map[key].id,
                            }
                        )
            if conflicts:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "FOLDER_COLLISION",
                        "conflicts": conflicts,
                    },
                )

        copied_count = 0
        for item in bulk_copy_dto.items:
            try:
                async with self.db.begin_nested():
                    if item.type == "media_item":
                        media_item = await self.media_repo.get_by_id(item.id)
                        if not media_item:
                            continue

                        # Authorize source workspace access (where the item is currently)
                        await self.workspace_auth.authorize(
                            workspace_id=media_item.workspace_id,
                            user=current_user,
                        )

                        # Create a clean copy excluding identity & stack/promotion lineage
                        new_item_data = media_item.model_dump(
                            exclude=set(COPIED_MEDIA_EXCLUDE_FIELDS),
                        )
                        new_item_data["workspace_id"] = (
                            bulk_copy_dto.target_workspace_id
                        )
                        new_item_data["revision_number"] = 1

                        # Ensure user_id and user_email are set to the current user copying
                        new_item_data["user_id"] = current_user.id
                        new_item_data["user_email"] = current_user.email

                        if (
                            media_item.workspace_id
                            != bulk_copy_dto.target_workspace_id
                        ):
                            await sanitize_copied_media_kwargs(
                                self.db,
                                new_item_data,
                                bulk_copy_dto.target_workspace_id,
                            )

                        new_item = await self.media_repo.create(new_item_data)
                        if (
                            media_item.workspace_id
                            == bulk_copy_dto.target_workspace_id
                            and new_item
                            and new_item.id
                        ):
                            existing_tags = (
                                await self.tags_repo.get_tags_for_media_item(
                                    item.id
                                )
                            )
                            for t in existing_tags:
                                await self.tags_repo.assign_tag_to_media_item(
                                    new_item.id, t.id
                                )
                        copied_count += 1

                    elif item.type == "source_asset":
                        asset = await self.source_asset_repo.get_by_id(item.id)
                        if not asset:
                            continue

                        # Authorize source workspace access
                        await self.workspace_auth.authorize(
                            workspace_id=asset.workspace_id,
                            user=current_user,
                        )

                        # Create a clean SourceAsset copy excluding promotion lineage
                        new_asset_data = asset.model_dump(
                            exclude=set(COPIED_ASSET_EXCLUDE_FIELDS),
                        )
                        new_asset_data["workspace_id"] = (
                            bulk_copy_dto.target_workspace_id
                        )
                        new_asset_data["scope"] = AssetScopeEnum.PRIVATE.value

                        # Ensure user_id is set to the current user copying
                        new_asset_data["user_id"] = current_user.id

                        new_asset = await self.source_asset_repo.create(
                            new_asset_data
                        )
                        if (
                            asset.workspace_id
                            == bulk_copy_dto.target_workspace_id
                            and new_asset
                            and new_asset.id
                        ):
                            existing_tags = (
                                await self.tags_repo.get_tags_for_source_asset(
                                    item.id
                                )
                            )
                            for t in existing_tags:
                                await self.tags_repo.assign_tag_to_source_asset(
                                    new_asset.id, t.id
                                )
                        copied_count += 1

                    elif item.type == "folder":
                        folder = folder_map.get(item.id)
                        if not folder:
                            continue

                        # Authorize source workspace access
                        await self.workspace_auth.authorize(
                            workspace_id=folder.workspace_id,
                            user=current_user,
                        )

                        copy_results = await self.folder_repo.copy_folder_to_workspace(
                            folder_id=folder.id,
                            target_workspace_id=bulk_copy_dto.target_workspace_id,
                            user_id=current_user.id,
                            user_email=current_user.email,
                            conflict_strategy=bulk_copy_dto.conflict_strategy
                            or ConflictStrategyEnum.KEEP_BOTH,
                            commit=False,
                        )
                        copied_count += (
                            copy_results.get("folders_copied", 0)
                            + copy_results.get("media_copied", 0)
                            + copy_results.get("assets_copied", 0)
                        )

            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"Error copying {item.type} {item.id}: {e}")

        await self.db.commit()
        return {"copied_count": copied_count}

    async def bulk_move(
        self,
        bulk_move_dto: BulkMoveDto,
        current_user: UserModel,
    ) -> dict:
        """Moves multiple gallery items to a target workspace."""
        # 1. Authorize target workspace write access
        await self.workspace_auth.authorize_write(
            workspace_id=bulk_move_dto.target_workspace_id,
            user=current_user,
        )

        folder_ids = [
            it.id for it in bulk_move_dto.items if it.type == "folder"
        ]
        folder_map = {}
        if folder_ids:
            folders = await self.folder_repo.get_folders_by_ids(folder_ids)
            folder_map = {f.id: f for f in folders}
            for f in folders:
                await self._authorize_move_source(
                    f.workspace_id,
                    bulk_move_dto.target_workspace_id,
                    f,
                    "folder",
                    current_user,
                )

        if folder_ids and bulk_move_dto.conflict_strategy is None:
            existing_map = await self.folder_repo.get_existing_folders_map(
                workspace_id=bulk_move_dto.target_workspace_id,
                parent_id=None,
            )
            conflicts = []
            for f_id in folder_ids:
                f = folder_map.get(f_id)
                if f and f.workspace_id != bulk_move_dto.target_workspace_id:
                    key = f.name.strip().lower()
                    if key in existing_map:
                        conflicts.append(
                            {
                                "folder_id": f.id,
                                "folder_name": f.name,
                                "target_folder_id": existing_map[key].id,
                            }
                        )
            if conflicts:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "FOLDER_COLLISION",
                        "conflicts": conflicts,
                    },
                )

        moved_count = 0
        for item in bulk_move_dto.items:
            try:
                async with self.db.begin_nested():
                    if item.type == "media_item":
                        media_item = await self.media_repo.get_by_id(item.id)
                        if not media_item:
                            continue

                        await self._authorize_move_source(
                            media_item.workspace_id,
                            bulk_move_dto.target_workspace_id,
                            media_item,
                            "media_item",
                            current_user,
                        )

                        if (
                            media_item.workspace_id
                            != bulk_move_dto.target_workspace_id
                        ):
                            await self.tags_repo.clear_tags_for_media_item(
                                item.id
                            )

                        root_id = media_item.revision_root_id or media_item.id
                        is_same_ws = (
                            media_item.workspace_id
                            == bulk_move_dto.target_workspace_id
                        )
                        target_where = (
                            (
                                MediaItem.workspace_id
                                == media_item.workspace_id,
                                MediaItem.deleted_at.is_(None),
                                stack_root_expr(MediaItem) == root_id,
                            )
                            if is_same_ws
                            else (MediaItem.id == item.id,)
                        )
                        update_values: dict[str, int | None] = {
                            "workspace_id": bulk_move_dto.target_workspace_id,
                            "folder_id": None,
                        }
                        if not is_same_ws:
                            update_values["batch_id"] = None
                        stmt = (
                            update(MediaItem)
                            .where(*target_where)
                            .values(**update_values)
                        )
                        await self.db.execute(stmt)
                        await self.db.flush()
                        moved_count += 1

                    elif item.type == "source_asset":
                        asset = await self.source_asset_repo.get_by_id(item.id)
                        if not asset:
                            continue

                        await self._authorize_move_source(
                            asset.workspace_id,
                            bulk_move_dto.target_workspace_id,
                            asset,
                            "source_asset",
                            current_user,
                        )

                        if (
                            asset.workspace_id
                            != bulk_move_dto.target_workspace_id
                        ):
                            await self.tags_repo.clear_tags_for_source_asset(
                                item.id
                            )

                        stmt = (
                            update(SourceAsset)
                            .where(SourceAsset.id == item.id)
                            .values(
                                workspace_id=bulk_move_dto.target_workspace_id,
                                folder_id=None,
                            )
                        )
                        await self.db.execute(stmt)
                        await self.db.flush()
                        moved_count += 1

                    elif item.type == "folder":
                        folder = folder_map.get(item.id)
                        if not folder:
                            continue

                        await self._authorize_move_source(
                            folder.workspace_id,
                            bulk_move_dto.target_workspace_id,
                            folder,
                            "folder",
                            current_user,
                        )

                        if (
                            folder.workspace_id
                            == bulk_move_dto.target_workspace_id
                        ):
                            continue

                        move_results = await self.folder_repo.move_folder_to_workspace(
                            folder_id=folder.id,
                            target_workspace_id=bulk_move_dto.target_workspace_id,
                            user_id=current_user.id,
                            conflict_strategy=bulk_move_dto.conflict_strategy
                            or ConflictStrategyEnum.KEEP_BOTH,
                            commit=False,
                        )
                        moved_count += (
                            move_results.get("folders_moved", 0)
                            + move_results.get("media_moved", 0)
                            + move_results.get("assets_moved", 0)
                        )

            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"Error moving {item.type} {item.id}: {e}")

        await self.db.commit()
        return {"moved_count": moved_count}

    bulk_move_items = bulk_move
