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
"""Tests for Workbench Service."""

import os
import shutil
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime

import pytest

from src.workbench.dto.workbench_dto import (
    AssetRef,
    AudioClip,
    AudioPlacement,
    Clip,
    TimelineRequest,
    TimelineResponse,
    Transition,
    TransitionType,
    Trim,
    VideoClip,
    VideoTimeline,
)
from src.workbench.ffmpeg_service import FFmpegService
from src.workbench.workbench_service import (
    WorkbenchService,
    _process_timeline_in_background,
)
from src.common.schema.media_item_model import (
    MediaItemModel,
    MimeTypeEnum,
    GenerationModelEnum,
    AspectRatioEnum,
    JobStatusEnum,
)


@pytest.fixture(name="service")
def fixture_service():
    with patch(
        "src.workbench.workbench_service.storage.Client"
    ) as mock_storage_client:
        mock_gcs_service = AsyncMock()
        mock_gcs_service.bucket_name = "test-bucket"
        mock_timeline_repo = AsyncMock()
        mock_media_repo = AsyncMock()
        mock_source_asset_repo = AsyncMock()
        mock_iam_credentials = MagicMock()
        mock_iam_credentials.generate_presigned_url.return_value = (
            "http://presigned.url"
        )

        mock_ffmpeg_service = FFmpegService()
        service = WorkbenchService(
            gcs_service=mock_gcs_service,
            timeline_repo=mock_timeline_repo,
            media_repo=mock_media_repo,
            source_asset_repo=mock_source_asset_repo,
            iam_signer_credentials=mock_iam_credentials,
            ffmpeg_service=mock_ffmpeg_service,
        )
        service.mock_gcs_service = mock_gcs_service
        service.mock_storage_client = mock_storage_client
        service.mock_source_asset_repo = mock_source_asset_repo
        service.mock_media_repo = mock_media_repo
        service.mock_timeline_repo = mock_timeline_repo
        return service


@pytest.mark.anyio
async def test_enrich_timeline(service):
    timeline = VideoTimeline(
        timeline_id=1,
        workspace_id="ws1",
        title="Enrich Test",
        video_clips=[
            VideoClip(asset_ref=AssetRef(id=10, type="media_item")),
            VideoClip(asset_ref=AssetRef(id=20, type="source_asset")),
        ],
        audio_clips=[
            AudioClip(
                start_at=AudioPlacement(video_clip_index=0, offset_seconds=0),
                asset_ref=AssetRef(id=30, type="media_item"),
            ),
            AudioClip(
                start_at=AudioPlacement(
                    video_clip_index=-1, offset_seconds=1.0
                ),
                asset_ref=AssetRef(id=40, type="source_asset"),
            ),
        ],
    )

    mock_media = MagicMock()
    mock_media.gcs_uris = ["gs://b/m.mp4"]
    mock_media.thumbnail_uris = ["gs://b/m_thumb.png"]
    service.mock_media_repo.get_by_id.return_value = mock_media

    mock_source = MagicMock()
    mock_source.gcs_uri = "gs://b/s.mp4"
    mock_source.thumbnail_gcs_uri = "gs://b/s_thumb.png"
    service.mock_source_asset_repo.get_by_id.return_value = mock_source

    await service._enrich_timeline(timeline)

    assert timeline.video_clips[0].presigned_url == "http://presigned.url"
    assert timeline.video_clips[1].presigned_url == "http://presigned.url"
    assert timeline.audio_clips[0].presigned_url == "http://presigned.url"
    assert timeline.audio_clips[1].presigned_url == "http://presigned.url"


@pytest.mark.anyio
async def test_create_get_list_update_delete_timeline(service):
    timeline = VideoTimeline(timeline_id=1, workspace_id="1", title="T")
    mock_user = MagicMock(id=1, email="user@test.com", roles=[])
    service.mock_timeline_repo.create_timeline.return_value = timeline
    service.mock_timeline_repo.get_by_id_with_details.return_value = timeline
    service.mock_timeline_repo.find_by_storyboard.return_value = [timeline]
    service.mock_timeline_repo.update_timeline.return_value = timeline
    service.mock_timeline_repo.delete_timeline.return_value = True

    c = await service.create_timeline(timeline, current_user=mock_user)
    assert c.title == "T"

    g = await service.get_timeline(1)
    assert g.title == "T"

    l = await service.list_timelines(1)
    assert len(l) == 1

    u = await service.update_timeline(1, timeline, current_user=mock_user)
    assert u.title == "T"

    d = await service.delete_timeline(1)
    assert d is True


