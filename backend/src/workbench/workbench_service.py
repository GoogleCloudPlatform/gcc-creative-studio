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
"""Service for workbench project and timeline management."""

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from fastapi import Depends, HTTPException, status
from google.cloud import storage
from google.cloud.logging import Client as LoggerClient
from google.cloud.logging.handlers import CloudLoggingHandler
from sqlalchemy import select

from src.auth.iam_signer_credentials_service import IamSignerCredentials
from src.common.base_dto import (
    GenerationModelEnum,
    MimeTypeEnum,
    AspectRatioEnum,
)
from src.common.media_utils import (
    VIDEO_THUMBNAIL_EXT,
    VIDEO_THUMBNAIL_MIME_TYPE,
    generate_thumbnail,
)
from src.common.schema.media_item_model import (
    AssetRoleEnum,
    JobStatusEnum,
    MediaItemModel,
    SourceAssetLink,
    SourceMediaItemLink,
)
from src.common.storage_service import GcsService, parse_gcs_uri_for_bucket
from src.folders.agent_output_folder import resolve_agent_output_folder_id
from src.galleries.dto.gallery_response_dto import MediaItemResponse
from src.images.repository.media_item_repository import MediaRepository
from src.lineage.lineage_service import record_lineage_safely
from src.lineage.schema.item_lineage_model import LineageItemTypeEnum
from src.projects.schema.project_model import Storyboard
from src.source_assets.repository.source_asset_repository import (
    SourceAssetRepository,
)
from src.users.user_model import UserModel
from src.workspaces.generation_workspace import (
    ensure_can_reference_inputs,
    resolve_generation_context,
)
from src.workbench.dto.workbench_dto import (
    TimelineCreate,
    TimelineRequest,
    TimelineResponse,
    TimelineUpdate,
    VideoTimeline,
)
from src.workbench.ffmpeg_service import FFmpegService
from src.workbench.repository.timeline_repository import TimelineRepository

logger = logging.getLogger(__name__)