@pytest.mark.anyio
async def test_create_timeline_reuse_replaces_newest_storyboard_cut(service):
    mock_user = MagicMock(id=1, email="user@test.com", roles=[])
    sb_res = MagicMock()
    sb_res.scalar_one_or_none.return_value = 1
    service.mock_timeline_repo.db.execute = AsyncMock(return_value=sb_res)

    older = VideoTimeline(
        timeline_id=9, storyboard_id=5, workspace_id="1", title="v1"
    )
    newer = VideoTimeline(
        timeline_id=10, storyboard_id=5, workspace_id="1", title="v1"
    )
    incoming = VideoTimeline(storyboard_id=5, workspace_id="1", title="Cut v2")
    replaced = VideoTimeline(
        timeline_id=10, storyboard_id=5, workspace_id="1", title="Cut v2"
    )
    service.mock_timeline_repo.find_by_storyboard.return_value = [older, newer]
    service.mock_timeline_repo.update_timeline.return_value = replaced

    res = await service.create_timeline(
        incoming, reuse_for_storyboard=True, current_user=mock_user
    )

    assert res.timeline_id == 10
    service.mock_timeline_repo.update_timeline.assert_awaited_once_with(
        10, incoming
    )
    service.mock_timeline_repo.create_timeline.assert_not_called()


@pytest.mark.anyio
async def test_create_timeline_reuse_falls_back_to_create(service):
    mock_user = MagicMock(id=1, email="user@test.com", roles=[])
    sb_res = MagicMock()
    sb_res.scalar_one_or_none.return_value = 1
    service.mock_timeline_repo.db.execute = AsyncMock(return_value=sb_res)

    incoming = VideoTimeline(storyboard_id=5, workspace_id="1", title="First")
    created = VideoTimeline(
        timeline_id=1, storyboard_id=5, workspace_id="1", title="First"
    )
    service.mock_timeline_repo.create_timeline.return_value = created

    # No cut yet for this storyboard.
    service.mock_timeline_repo.find_by_storyboard.return_value = []
    res = await service.create_timeline(
        incoming, reuse_for_storyboard=True, current_user=mock_user
    )
    assert res.timeline_id == 1
    service.mock_timeline_repo.update_timeline.assert_not_called()

    # An existing cut whose in-place update yields nothing.
    service.mock_timeline_repo.find_by_storyboard.return_value = [
        VideoTimeline(
            timeline_id=3, storyboard_id=5, workspace_id="1", title="old"
        )
    ]
    service.mock_timeline_repo.update_timeline.return_value = None
    res = await service.create_timeline(
        incoming, reuse_for_storyboard=True, current_user=mock_user
    )
    assert res.timeline_id == 1

    # A human request never looks for an existing cut.
    service.mock_timeline_repo.find_by_storyboard.reset_mock()
    await service.create_timeline(incoming, current_user=mock_user)
    service.mock_timeline_repo.find_by_storyboard.assert_not_called()

    # No storyboard on the payload: nothing to reuse.
    await service.create_timeline(
        VideoTimeline(workspace_id="1", title="loose"),
        reuse_for_storyboard=True,
        current_user=mock_user,
    )
    service.mock_timeline_repo.find_by_storyboard.assert_not_called()
    assert service.mock_timeline_repo.create_timeline.await_count == 4


@pytest.mark.anyio
async def test_render_timeline_by_id_not_found(service):
    service.get_timeline = AsyncMock(return_value=None)
    mock_user = MagicMock()
    res = await service.render_timeline_by_id(999, mock_user, None)
    assert res is None


@pytest.mark.anyio
async def test_render_timeline_by_id_success(service):
    mock_timeline = VideoTimeline(
        timeline_id=1,
        workspace_id="1",
        title="Test Timeline",
        video_clips=[],
        audio_clips=[],
    )
    service.get_timeline = AsyncMock(return_value=mock_timeline)

    mock_db_item = MediaItemModel(
        id=55,
        workspace_id=1,
        user_email="user@test.com",
        user_id=1,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        model=GenerationModelEnum.WORKBENCH_RENDER,
        aspect_ratio=AspectRatioEnum.RATIO_16_9,
        status=JobStatusEnum.PROCESSING,
        gcs_uris=[],
        num_media=1,
        source_assets=[],
        source_media_items=[],
    )

    service.mock_media_repo.create.return_value = mock_db_item

    mock_user = MagicMock()
    mock_user.id = 1
    mock_user.email = "user@test.com"

    mock_executor = MagicMock()

    from src.workspaces.generation_workspace import GenerationContext

    with patch(
        "src.workbench.workbench_service.resolve_generation_context",
        new=AsyncMock(
            return_value=GenerationContext(
                output_workspace_id=10,
                brand_workspace_id=1,
                resolved_folder_id=None,
            )
        ),
    ):
        res = await service.render_timeline_by_id(1, mock_user, mock_executor)

    assert res is not None
    assert res.id == 55
    assert res.status == JobStatusEnum.PROCESSING
    assert service.mock_media_repo.create.call_args.args[0].workspace_id == 10
    mock_executor.submit.assert_called_once()


@pytest.mark.anyio
async def test_stitch_timeline_full_flow(service):
    timeline = VideoTimeline(
        timeline_id=1,
        workspace_id="1",
        title="Stitch Flow",
        video_clips=[
            VideoClip(
                presigned_url="http://example.com/video.mp4",
                trim=Trim(offset_seconds=0.0, duration_seconds=3.0),
                speed=1.0,
            ),
            VideoClip(
                presigned_url="http://example.com/image.png",
                trim=Trim(offset_seconds=0.0, duration_seconds=2.0),
                speed=1.0,
            ),
            VideoClip(
                placeholder="Missing Asset Clip",
                trim=Trim(duration_seconds=2.0),
            ),
        ],
        transitions=[
            Transition(type=TransitionType.FADE, duration_seconds=0.5),
            None,
        ],
        audio_clips=[
            AudioClip(
                start_at=AudioPlacement(video_clip_index=0, offset_seconds=0.5),
                presigned_url="http://example.com/audio.mp3",
                trim=Trim(offset_seconds=0.0, duration_seconds=2.0),
                speed=1.2,
                fade_in_duration_seconds=0.2,
                fade_out_duration_seconds=0.2,
            ),
            AudioClip(
                start_at=AudioPlacement(
                    video_clip_index=-1, offset_seconds=0.0
                ),
                presigned_url="http://example.com/bg_music.mp3",
                trim=Trim(offset_seconds=0.0, duration_seconds=5.0),
            ),
        ],
        transition_in=Transition(
            type=TransitionType.FADE, duration_seconds=0.5
        ),
        transition_out=Transition(
            type=TransitionType.FADE, duration_seconds=0.5
        ),
    )

    with patch.object(
        service, "_download_asset", new_callable=AsyncMock
    ) as mock_dl:
        with patch.object(
            service.ffmpeg_service, "get_media_info", new_callable=AsyncMock
        ) as mock_info:
            mock_info.return_value = {
                "format": {"duration": "5.0"},
                "streams": [
                    {
                        "codec_type": "video",
                        "width": 1280,
                        "height": 720,
                        "r_frame_rate": "24/1",
                    }
                ],
            }
            with patch(
                "src.workbench.ffmpeg_service.subprocess.run"
            ) as mock_sub:
                mock_sub.return_value = MagicMock(
                    returncode=0, stdout=b"", stderr=b""
                )
                out_path, temp_dir = await service._stitch_timeline(timeline)
                assert out_path.endswith("output.mp4")
                if os.path.exists(temp_dir):
                    shutil.rmtree(temp_dir)


@pytest.mark.anyio
async def test_render_timeline_success_video_only(service):
    clip = Clip(
        assetId="1",
        url="http://example.com/video.mp4",
        startTime=0.0,
        duration=5.0,
        offset=0.0,
        trackIndex=0,
        type="video",
    )
    request = TimelineRequest(clips=[clip])

    with patch("src.workbench.workbench_service.urllib.request.urlretrieve"):
        with patch("src.workbench.ffmpeg_service.subprocess.run") as mock_run:
            mock_process_ffprobe = MagicMock(
                returncode=0, stdout=b'{"streams": [{"codec_type": "video"}]}'
            )
            mock_process_ffmpeg = MagicMock(
                returncode=0, stdout=b"", stderr=b""
            )
            mock_run.side_effect = [mock_process_ffprobe, mock_process_ffmpeg]

            output_path, temp_dir = await service.render_timeline(request)
            assert output_path.endswith("output.mp4")
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir)


@pytest.mark.anyio
async def test_render_timeline_no_clips(service):
    request = TimelineRequest(clips=[])
    with pytest.raises(ValueError, match="No clips provided"):
        await service.render_timeline(request)