def _process_timeline_in_background(
    media_item_id: int,
    timeline_id: int,
):
    from src.database import WorkerDatabase

    worker_logger = logging.getLogger(f"timeline_worker.{media_item_id}")
    worker_logger.setLevel(logging.INFO)

    try:
        if worker_logger.hasHandlers():
            worker_logger.handlers.clear()

        if os.getenv("ENVIRONMENT") == "production":
            log_client = LoggerClient()
            handler = CloudLoggingHandler(
                log_client,
                name=f"timeline_worker.{media_item_id}",
            )
            worker_logger.addHandler(handler)
        else:
            handler = logging.StreamHandler(sys.stdout)
            formatter = logging.Formatter(
                "%(asctime)s - [TIMELINE_WORKER] - %(levelname)s - %(message)s",
            )
            handler.setFormatter(formatter)
            worker_logger.addHandler(handler)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def _async_worker():
            async with WorkerDatabase() as db_factory:
                async with db_factory() as db:
                    from src.workbench.repository.timeline_repository import (
                        TimelineRepository,
                    )
                    from src.workbench.workbench_service import WorkbenchService
                    from src.source_assets.repository.source_asset_repository import (
                        SourceAssetRepository,
                    )
                    from src.auth.iam_signer_credentials_service import (
                        IamSignerCredentials,
                    )

                    timeline_repo = TimelineRepository(db)
                    media_repo = MediaRepository(db)
                    source_asset_repo = SourceAssetRepository(db)
                    gcs_service = GcsService()
                    ffmpeg_service = FFmpegService()

                    service = WorkbenchService(
                        gcs_service=gcs_service,
                        timeline_repo=timeline_repo,
                        media_repo=media_repo,
                        source_asset_repo=source_asset_repo,
                        iam_signer_credentials=IamSignerCredentials(),
                        ffmpeg_service=ffmpeg_service,
                    )

                    try:
                        timeline = await timeline_repo.get_by_id_with_details(
                            timeline_id
                        )
                        if not timeline:
                            worker_logger.error("Timeline not found")
                            await media_repo.update(
                                media_item_id,
                                {
                                    "status": JobStatusEnum.FAILED,
                                    "error_message": "Timeline not found",
                                },
                            )
                            return

                        # Enrich timeline to get presigned URLs
                        await service._enrich_timeline(timeline)

                        output_path, temp_dir = await service._stitch_timeline(
                            timeline
                        )

                        # Bound before the try: an upload failure must not
                        # turn into UnboundLocalError in the ``finally``.
                        thumbnail_path = None
                        try:
                            final_gcs_uri = await asyncio.to_thread(
                                gcs_service.upload_file_to_gcs,
                                local_path=output_path,
                                destination_blob_name=f"videos/{media_item_id}.mp4",
                                mime_type="video/mp4",
                            )

                            thumbnail_path = await asyncio.to_thread(
                                generate_thumbnail, output_path
                            )
                            thumbnail_gcs_uri = None
                            if thumbnail_path:
                                thumbnail_gcs_uri = await asyncio.to_thread(
                                    gcs_service.upload_file_to_gcs,
                                    local_path=thumbnail_path,
                                    destination_blob_name=f"thumbnails/{media_item_id}{VIDEO_THUMBNAIL_EXT}",
                                    mime_type=VIDEO_THUMBNAIL_MIME_TYPE,
                                )

                            update_data = {
                                "gcs_uris": (
                                    [final_gcs_uri] if final_gcs_uri else []
                                ),
                                "status": JobStatusEnum.COMPLETED,
                            }
                            if thumbnail_gcs_uri:
                                update_data["thumbnail_uris"] = [
                                    thumbnail_gcs_uri
                                ]
                            await media_repo.update(media_item_id, update_data)
                        finally:
                            if os.path.exists(temp_dir):
                                shutil.rmtree(temp_dir)
                            if thumbnail_path and os.path.exists(thumbnail_path):  # type: ignore
                                os.remove(thumbnail_path)
                    except Exception as e:
                        worker_logger.error(
                            f"Error rendering timeline: {e}", exc_info=True
                        )
                        await media_repo.update(
                            media_item_id,
                            {
                                "status": JobStatusEnum.FAILED,
                                "error_message": f"Render failed: {str(e)}",
                            },
                        )

        loop.run_until_complete(_async_worker())
        loop.close()

    except Exception as e:
        worker_logger.error(
            "Timeline generation task failed.",
            extra={"json_fields": {"media_id": media_item_id, "error": str(e)}},
            exc_info=True,
        )


def _collect_clip_refs(
    timeline: TimelineCreate | TimelineUpdate | TimelineResponse,
) -> tuple[
    list[SourceAssetLink], list[SourceMediaItemLink], list[int], list[int]
]:
    """Collects link records and referenced IDs from timeline clips."""
    source_assets: list[SourceAssetLink] = []
    source_media_items: list[SourceMediaItemLink] = []
    media_ids: list[int] = []
    asset_ids: list[int] = []

    def _record(ref, *, link: bool) -> None:
        if not ref:
            return
        ref_id = int(ref.id) if str(ref.id).isdigit() else 0
        if ref.type == "source_asset":
            if link:
                source_assets.append(
                    SourceAssetLink(
                        asset_id=ref_id, role=AssetRoleEnum.CONCATENATION_SOURCE
                    )
                )
            if ref_id:
                asset_ids.append(ref_id)
        elif ref.type == "media_item":
            if link:
                source_media_items.append(
                    SourceMediaItemLink(
                        media_item_id=ref_id,
                        media_index=0,
                        role=AssetRoleEnum.CONCATENATION_SOURCE,
                    )
                )
            if ref_id:
                media_ids.append(ref_id)

    for clip in timeline.video_clips:
        _record(clip.asset_ref, link=True)
        _record(clip.first_frame_asset_ref, link=False)
        _record(clip.last_frame_asset_ref, link=False)
    for clip in timeline.audio_clips:
        _record(clip.asset_ref, link=True)

    return source_assets, source_media_items, media_ids, asset_ids