@pytest.mark.anyio
async def test_render_timeline_ffmpeg_failure(service):
    clip = Clip(
        assetId="1",
        url="http://example.com/video.mp4",
        startTime=0.0,
        duration=5.0,
        offset=0.0,
        trackIndex=0,
        type="video",
    )
    request = TimelineRequest(clips=[clip])

    with patch("src.workbench.workbench_service.urllib.request.urlretrieve"):
        with patch("src.workbench.ffmpeg_service.subprocess.run") as mock_run:
            mock_ffprobe = MagicMock(
                returncode=0, stdout=b'{"streams": [{"codec_type": "video"}]}'
            )
            mock_ffmpeg = MagicMock(
                returncode=1, stderr=b"FFmpeg error description"
            )
            mock_run.side_effect = [mock_ffprobe, mock_ffmpeg]

            with pytest.raises(RuntimeError, match="FFmpeg failed"):
                await service.render_timeline(request)


@patch("src.database.WorkerDatabase")
def test_background_render_upload_failure_marks_the_item_failed(
    mock_worker_db_class, tmp_path
):
    """The real upload error reaches the FAILED update: the ``finally``
    must not die on an unbound ``thumbnail_path`` first."""
    mock_db_factory = MagicMock(return_value=AsyncMock())
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    temp_dir = tmp_path / "render"
    temp_dir.mkdir()

    with (
        patch(
            "src.workbench.workbench_service.MediaRepository"
        ) as media_repo_cls,
        patch("src.workbench.workbench_service.GcsService") as gcs_cls,
        patch("src.workbench.workbench_service.FFmpegService"),
        patch(
            "src.workbench.workbench_service.WorkbenchService"
        ) as service_cls,
        patch(
            "src.workbench.repository.timeline_repository.TimelineRepository"
        ) as timeline_repo_cls,
        patch(
            "src.source_assets.repository.source_asset_repository."
            "SourceAssetRepository"
        ),
        patch("src.auth.iam_signer_credentials_service.IamSignerCredentials"),
    ):
        media_repo = AsyncMock()
        media_repo_cls.return_value = media_repo
        timeline_repo_cls.return_value.get_by_id_with_details = AsyncMock(
            return_value=MagicMock()
        )
        worker_service = service_cls.return_value
        worker_service._enrich_timeline = AsyncMock()
        worker_service._stitch_timeline = AsyncMock(
            return_value=(str(temp_dir / "output.mp4"), str(temp_dir))
        )
        gcs_cls.return_value.upload_file_to_gcs.side_effect = RuntimeError(
            "bucket unavailable"
        )

        _process_timeline_in_background(media_item_id=55, timeline_id=9)

    media_repo.update.assert_awaited_once()
    media_item_id, update = media_repo.update.await_args.args
    assert media_item_id == 55
    assert update["status"] == JobStatusEnum.FAILED
    assert update["error_message"] == "Render failed: bucket unavailable"
    assert not temp_dir.exists()


@pytest.mark.anyio
async def test_colleague_can_read_shared_timeline_with_authors_private_clips(
    service,
):
    from fastapi import HTTPException
    from sqlalchemy.ext.asyncio import AsyncSession

    # Timeline lives in shared workspace 5, authored by user 10, referencing clip 901
    # from the author's private/personal workspace.
    shared_timeline = VideoTimeline(
        timeline_id=7,
        workspace_id="5",
        title="Author's Shared Timeline",
        video_clips=[VideoClip(asset_ref=AssetRef(id=901, type="media_item"))],
        audio_clips=[],
    )
    service.mock_timeline_repo.get_by_id_with_details.return_value = (
        shared_timeline
    )
    service.mock_timeline_repo.find_by_storyboard.return_value = [
        shared_timeline
    ]
    media_clip = MagicMock(
        gcs_uris=["gs://b/private_clip.mp4"], thumbnail_uris=[]
    )
    service.mock_media_repo.get_by_id.return_value = media_clip
    service.media_repo.db = AsyncMock(spec=AsyncSession)

    # Reading/opening the shared timeline must succeed and sign clip URLs even if
    # the caller cannot authorize against the author's personal workspace.
    with patch(
        "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
        new=AsyncMock(
            side_effect=HTTPException(status_code=403, detail="Denied")
        ),
    ):
        opened = await service.get_timeline(7, enrich=True)
        listed = await service.list_timelines(3, enrich=True)

    assert opened is not None
    assert opened.video_clips[0].presigned_url == "http://presigned.url"
    assert len(listed) == 1
    assert listed[0].video_clips[0].presigned_url == "http://presigned.url"