class WorkbenchService:
    def __init__(
        self,
        gcs_service: GcsService = Depends(),
        timeline_repo: TimelineRepository = Depends(),
        media_repo: MediaRepository = Depends(),
        source_asset_repo: SourceAssetRepository = Depends(),
        iam_signer_credentials: IamSignerCredentials = Depends(),
        ffmpeg_service: FFmpegService = Depends(),
    ):
        self.gcs_service = gcs_service
        self.timeline_repo = timeline_repo
        self.media_repo = media_repo
        self.source_asset_repo = source_asset_repo
        self.iam_signer_credentials = iam_signer_credentials
        self.ffmpeg_service = ffmpeg_service
        self.storage_client = storage.Client()

    async def _enrich_timeline(self, timeline: TimelineResponse):
        """Enriches a timeline with presigned URLs for video and audio clips."""
        for clip in timeline.video_clips:
            if clip.asset_ref:
                gcs_uri = None
                thumb_gcs_uri = None
                if clip.asset_ref.type == "media_item":
                    media_item_id = (
                        int(clip.asset_ref.id)
                        if str(clip.asset_ref.id).isdigit()
                        else None
                    )
                    if media_item_id:
                        media_item = await self.media_repo.get_by_id(
                            media_item_id
                        )
                        if media_item and media_item.gcs_uris:
                            gcs_uri = media_item.gcs_uris[0]
                            if media_item.thumbnail_uris:
                                thumb_gcs_uri = media_item.thumbnail_uris[0]
                elif clip.asset_ref.type == "source_asset":
                    source_asset_id = (
                        int(clip.asset_ref.id)
                        if str(clip.asset_ref.id).isdigit()
                        else None
                    )
                    if source_asset_id:
                        source_asset = await self.source_asset_repo.get_by_id(
                            source_asset_id
                        )
                        if source_asset and source_asset.gcs_uri:
                            gcs_uri = source_asset.gcs_uri
                            thumb_gcs_uri = source_asset.thumbnail_gcs_uri

                if gcs_uri:
                    presigned_url = await asyncio.to_thread(
                        self.iam_signer_credentials.generate_presigned_url,
                        gcs_uri,
                    )
                    clip.presigned_url = presigned_url
                if thumb_gcs_uri:
                    presigned_thumb_url = await asyncio.to_thread(
                        self.iam_signer_credentials.generate_presigned_url,
                        thumb_gcs_uri,
                    )
                    clip.presigned_thumbnail_url = presigned_thumb_url

        for clip in timeline.audio_clips:
            if clip.asset_ref:
                gcs_uri = None
                if clip.asset_ref.type == "media_item":
                    media_item_id = (
                        int(clip.asset_ref.id)
                        if str(clip.asset_ref.id).isdigit()
                        else None
                    )
                    if media_item_id:
                        media_item = await self.media_repo.get_by_id(
                            media_item_id
                        )
                        if media_item and media_item.gcs_uris:
                            gcs_uri = media_item.gcs_uris[0]
                elif clip.asset_ref.type == "source_asset":
                    source_asset_id = (
                        int(clip.asset_ref.id)
                        if str(clip.asset_ref.id).isdigit()
                        else None
                    )
                    if source_asset_id:
                        source_asset = await self.source_asset_repo.get_by_id(
                            source_asset_id
                        )
                        if source_asset and source_asset.gcs_uri:
                            gcs_uri = source_asset.gcs_uri

                if gcs_uri:
                    presigned_url = await asyncio.to_thread(
                        self.iam_signer_credentials.generate_presigned_url,
                        gcs_uri,
                    )
                    clip.presigned_url = presigned_url

    async def enrich_timeline(self, timeline: TimelineResponse) -> None:
        """Public wrapper to inject presigned clip URLs after authorization."""
        await self._enrich_timeline(timeline)

    async def _ensure_storyboard_in_workspace(
        self, sb_id_raw: int | str | None, ws_id_raw: int | str | None
    ) -> None:
        if sb_id_raw is None:
            return
        try:
            sb_id = int(sb_id_raw)
            ws_id = int(ws_id_raw or 0)
            if sb_id <= 0 or ws_id <= 0:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise HTTPException(
                422, detail="Invalid storyboard_id or workspace_id."
            ) from exc
        res = await self.timeline_repo.db.execute(
            select(Storyboard.workspace_id).where(Storyboard.id == sb_id)
        )
        sb_ws_id = res.scalar_one_or_none()
        if sb_ws_id is None:
            raise HTTPException(404, detail=f"Storyboard {sb_id} not found.")
        if int(sb_ws_id) != ws_id:
            raise HTTPException(
                403, detail="Storyboard belongs to a different workspace."
            )

    async def create_timeline(
        self,
        timeline_create: TimelineCreate,
        reuse_for_storyboard: bool = False,
        *,
        current_user: UserModel,
    ) -> TimelineResponse:
        """Creates a timeline.

        With ``reuse_for_storyboard`` (the agent's path) a storyboard that
        already has a timeline gets that timeline replaced in place instead
        of a second record: Izumi re-creates the timeline on every stitch, and
        the Workbench follows ``storyboard.timeline_id``, which would otherwise
        keep pointing at the first, stale cut.
        """
        _, _, media_ids, asset_ids = _collect_clip_refs(timeline_create)
        await ensure_can_reference_inputs(
            self.media_repo.db,
            current_user,
            media_item_ids=media_ids,
            source_asset_ids=asset_ids,
        )

        storyboard_id = timeline_create.storyboard_id
        await self._ensure_storyboard_in_workspace(
            storyboard_id, timeline_create.workspace_id
        )
        if reuse_for_storyboard and storyboard_id is not None:
            try:
                existing = await self.timeline_repo.find_by_storyboard(
                    int(storyboard_id)
                )
            except (ValueError, TypeError):
                existing = []
            existing = [
                t
                for t in existing
                if str(t.workspace_id) == str(timeline_create.workspace_id)
            ]
            if existing:
                # The repo returns ``VideoTimeline`` DTOs: the id is
                # ``timeline_id`` (a str or int), not ``id``.
                def _tid(t: TimelineResponse) -> int:
                    try:
                        return int(t.timeline_id) if t.timeline_id else 0
                    except (ValueError, TypeError):
                        return 0

                target_id = max(_tid(t) for t in existing)
                updated = None
                if target_id:
                    updated = await self.timeline_repo.update_timeline(
                        target_id, timeline_create
                    )
                if updated:
                    logger.info(
                        "Timeline %s replaced in place for storyboard %s",
                        target_id,
                        storyboard_id,
                    )
                    await self._enrich_timeline(updated)
                    return updated
        timeline = await self.timeline_repo.create_timeline(timeline_create)
        await self._enrich_timeline(timeline)
        return timeline

    async def get_timeline(
        self, timeline_id: int, *, enrich: bool = True
    ) -> TimelineResponse | None:
        timeline = await self.timeline_repo.get_by_id_with_details(timeline_id)
        if timeline and enrich:
            await self._enrich_timeline(timeline)
        return timeline

    async def list_timelines(
        self, storyboard_id: int, *, enrich: bool = True
    ) -> list[TimelineResponse]:
        timelines = await self.timeline_repo.find_by_storyboard(storyboard_id)
        if enrich:
            for t in timelines:
                await self._enrich_timeline(t)
        return timelines

    async def update_timeline(
        self,
        timeline_id: int,
        timeline_update: TimelineUpdate,
        *,
        current_user: UserModel,
    ) -> TimelineResponse | None:
        _, _, media_ids, asset_ids = _collect_clip_refs(timeline_update)
        await ensure_can_reference_inputs(
            self.media_repo.db,
            current_user,
            media_item_ids=media_ids,
            source_asset_ids=asset_ids,
        )
        await self._ensure_storyboard_in_workspace(
            timeline_update.storyboard_id,
            timeline_update.workspace_id,
        )
        timeline = await self.timeline_repo.update_timeline(
            timeline_id, timeline_update
        )
        if timeline:
            await self._enrich_timeline(timeline)
        return timeline

    async def delete_timeline(self, timeline_id: int) -> bool:
        return await self.timeline_repo.delete_timeline(timeline_id)

    async def render_timeline_by_id(
        self,
        timeline_id: int,
        user: UserModel,
        executor: ThreadPoolExecutor,
        *,
        timeline: TimelineResponse | None = None,
    ) -> MediaItemResponse | None:
        timeline = timeline or await self.get_timeline(
            timeline_id, enrich=False
        )
        if not timeline:
            return None

        source_assets, source_media_items, auth_media_ids, auth_asset_ids = (
            _collect_clip_refs(timeline)
        )
        await ensure_can_reference_inputs(
            self.media_repo.db,
            user,
            media_item_ids=auth_media_ids,
            source_asset_ids=auth_asset_ids,
        )

        # TODO: change this to a proper way of figuring the ratio
        timeline_aspect_ratio = AspectRatioEnum.RATIO_16_9
        first_video_clip = next(
            (clip for clip in timeline.video_clips if clip.asset_ref), None
        )
        if first_video_clip and first_video_clip.asset_ref:
            ref = first_video_clip.asset_ref
            item_id = int(ref.id) if str(ref.id).isdigit() else None
            if item_id:
                if ref.type == "media_item":
                    media_item = await self.media_repo.get_by_id(item_id)
                    if media_item and media_item.aspect_ratio:
                        timeline_aspect_ratio = media_item.aspect_ratio
                elif ref.type == "source_asset":
                    source_asset = await self.source_asset_repo.get_by_id(
                        item_id
                    )
                    if source_asset and source_asset.aspect_ratio:
                        timeline_aspect_ratio = source_asset.aspect_ratio

        raw_ws_id = str(timeline.workspace_id or "").strip()
        if not raw_ws_id.isdigit() or int(raw_ws_id) <= 0:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="A valid positive integer workspace_id is required.",
            )
        ws_id = int(raw_ws_id)

        ctx = await resolve_generation_context(
            self.media_repo.db,
            ws_id,
            user,
            agent_folder_resolver=resolve_agent_output_folder_id,
        )
        new_media_item = MediaItemModel(
            prompt=f"Render of timeline {timeline_id}",
            mime_type=MimeTypeEnum.VIDEO_MP4,
            status=JobStatusEnum.PROCESSING,
            user_id=user.id,
            user_email=user.email,
            workspace_id=ctx.output_workspace_id,
            folder_id=ctx.resolved_folder_id,
            model=GenerationModelEnum.WORKBENCH_RENDER,
            aspect_ratio=timeline_aspect_ratio,
            gcs_uris=[],
            num_media=1,
            source_assets=source_assets,
            source_media_items=source_media_items,
        )
        db_item = await self.media_repo.create(new_media_item)
        await record_lineage_safely(
            getattr(self.media_repo, "db", None),
            workspace_id=ctx.output_workspace_id,
            child_type=LineageItemTypeEnum.MEDIA_ITEM,
            child_id=db_item.id,
            child_mime_type=MimeTypeEnum.VIDEO_MP4,
            source_assets=source_assets,
            source_media_items=source_media_items,
        )

        executor.submit(
            _process_timeline_in_background,
            db_item.id,
            timeline_id,
        )

        return MediaItemResponse.model_validate(db_item)

    async def render_timeline(
        self, request: TimelineRequest
    ) -> tuple[str, str]:
        """Legacy render method for backwards compatibility."""
        if not request.clips:
            raise ValueError("No clips provided")

        temp_dir = tempfile.mkdtemp(prefix="workbench_render_")
        try:
            video_clips = sorted(
                [c for c in request.clips if c.type == "video"],
                key=lambda x: x.start_time,
            )
            audio_clips = sorted(
                [c for c in request.clips if c.type == "audio"],
                key=lambda x: x.start_time,
            )
            if not video_clips:
                raise ValueError("No video clips found in timeline.")

            url_to_local_path = {}
            all_unique_urls = set(c.url for c in request.clips)
            unique_urls_list = list(all_unique_urls)
            url_to_input_idx = {
                url: i for i, url in enumerate(unique_urls_list)
            }

            for i, url in enumerate(unique_urls_list):
                ext = ".mp4"
                filename = f"asset_{i}{ext}"
                local_path = os.path.join(temp_dir, filename)
                await self._download_asset(url, local_path)
                url_to_local_path[url] = local_path

            output_path = os.path.join(temp_dir, "output.mp4")
            asset_info = {}
            for url in unique_urls_list:
                info = await self.ffmpeg_service.get_media_info(
                    url_to_local_path[url]
                )
                asset_info[url] = {
                    "has_video": any(
                        s["codec_type"] == "video" for s in info["streams"]
                    ),
                    "has_audio": any(
                        s["codec_type"] == "audio" for s in info["streams"]
                    ),
                }

            input_args = []
            for url in unique_urls_list:
                input_args.extend(["-i", url_to_local_path[url]])

            filter_chains = []
            concat_v_in = []
            concat_a_in = []

            for i, clip in enumerate(video_clips):
                input_idx = url_to_input_idx[clip.url]
                info = asset_info[clip.url]
                v_label = f"[v{i}_trim]"
                if info["has_video"] and not request.hide_video:
                    filter_chains.append(
                        f"[{input_idx}:v]trim=start={clip.offset}:duration={clip.duration},setpts=PTS-STARTPTS{v_label}"
                    )
                else:
                    filter_chains.append(
                        f"color=s=1280x720:d={clip.duration}{v_label}"
                    )
                concat_v_in.append(v_label)

                a_label = f"[a{i}_trim]"
                filter_chains.append(
                    f"anullsrc=channel_layout=stereo:sample_rate=44100,atrim=duration={clip.duration}{a_label}"
                )
                concat_a_in.append(a_label)

            v_main = "[v_main]"
            a_main_raw = "[a_main_raw]"
            concat_input_str = "".join(
                [f"{v}{a}" for v, a in zip(concat_v_in, concat_a_in)]
            )
            filter_chains.append(
                f"{concat_input_str}concat=n={len(video_clips)}:v=1:a=1{v_main}{a_main_raw}"
            )

            full_filter = ";".join(filter_chains)
            cmd = [
                "ffmpeg",
                "-y",
                *input_args,
                "-filter_complex",
                full_filter,
                "-map",
                v_main,
                "-map",
                a_main_raw,
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                "-shortest",
                output_path,
            ]
            process = await asyncio.to_thread(
                subprocess.run,
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if process.returncode != 0:
                raise RuntimeError(f"FFmpeg failed: {process.stderr.decode()}")

            return output_path, temp_dir
        except Exception as e:
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir)
            raise e

    async def _stitch_timeline(
        self, timeline: VideoTimeline
    ) -> tuple[str, str]:
        """Stitches a VideoTimeline object using FFmpeg and returns (output_path, temp_dir)."""
        return await self.ffmpeg_service.stitch_timeline(
            timeline, self._download_asset
        )

    async def _download_asset(self, url: str, dest: str):
        if not url:
            raise ValueError("Empty URL")
        if url.startswith("gs://"):
            await asyncio.to_thread(self._download_gcs_blob, url, dest)
        elif url.startswith("http"):
            await asyncio.to_thread(urllib.request.urlretrieve, url, dest)
        elif url.startswith("blob:"):
            raise ValueError("Cannot render local blob URLs.")
        else:
            raise ValueError(f"Unsupported URL scheme: {url}")

    def _download_gcs_blob(self, gcs_uri: str, dest: str):
        expected_bucket = self.gcs_service.bucket_name
        blob_name = parse_gcs_uri_for_bucket(gcs_uri, expected_bucket)
        if blob_name is None:
            raise ValueError("Invalid or disallowed GCS URI.")
        try:
            bucket = self.storage_client.bucket(expected_bucket)
            blob = bucket.blob(blob_name)
            blob.download_to_filename(dest)
        except Exception as e:
            logger.error(f"Failed to download GCS blob {gcs_uri}: {e}")
            raise e