@pytest.mark.anyio
async def test_colleague_save_and_render_refuse_authors_private_clips_403(
    service,
):
    from fastapi import HTTPException
    from sqlalchemy.ext.asyncio import AsyncSession

    service.media_repo.db = AsyncMock(spec=AsyncSession)
    colleague = MagicMock(id=20, email="colleague@example.com", roles=[])
    foreign_ws_res = MagicMock()
    foreign_ws_res.all.return_value = [(99,)]
    service.media_repo.db.execute = AsyncMock(return_value=foreign_ws_res)

    payload = VideoTimeline(
        timeline_id=7,
        workspace_id="5",
        title="Colleague Edit",
        video_clips=[
            VideoClip(
                asset_ref=AssetRef(id=901, type="media_item"),
                first_frame_asset_ref=AssetRef(id=902, type="source_asset"),
                last_frame_asset_ref=AssetRef(id=903, type="media_item"),
            )
        ],
        audio_clips=[
            AudioClip(
                start_at=AudioPlacement(video_clip_index=0, offset_seconds=0),
                asset_ref=AssetRef(id=904, type="source_asset"),
            )
        ],
    )
    mock_executor = MagicMock()

    with patch(
        "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
        new=AsyncMock(
            side_effect=HTTPException(status_code=403, detail="Forbidden")
        ),
    ):
        with pytest.raises(HTTPException) as exc_create:
            await service.create_timeline(payload, current_user=colleague)
        assert exc_create.value.status_code == 403
        service.mock_timeline_repo.create_timeline.assert_not_awaited()

        with pytest.raises(HTTPException) as exc_update:
            await service.update_timeline(7, payload, current_user=colleague)
        assert exc_update.value.status_code == 403
        service.mock_timeline_repo.update_timeline.assert_not_awaited()

        with pytest.raises(HTTPException) as exc_render:
            await service.render_timeline_by_id(
                7, colleague, mock_executor, timeline=payload
            )
        assert exc_render.value.status_code == 403
        service.mock_media_repo.create.assert_not_awaited()
        mock_executor.submit.assert_not_called()


@pytest.mark.anyio
async def test_create_and_update_timeline_reject_foreign_storyboard_403(
    service,
):
    from fastapi import HTTPException
    from sqlalchemy.ext.asyncio import AsyncSession

    service.timeline_repo.db = AsyncMock(spec=AsyncSession)
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = 99
    service.timeline_repo.db.execute = AsyncMock(return_value=mock_res)

    user = MagicMock(id=5, email="me@example.com", roles=[])
    payload = VideoTimeline(
        storyboard_id=5,
        workspace_id="10",
        title="Cross-WS Storyboard Cut",
        video_clips=[],
        audio_clips=[],
        transitions=[],
    )

    with pytest.raises(HTTPException) as exc_create:
        await service.create_timeline(
            payload, reuse_for_storyboard=True, current_user=user
        )
    assert exc_create.value.status_code == 403
    service.mock_timeline_repo.create_timeline.assert_not_awaited()

    with pytest.raises(HTTPException) as exc_update:
        await service.update_timeline(1, payload, current_user=user)
    assert exc_update.value.status_code == 403
    service.mock_timeline_repo.update_timeline.assert_not_awaited()


def test_download_gcs_blob_allows_configured_bucket(service, tmp_path):
    dest = str(tmp_path / "clip.mp4")
    mock_blob = MagicMock()
    mock_bucket = MagicMock()
    mock_bucket.blob.return_value = mock_blob
    service.storage_client.bucket.return_value = mock_bucket

    service._download_gcs_blob("gs://test-bucket/videos/clip.mp4", dest)

    service.storage_client.bucket.assert_called_once_with("test-bucket")
    mock_bucket.blob.assert_called_once_with("videos/clip.mp4")
    mock_blob.download_to_filename.assert_called_once_with(dest)


@pytest.mark.parametrize(
    "uri",
    [
        "gs://other-bucket/clip.mp4",
        "gs://test-bucket-evil/clip.mp4",
        "gs://test-bucket/",
        "gs://test-bucket",
        "gs:///clip.mp4",
        "http://example.com/clip.mp4",
    ],
)
def test_download_gcs_blob_rejects_disallowed_or_malformed_uri(
    service, tmp_path, uri
):
    service.storage_client.bucket.reset_mock()

    with pytest.raises(ValueError, match="Invalid or disallowed GCS URI"):
        service._download_gcs_blob(uri, str(tmp_path / "clip.mp4"))

    service.storage_client.bucket.assert_not_called()
