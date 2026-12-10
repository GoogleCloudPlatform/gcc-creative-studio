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
"""Tests for Veo Service."""


import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from src.common.base_dto import GenerationModelEnum
from src.galleries.revision_lineage import RevisionLineage
from src.common.schema.media_item_model import (
    MediaItemModel,
    MimeTypeEnum,
)
from src.users.user_model import UserModel
from src.videos.dto.concatenate_videos_dto import (
    ConcatenateVideosDto,
    ConcatenationInput,
)
from src.videos.dto.create_veo_dto import CreateVeoDto
from src.videos.veo_service import (
    VeoService,
    _process_video_concatenation_in_background,
    _process_video_in_background,
)
from src.workspaces.generation_workspace import (
    belongs_to_workspace as _belongs_to_workspace,
)


@pytest.fixture(name="mock_media_repo")
def fixture_mock_media_repo():
    repo = AsyncMock()
    repo.create = AsyncMock()
    repo.get_by_id = AsyncMock()
    repo.update = AsyncMock()
    return repo


@pytest.fixture(name="mock_source_asset_repo")
def fixture_mock_source_asset_repo():
    repo = AsyncMock()
    repo.get_by_id = AsyncMock()
    return repo


@pytest.fixture(name="mock_gemini_service")
def fixture_mock_gemini_service():
    service = AsyncMock()
    service.enhance_prompt_from_dto = AsyncMock(return_value="Enhanced Prompt")
    return service


@pytest.fixture(name="mock_gcs_service")
def fixture_mock_gcs_service():
    service = AsyncMock()
    service.download_from_gcs = AsyncMock(return_value="/tmp/local_video.mp4")
    service.upload_file_to_gcs = AsyncMock(
        return_value="gs://bucket/uploaded.mp4"
    )
    return service


@pytest.fixture(name="veo_service")
def fixture_veo_service(
    mock_media_repo,
    mock_source_asset_repo,
    mock_gemini_service,
    mock_gcs_service,
):
    return VeoService(
        media_repo=mock_media_repo,
        source_asset_repo=mock_source_asset_repo,
        gemini_service=mock_gemini_service,
        gcs_service=mock_gcs_service,
        iam_signer_credentials=MagicMock(),
    )


@pytest.fixture(name="sample_user")
def fixture_sample_user():
    return UserModel(
        id=1, email="test@example.com", name="Test User", roles=["user"]
    )


@pytest.fixture(name="sample_create_veo_dto")
def fixture_sample_create_veo_dto():
    return CreateVeoDto(
        workspace_id=1,
        prompt="A cute cat running",
        generation_model=GenerationModelEnum.VEO_3_QUALITY,
        aspect_ratio="16:9",
        duration_seconds=5,
        enhance_prompt=True,
    )


class TestVeoServiceMethods:
    """Tests for VeoService wrapper methods."""

    @pytest.fixture(autouse=True)
    def _mock_generation_workspace(self):
        personal_ws = MagicMock(id=1, scope="personal")
        with (
            patch(
                "src.workspaces.generation_workspace.WorkspaceRepository"
            ) as repo_cls,
            patch(
                "src.workspaces.generation_workspace.WorkspaceAuth"
            ) as auth_cls,
            patch(
                "src.workspaces.generation_workspace.resolve_output_folder_id",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_agent_output_folder_id",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(None, None, 1, None)
                ),
            ),
        ):
            repo_cls.return_value.ensure_personal_workspace = AsyncMock(
                return_value=personal_ws
            )
            auth_cls.return_value.authorize = AsyncMock(
                return_value=personal_ws
            )
            yield repo_cls, auth_cls

    @pytest.mark.anyio
    async def test_start_video_generation_job_success(
        self,
        veo_service,
        mock_media_repo,
        sample_create_veo_dto,
        sample_user,
    ):
        # Setup
        placeholder = MediaItemModel(
            id=123,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.VIDEO_MP4,
            model=GenerationModelEnum.VEO_3_QUALITY,
            aspect_ratio="16:9",
            gcs_uris=[],
            thumbnail_uris=[],
        )

        mock_media_repo.create.return_value = placeholder

        mock_executor = MagicMock()

        response = await veo_service.start_video_generation_job(
            request_dto=sample_create_veo_dto,
            user=sample_user,
            executor=mock_executor,
        )

        assert response is not None
        assert response.id == 123
        mock_media_repo.create.assert_called_once()
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    @pytest.mark.parametrize("requested_folder_id", [42, None])
    async def test_start_video_generation_job_uses_resolved_output_folder(
        self,
        requested_folder_id,
        veo_service,
        mock_media_repo,
        sample_create_veo_dto,
        sample_user,
    ):
        request_dto = sample_create_veo_dto.model_copy(
            update={"folder_id": requested_folder_id}
        )

        async def _create(item):
            item.id = 900
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()

        with patch(
            "src.workspaces.generation_workspace.resolve_output_folder_id",
            AsyncMock(return_value=77),
        ) as resolver:
            response = await veo_service.start_video_generation_job(
                request_dto=request_dto,
                user=sample_user,
                executor=mock_executor,
            )

        resolver.assert_awaited_once_with(
            mock_media_repo.db, 1, sample_user, requested_folder_id
        )
        assert mock_media_repo.create.call_args.args[0].folder_id == 77
        assert response.folder_id == 77
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    async def test_start_video_generation_job_invalid_folder_creates_nothing(
        self,
        veo_service,
        mock_media_repo,
        sample_create_veo_dto,
        sample_user,
    ):
        request_dto = sample_create_veo_dto.model_copy(
            update={"folder_id": 999}
        )
        mock_executor = MagicMock()

        with (
            patch(
                "src.workspaces.generation_workspace.resolve_output_folder_id",
                AsyncMock(
                    side_effect=HTTPException(
                        status_code=422, detail="Folder not found"
                    )
                ),
            ),
            pytest.raises(HTTPException) as exc_info,
        ):
            await veo_service.start_video_generation_job(
                request_dto=request_dto,
                user=sample_user,
                executor=mock_executor,
            )

        assert exc_info.value.status_code == 422
        mock_media_repo.create.assert_not_called()
        mock_executor.submit.assert_not_called()

    @pytest.mark.anyio
    async def test_start_video_concatenation_job_success(
        self,
        veo_service,
        mock_media_repo,
        sample_user,
    ):
        request_dto = ConcatenateVideosDto(
            workspace_id=1,
            name="Concat Video",
            inputs=[
                ConcatenationInput(type="media_item", id=1),
                ConcatenationInput(type="media_item", id=2),
            ],
        )
        # Setup
        placeholder = MediaItemModel(
            id=456,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.VIDEO_MP4,
            model=GenerationModelEnum.VEO_3_QUALITY,
            aspect_ratio="16:9",
            gcs_uris=[],
            thumbnail_uris=[],
        )
        mock_item = MediaItemModel(
            id=1,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.VIDEO_MP4,
            model=GenerationModelEnum.VEO_3_QUALITY,
            aspect_ratio="16:9",
            gcs_uris=["gs://b/1.mp4"],
            thumbnail_uris=[],
        )
        mock_media_repo.get_by_id.side_effect = [mock_item, mock_item]
        mock_media_repo.create.return_value = placeholder
        mock_executor = MagicMock()
        response = await veo_service.start_video_concatenation_job(
            request_dto=request_dto,
            user=sample_user,
            executor=mock_executor,
        )
        assert response is not None
        assert response.id == 456
        mock_media_repo.create.assert_called_once()
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    async def test_start_video_concatenation_job_invalid_mime_type(
        self,
        veo_service,
        mock_media_repo,
        sample_user,
    ):
        request_dto = ConcatenateVideosDto(
            workspace_id=1,
            name="Concat Video",
            inputs=[
                ConcatenationInput(type="media_item", id=1),
                ConcatenationInput(type="media_item", id=2),
            ],
        )
        # Setup
        mock_image_item = MediaItemModel(
            id=1,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.IMAGEN_3_001,
            aspect_ratio="16:9",
            gcs_uris=["gs://b/1.png"],
            thumbnail_uris=[],
        )
        mock_media_repo.get_by_id.return_value = mock_image_item
        mock_executor = MagicMock()
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await veo_service.start_video_concatenation_job(
                request_dto=request_dto,
                user=sample_user,
                executor=mock_executor,
            )
        assert exc_info.value.status_code == 400
        assert "not a video" in exc_info.value.detail


class TestBackgroundWorkers:
    """Tests for long-running worker functions (called synchronously for testing)."""

    @pytest.mark.anyio
    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    @patch(
        "src.common.storage_service.GcsService",
    )  # Need to patch the class inside the worker
    async def test_process_video_in_background_success(
        self,
        mock_gcs_class,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
        sample_create_veo_dto,
    ):
        # Mock WorkerDatabase Context
        mock_db_context = AsyncMock()
        mock_db_factory = AsyncMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        # Mock GenAI SDK setup
        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client

        # Mock Operations
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        # Async mock calls inside thread wrapper
        # We need to mock asyncio.to_thread behavior if needed, or just the called functions
        # client.models.generate_videos is called via asyncio.to_thread
        # So we mock it to return the operation immediately
        mock_client.models.generate_videos.return_value = mock_operation

        # Mock GcsService inside the worker
        mock_gcs_instance = MagicMock()
        mock_gcs_class.return_value = mock_gcs_instance
        mock_gcs_instance.download_from_gcs.return_value = "/tmp/local.mp4"
        mock_gcs_instance.upload_file_to_gcs.return_value = (
            "gs://bucket/thumb.png"
        )
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        # Mock Repos inside the context
        # We need to patch MediaRepository which is instantiated inside
        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.videos.veo_service.GeminiService",
            ) as mock_gemini_service_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_gemini_service = AsyncMock()
            mock_gemini_service_class.return_value = mock_gemini_service
            mock_gemini_service.enhance_prompt_from_dto.return_value = (
                "Enhanced Prompt"
            )

            # Execute directly (Sync call is okay if patching runs or if it creates full isolated loop)
            # Since _process_video_in_background runs loop.run_until_complete inside,
            # we should run it from a synchronous test or mock that block.
            # Wait, running it from an async test (via anyio) might crash if line 110 runs.
            # Let's test calling it synchronously in a def test instead of async!

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_sync(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_QUALITY,
            aspect_ratio="16:9",
            duration_seconds=5,
            enhance_prompt=True,
        )

        # Mock WorkerDatabase Context
        mock_db_context = AsyncMock()
        # Use MagicMock so calling it returns the context manager directly, not a coroutine
        mock_db_factory = MagicMock(return_value=mock_db_context)
        # Mock WorkerDatabase()() call -> mock_db_factory is return of WorkerDatabase(), which is called as AsyncContextManager

        # line 114: async with WorkerDatabase() as db_factory:
        # WorkerDatabase() returns instance. __aenter__ returns result.
        # So mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        # Mock GenAI SDK client
        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client

        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_client.operations.get.return_value = (
            mock_operation  # For operation loop fallback
        )

        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        # Patch Repos inside _async_worker execution
        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.videos.veo_service.GeminiService",
            ) as mock_gemini_service_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_gemini_service = AsyncMock()
            mock_gemini_service_class.return_value = mock_gemini_service
            mock_gemini_service.enhance_prompt_from_dto.return_value = (
                "Enhanced Prompt"
            )

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.png"
            )

            # Execute the outer worker function
            # Since it creates a new isolated loop, calling it in a sync test is safe.
            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            # Assertions
            mock_gemini_service.enhance_prompt_from_dto.assert_called_once()
            mock_client.models.generate_videos.assert_called_once()
            mock_media_repo.update.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_duration_and_resolution_4k(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_QUALITY,
            aspect_ratio="16:9",
            duration_seconds=6,
            resolution="4K",
            enhance_prompt=True,
        )

        # Mock WorkerDatabase Context
        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        # Mock GenAI SDK client
        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client

        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_client.operations.get.return_value = mock_operation

        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        # Patch Repos inside _async_worker execution
        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.videos.veo_service.GeminiService",
            ) as mock_gemini_service_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_gemini_service = AsyncMock()
            mock_gemini_service_class.return_value = mock_gemini_service
            mock_gemini_service.enhance_prompt_from_dto.return_value = (
                "Enhanced Prompt"
            )

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.png"
            )

            # Execute the outer worker function
            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            # Assertions
            mock_gemini_service.enhance_prompt_from_dto.assert_called_once()
            mock_client.models.generate_videos.assert_called_once()

            # Extract kwargs passed to generate_videos
            called_args, called_kwargs = (
                mock_client.models.generate_videos.call_args
            )
            config = called_kwargs.get("config")
            assert config is not None
            assert config.duration_seconds == 6
            assert config.resolution == "4k"

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_concatenation_in_background_sync(
        self,
        mock_thumb,
        mock_concat,
        mock_worker_db_class,
    ):
        from src.videos.dto.concatenate_videos_dto import (
            ConcatenateVideosDto,
            ConcatenationInput,
        )

        request_dto = ConcatenateVideosDto(
            workspace_id=1,
            name="Concat Video",
            inputs=[
                ConcatenationInput(type="media_item", id=1),
                ConcatenationInput(type="media_item", id=2),
            ],
        )

        # Mock WorkerDatabase Context
        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        mock_concat.return_value = "/tmp/concat.mp4"

        # Patch Repos inside execution
        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            # Setup mock assets to return for downloading
            mock_item1 = MediaItemModel(
                id=1,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.VEO_3_QUALITY,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/1.mp4"],
                thumbnail_uris=[],
            )
            mock_item2 = MediaItemModel(
                id=2,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.VEO_3_QUALITY,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/2.mp4"],
                thumbnail_uris=[],
            )

            # get_by_id side_effect to return items
            mock_media_repo.get_by_id.side_effect = [mock_item1, mock_item2]

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.mp4"
            )

            # Execute the outer worker function
            _process_video_concatenation_in_background(
                media_item_id=456,
                request_dto=request_dto,
            )

            # Assertions
            mock_concat.assert_called_once()
            mock_media_repo.update.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_with_references(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        from src.common.base_dto import ReferenceImageTypeEnum
        from src.videos.dto.create_veo_dto import ReferenceImageDto

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_1_PREVIEW,
            aspect_ratio="16:9",
            duration_seconds=5,
            reference_images=[
                ReferenceImageDto(
                    asset_id=1,
                    reference_type=ReferenceImageTypeEnum.ASSET,
                ),
            ],
            enhance_prompt=True,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.videos.veo_service.GeminiService",
            ) as mock_gemini_service_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_source_repo = AsyncMock()
            mock_source_asset_repo_class.return_value = mock_source_repo

            mock_asset = MagicMock()
            mock_asset.gcs_uri = "gs://b/ref.jpg"
            mock_asset.workspace_id = 1
            mock_asset.mime_type = "image/jpeg"
            mock_source_repo.get_by_id.return_value = mock_asset

            mock_gemini_service = AsyncMock()
            mock_gemini_service_class.return_value = mock_gemini_service
            mock_gemini_service.enhance_prompt_from_dto.return_value = (
                "Enhanced Prompt"
            )

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.png"
            )

            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_source_repo.get_by_id.assert_called_once_with(1)
            mock_client.models.generate_videos.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_keeps_same_asset_as_asset_and_style(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        from google.genai import types

        from src.common.base_dto import ReferenceImageTypeEnum
        from src.videos.dto.create_veo_dto import ReferenceImageDto

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_1_PREVIEW,
            aspect_ratio="16:9",
            duration_seconds=5,
            reference_images=[
                ReferenceImageDto(
                    asset_id=42,
                    reference_type=ReferenceImageTypeEnum.ASSET,
                ),
                ReferenceImageDto(
                    asset_id=42,
                    reference_type=ReferenceImageTypeEnum.STYLE,
                ),
            ],
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]
        mock_client.models.generate_videos.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo_class.return_value = AsyncMock()

            mock_source_repo = AsyncMock()
            mock_source_asset_repo_class.return_value = mock_source_repo
            mock_asset = MagicMock()
            mock_asset.gcs_uri = "gs://b/ref42.jpg"
            mock_asset.workspace_id = 1
            mock_asset.mime_type = "image/jpeg"
            mock_source_repo.get_by_id.return_value = mock_asset

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.png"
            )

            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_client.models.generate_videos.assert_called_once()
            config = mock_client.models.generate_videos.call_args.kwargs[
                "config"
            ]
            sent_refs = config.reference_images
            assert [r.image.gcs_uri for r in sent_refs] == [
                "gs://b/ref42.jpg",
                "gs://b/ref42.jpg",
            ]
            assert [r.reference_type for r in sent_refs] == [
                types.VideoGenerationReferenceType.ASSET,
                types.VideoGenerationReferenceType.STYLE,
            ]

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_with_start_end_source_video_assets(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        from src.videos.dto.create_veo_dto import AssetReferenceDto

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test Start/End/Source Video Assets",
            generation_model=GenerationModelEnum.VEO_3_1_GENERATE_001,
            aspect_ratio="16:9",
            duration_seconds=5,
            start_image_asset_id=AssetReferenceDto(id=10, type="source_asset"),
            end_image_asset_id=AssetReferenceDto(id=11, type="source_asset"),
            source_video_asset_id=AssetReferenceDto(id=12, type="source_asset"),
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.videos.veo_service.GeminiService",
            ) as mock_gemini_service_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_source_repo = AsyncMock()
            mock_source_asset_repo_class.return_value = mock_source_repo

            # Setup mocks for source assets
            mock_start_asset = MagicMock()
            mock_start_asset.gcs_uri = "gs://b/start.png"
            mock_start_asset.workspace_id = 1
            mock_start_asset.mime_type = "image/png"

            mock_end_asset = MagicMock()
            mock_end_asset.gcs_uri = "gs://b/end.png"
            mock_end_asset.workspace_id = 1
            mock_end_asset.mime_type = "image/png"

            mock_video_asset = MagicMock()
            mock_video_asset.gcs_uri = "gs://b/video.mp4"
            mock_video_asset.workspace_id = 1
            mock_video_asset.mime_type = "video/mp4"

            # Setup mock side effect
            mock_source_repo.get_by_id.side_effect = lambda id: {
                10: mock_start_asset,
                11: mock_end_asset,
                12: mock_video_asset,
            }.get(id)

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.png"
            )

            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_client.models.generate_videos.assert_called_once()
            called_args, called_kwargs = (
                mock_client.models.generate_videos.call_args
            )
            assert called_kwargs.get("image") is not None
            assert called_kwargs.get("image").gcs_uri == "gs://b/start.png"
            assert called_kwargs.get("video") is not None
            assert called_kwargs.get("video").uri == "gs://b/video.mp4"
            config = called_kwargs.get("config")
            assert config is not None
            assert config.last_frame is not None
            assert config.last_frame.gcs_uri == "gs://b/end.png"

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_with_start_end_source_video_media_items(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        from src.videos.dto.create_veo_dto import AssetReferenceDto

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test Start/End/Source Video Media Items",
            generation_model=GenerationModelEnum.VEO_3_1_GENERATE_001,
            aspect_ratio="16:9",
            duration_seconds=5,
            start_image_asset_id=AssetReferenceDto(id=10, type="media_item"),
            end_image_asset_id=AssetReferenceDto(id=11, type="media_item"),
            source_video_asset_id=AssetReferenceDto(id=12, type="media_item"),
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.videos.veo_service.GeminiService",
            ) as mock_gemini_service_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_source_repo = AsyncMock()
            mock_source_asset_repo_class.return_value = mock_source_repo

            # Setup mocks for media items
            mock_start_item = MediaItemModel(
                id=10,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.VEO_3_QUALITY,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/start_media.png"],
                thumbnail_uris=[],
            )

            mock_end_item = MediaItemModel(
                id=11,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.VEO_3_QUALITY,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/end_media.png"],
                thumbnail_uris=[],
            )

            mock_video_item = MediaItemModel(
                id=12,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.VEO_3_QUALITY,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/video_media.mp4"],
                thumbnail_uris=[],
            )

            # Setup mock side effect
            mock_media_repo.get_by_id.side_effect = lambda id: {
                10: mock_start_item,
                11: mock_end_item,
                12: mock_video_item,
            }.get(id)

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.png"
            )

            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_client.models.generate_videos.assert_called_once()
            called_args, called_kwargs = (
                mock_client.models.generate_videos.call_args
            )
            assert called_kwargs.get("image") is not None
            assert (
                called_kwargs.get("image").gcs_uri == "gs://b/start_media.png"
            )
            assert called_kwargs.get("video") is not None
            assert called_kwargs.get("video").uri == "gs://b/video_media.mp4"
            config = called_kwargs.get("config")
            assert config is not None
            assert config.last_frame is not None
            assert config.last_frame.gcs_uri == "gs://b/end_media.png"

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    def test_process_video_in_background_error(
        self,
        mock_genai_init,
        mock_worker_db_class,
    ):
        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_QUALITY,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client

        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = "Test Generation Error"
        mock_client.models.generate_videos.return_value = mock_operation

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_media_repo.update.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_with_source_media_items(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            MediaItemModel,
            MimeTypeEnum,
            SourceMediaItemLink,
        )

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_1_PREVIEW,
            aspect_ratio="16:9",
            duration_seconds=5,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=1,
                    media_index=0,
                    role=AssetRoleEnum.START_FRAME,
                ),
                SourceMediaItemLink(
                    media_item_id=2,
                    media_index=0,
                    role=AssetRoleEnum.END_FRAME,
                ),
            ],
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_item1 = MediaItemModel(
                id=1,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.IMAGEN_3_001,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/1.png"],
                thumbnail_uris=[],
            )
            # Async mock get_by_id to return items
            mock_media_repo.get_by_id.side_effect = [mock_item1, mock_item1]

            _process_video_in_background(
                media_item_id=123,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_media_repo.update.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_with_source_media_items_extensions(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            MediaItemModel,
            MimeTypeEnum,
            SourceMediaItemLink,
        )

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_1_PREVIEW,
            aspect_ratio="16:9",
            duration_seconds=5,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=3,
                    media_index=0,
                    role=AssetRoleEnum.VIDEO_EXTENSION_SOURCE,
                ),
            ],
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_item1 = MediaItemModel(
                id=1,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.VEO_3_QUALITY,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/1.mp4"],
                thumbnail_uris=[],
            )
            # Async mock get_by_id to return items
            mock_media_repo.get_by_id.side_effect = [mock_item1]

            _process_video_in_background(
                media_item_id=124,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_media_repo.update.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_with_source_media_items_references(
        self,
        mock_thumb,
        mock_genai_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            MediaItemModel,
            MimeTypeEnum,
            SourceMediaItemLink,
        )

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test",
            generation_model=GenerationModelEnum.VEO_3_1_PREVIEW,
            aspect_ratio="16:9",
            duration_seconds=5,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=4,
                    media_index=0,
                    role=AssetRoleEnum.IMAGE_REFERENCE_ASSET,
                ),
                SourceMediaItemLink(
                    media_item_id=5,
                    media_index=0,
                    role=AssetRoleEnum.IMAGE_REFERENCE_STYLE,
                ),
            ],
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.done = True
        mock_operation.error = None
        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation.response.generated_videos = [mock_generated_video]

        mock_client.models.generate_videos.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_item1 = MediaItemModel(
                id=1,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.IMAGEN_3_001,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/1.png"],
                thumbnail_uris=[],
            )
            # Async mock get_by_id to return items
            mock_media_repo.get_by_id.side_effect = [mock_item1, mock_item1]

            _process_video_in_background(
                media_item_id=125,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_media_repo.update.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_omni_turn1(
        self,
        mock_thumb,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            MediaItemModel,
            MimeTypeEnum,
            SourceMediaItemLink,
        )

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test Omni",
            generation_model=GenerationModelEnum.GEMINI_OMNI,
            aspect_ratio="16:9",
            duration_seconds=5,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=10,
                    media_index=0,
                    role=AssetRoleEnum.START_FRAME,
                ),
            ],
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client

        # Mock Interaction response
        mock_interaction = MagicMock()
        mock_interaction.id = "interaction-abc"
        mock_step = MagicMock()
        mock_step.type = "model_output"
        mock_content = MagicMock()
        mock_content.type = "video"
        mock_content.data = "ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz"  # base64 string of b"fake-omni-video-bytes"
        mock_content.mime_type = "video/mp4"
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction

        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_item1 = MediaItemModel(
                id=10,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.IMAGEN_3_001,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/10.png"],
                thumbnail_uris=[],
            )
            mock_media_repo.get_by_id.side_effect = [mock_item1]

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.mp4"
            )

            _process_video_in_background(
                media_item_id=1234,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_media_repo.update.assert_called_once()
            mock_vertex_client.interactions.create.assert_called_once()
            call_kwargs = mock_vertex_client.interactions.create.call_args[1]
            assert call_kwargs["response_format"] == {
                "type": "video",
                "duration": "5s",
                "aspect_ratio": "16:9",
            }
            assert call_kwargs["extra_body"] == {
                "generation_config": {
                    "video_config": {"task": "image_to_video"}
                }
            }
            assert "generation_config" not in call_kwargs

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_omni_turn2(
        self,
        mock_thumb,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            MediaItemModel,
            MimeTypeEnum,
        )

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test Omni Turn 2",
            generation_model=GenerationModelEnum.GEMINI_OMNI,
            parent_media_item_id=99,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client

        # Mock Interaction response
        mock_interaction = MagicMock()
        mock_interaction.id = "interaction-abc"
        mock_step = MagicMock()
        mock_step.type = "model_output"
        mock_content = MagicMock()
        mock_content.type = "video"
        mock_content.data = "ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz"
        mock_content.mime_type = "video/mp4"
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction

        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
            patch(
                "os.path.exists",
            ) as mock_exists,
            patch(
                "os.makedirs",
            ),
            patch(
                "builtins.open",
            ),
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_parent_item = MediaItemModel(
                id=99,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/99.mp4"],
                thumbnail_uris=[],
                raw_data={
                    "interaction_id": "interaction-xyz",
                    "signature": "sig-123",
                },
            )
            mock_media_repo.get_by_id.side_effect = [mock_parent_item]

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = None
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.mp4"
            )

            mock_exists.return_value = False

            _process_video_in_background(
                media_item_id=1234,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_media_repo.update.assert_called_once()
            mock_vertex_client.interactions.create.assert_called_once()
            call_kwargs = mock_vertex_client.interactions.create.call_args[1]
            assert call_kwargs["response_format"] == {
                "type": "video",
                "duration": "8s",
                "aspect_ratio": "16:9",
            }

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_omni_turn2_fallback(
        self,
        mock_thumb,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            MediaItemModel,
            MimeTypeEnum,
        )

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test Omni Turn 2 Fallback",
            generation_model=GenerationModelEnum.GEMINI_OMNI,
            parent_media_item_id=99,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client

        # Mock Interaction response
        mock_interaction = MagicMock()
        mock_interaction.id = "interaction-abc"
        mock_step = MagicMock()
        mock_step.type = "model_output"
        mock_content = MagicMock()
        mock_content.type = "video"
        mock_content.data = "ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz"
        mock_content.mime_type = "video/mp4"
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction

        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            # Parent has NO interaction context in raw_data (triggers fallback)
            mock_parent_item = MediaItemModel(
                id=99,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/99.mp4"],
                thumbnail_uris=[],
                raw_data={},
            )
            mock_media_repo.get_by_id.side_effect = [mock_parent_item]

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/uploaded.mp4"
            )

            _process_video_in_background(
                media_item_id=1234,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            from src.common.schema.media_item_model import JobStatusEnum

            mock_media_repo.update.assert_called_once()
            mock_vertex_client.interactions.create.assert_called_once()
            call_args = mock_media_repo.update.call_args[0]
            update_dict = call_args[1]
            assert update_dict["status"] == JobStatusEnum.COMPLETED
            assert update_dict["gcs_uris"] == ["gs://bucket/uploaded.mp4"]
            assert update_dict["num_media"] == 1

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    def test_process_video_in_background_omni_content_blocked(
        self,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Test Omni Restricted",
            generation_model=GenerationModelEnum.GEMINI_OMNI,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client

        raw_error_str = "Error code: 400 - {'error': {'message': \"Unable to show the generated video. The output contains certain restricted individuals that violate Google's Responsible AI practices. Try rephrasing the prompt. If you think this was an error, send feedback.\", 'code': 'content_blocked'}}"
        mock_vertex_client.interactions.create.side_effect = Exception(
            raw_error_str
        )

        with patch(
            "src.videos.veo_service.MediaRepository"
        ) as mock_media_repo_class:
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            _process_video_in_background(
                media_item_id=1234,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            assert mock_vertex_client.interactions.create.call_count == 1
            mock_media_repo.update.assert_called_once()
            call_args = mock_media_repo.update.call_args[0]
            assert call_args[0] == 1234
            update_dict = call_args[1]
            assert update_dict["status"] == JobStatusEnum.FAILED
            # DB receives the complete raw exception string for developer insights
            assert update_dict["error_message"] == raw_error_str

            # MediaItemResponse automatically formats error_message for the frontend user
            from src.galleries.dto.gallery_response_dto import MediaItemResponse

            response_dto = MediaItemResponse(
                id=1234,
                workspace_id=1,
                user_email="test@user.com",
                mime_type="video/mp4",
                model=GenerationModelEnum.GEMINI_OMNI,
                aspect_ratio="16:9",
                status=JobStatusEnum.FAILED,
                error_message=raw_error_str,
                gcs_uris=[],
            )
            assert response_dto.error_message == (
                "Unable to show the generated video. The output contains "
                "certain restricted individuals that violate Google's Responsible "
                "AI practices. Try rephrasing the prompt. If you think this was an "
                "error, send feedback."
            )

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_omni_flash_9_16(
        self,
        mock_thumb,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            MediaItemModel,
            MimeTypeEnum,
            JobStatusEnum,
        )

        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="A model walking",
            generation_model=GenerationModelEnum.GEMINI_OMNI_FLASH_PREVIEW,
            aspect_ratio="9:16",
            resolution="1K",
            duration_seconds=4,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client

        mock_interaction = MagicMock()
        mock_interaction.id = "interaction-xyz"
        mock_step = MagicMock()
        mock_step.type = "model_output"
        mock_content = MagicMock()
        mock_content.type = "video"
        mock_content.data = "ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz"
        mock_content.mime_type = "video/mp4"
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction

        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/omni_flash_video.mp4"
            )

            _process_video_in_background(
                media_item_id=1234,
                request_dto=sample_dto,
                user_email="test@user.com",
            )

            mock_media_repo.update.assert_called_once()
            mock_vertex_client.interactions.create.assert_called_once()
            call_kwargs = mock_vertex_client.interactions.create.call_args[1]
            input_list = call_kwargs["input"]
            assert any(
                "9:16 vertical portrait format" in item.get("text", "")
                for item in input_list
                if item.get("type") == "text"
            )
            assert call_kwargs["response_format"] == {
                "type": "video",
                "duration": "4s",
                "aspect_ratio": "9:16",
            }
            assert call_kwargs["extra_body"] == {
                "generation_config": {"video_config": {"task": "text_to_video"}}
            }
            update_dict = mock_media_repo.update.call_args[0][1]
            assert update_dict["status"] == JobStatusEnum.COMPLETED
            assert update_dict["gcs_uris"] == [
                "gs://bucket/omni_flash_video.mp4"
            ]

    @pytest.mark.anyio
    async def test_start_video_generation_job_saves_asset_and_style_links_for_same_asset(
        self,
        veo_service,
        mock_media_repo,
        mock_source_asset_repo,
        sample_user,
    ):
        from src.common.schema.media_item_model import AssetRoleEnum
        from src.source_assets.schema.source_asset_model import (
            AssetScopeEnum,
            SourceAssetModel,
        )

        request_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Same asset, two roles",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            reference_images=[
                {"asset_id": 42, "reference_type": "ASSET"},
                {"asset_id": 42, "reference_type": "STYLE"},
                {"asset_id": 42, "reference_type": "ASSET"},
            ],
        )

        mock_source_asset_repo.get_by_id.return_value = SourceAssetModel(
            id=42,
            workspace_id=1,
            user_id=1,
            gcs_uri="gs://b/42.png",
            scope=AssetScopeEnum.PRIVATE,
        )

        async def _create(item):
            item.id = 778
            return item

        mock_media_repo.create.side_effect = _create

        from src.workspaces.generation_workspace import GenerationContext

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(1, 1, None)),
            ),
        ):
            await veo_service.start_video_generation_job(
                request_dto=request_dto,
                user=sample_user,
                executor=MagicMock(),
            )

        created_item = mock_media_repo.create.call_args.args[0]
        assert [(a.asset_id, a.role) for a in created_item.source_assets] == [
            (42, AssetRoleEnum.IMAGE_REFERENCE_ASSET),
            (42, AssetRoleEnum.IMAGE_REFERENCE_STYLE),
        ]

    @pytest.mark.anyio
    async def test_start_video_generation_job_persists_deduplicated_multi_video_refs(
        self,
        veo_service,
        mock_media_repo,
        mock_source_asset_repo,
        sample_user,
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            SourceMediaItemLink,
        )
        from src.source_assets.schema.source_asset_model import (
            AssetScopeEnum,
            SourceAssetModel,
        )

        request_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Multi video ingredients",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            reference_videos=[
                {"id": 10, "type": "source_asset"},
                {"id": 20, "type": "media_item", "index": 0},
                {"id": 30, "type": "source_asset"},
            ],
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=20,
                    media_index=0,
                    role=AssetRoleEnum.VIDEO_REFERENCE,
                )
            ],
        )

        mock_source_asset_repo.get_by_id.side_effect = lambda aid: {
            10: SourceAssetModel(
                id=10,
                workspace_id=1,
                user_id=1,
                gcs_uri="gs://b/10.mp4",
                scope=AssetScopeEnum.PRIVATE,
            ),
            30: SourceAssetModel(
                id=30,
                workspace_id=999,
                user_id=2,
                gcs_uri="gs://b/30.mp4",
                scope=AssetScopeEnum.SYSTEM,
            ),
        }.get(aid)
        mock_media_repo.get_by_id.return_value = MediaItemModel(
            id=20,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.VIDEO_MP4,
            model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            aspect_ratio="16:9",
            gcs_uris=["gs://b/20.mp4"],
            thumbnail_uris=[],
        )

        async def _create(item):
            item.id = 777
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()

        from src.workspaces.generation_workspace import GenerationContext

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(1, 1, None)),
            ),
        ):
            await veo_service.start_video_generation_job(
                request_dto=request_dto,
                user=sample_user,
                executor=mock_executor,
            )

        created_item = mock_media_repo.create.call_args.args[0]
        assert len(created_item.source_assets) == 2
        assert [a.asset_id for a in created_item.source_assets] == [10, 30]
        assert all(
            a.role == AssetRoleEnum.VIDEO_REFERENCE
            for a in created_item.source_assets
        )
        assert len(created_item.source_media_items) == 1
        assert created_item.source_media_items[0].media_item_id == 20

    @pytest.mark.anyio
    async def test_start_video_generation_job_rejects_cross_workspace_and_out_of_range_refs(
        self,
        veo_service,
        mock_media_repo,
        mock_source_asset_repo,
        sample_user,
    ):
        from src.source_assets.schema.source_asset_model import (
            AssetScopeEnum,
            SourceAssetModel,
        )

        mock_executor = MagicMock()

        # 1. Unauthorized cross-workspace private SourceAsset -> 403
        mock_source_asset_repo.get_by_id.return_value = SourceAssetModel(
            id=55,
            workspace_id=2,
            user_id=9,
            gcs_uri="gs://b/other.mp4",
            scope=AssetScopeEnum.PRIVATE,
        )
        dto_cross_asset = CreateVeoDto(
            workspace_id=1,
            prompt="Steal asset",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            reference_videos=[{"id": 55, "type": "source_asset"}],
        )
        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(
                    side_effect=HTTPException(
                        status_code=403, detail="Not a member"
                    )
                ),
            ),
            pytest.raises(HTTPException) as exc_asset,
        ):
            await veo_service.start_video_generation_job(
                request_dto=dto_cross_asset,
                user=sample_user,
                executor=mock_executor,
            )
        assert exc_asset.value.status_code == 403
        mock_media_repo.create.assert_not_called()

        # 2. Unauthorized cross-workspace MediaItem -> 403
        mock_media_repo.get_by_id.return_value = MediaItemModel(
            id=66,
            workspace_id=2,
            user_id=9,
            user_email="other@example.com",
            mime_type=MimeTypeEnum.VIDEO_MP4,
            model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            aspect_ratio="16:9",
            gcs_uris=["gs://b/other_media.mp4"],
            thumbnail_uris=[],
        )
        dto_cross_media = CreateVeoDto(
            workspace_id=1,
            prompt="",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            source_video_asset_id={"id": 66, "type": "media_item", "index": 0},
        )
        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(
                    side_effect=HTTPException(
                        status_code=403, detail="Not a member"
                    )
                ),
            ),
            pytest.raises(HTTPException) as exc_media,
        ):
            await veo_service.start_video_generation_job(
                request_dto=dto_cross_media,
                user=sample_user,
                executor=mock_executor,
            )
        assert exc_media.value.status_code == 403

        # 3. Same-workspace MediaItem with out-of-range clip index -> 400
        mock_media_repo.get_by_id.return_value = MediaItemModel(
            id=77,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.VIDEO_MP4,
            model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            aspect_ratio="16:9",
            gcs_uris=["gs://b/only_one_clip.mp4"],
            thumbnail_uris=[],
        )
        dto_bad_idx = CreateVeoDto(
            workspace_id=1,
            prompt="",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            source_video_asset_id={"id": 77, "type": "media_item", "index": 3},
        )
        with pytest.raises(HTTPException) as exc_idx:
            await veo_service.start_video_generation_job(
                request_dto=dto_bad_idx,
                user=sample_user,
                executor=mock_executor,
            )
        assert exc_idx.value.status_code == 400

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_omni_multi_video_refs_and_extend(
        self,
        mock_thumb,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            MediaItemModel,
            MimeTypeEnum,
            SourceMediaItemLink,
        )

        # 1. Multi-video Ingredients to Video (deduplicating duplicate media_item)
        r2v_dto = CreateVeoDto(
            workspace_id=1,
            prompt="Combine clips",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            aspect_ratio="16:9",
            duration_seconds=8,
            reference_videos=[
                {"id": 11, "type": "source_asset"},
                {"id": 22, "type": "media_item", "index": 0},
            ],
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=22,
                    media_index=0,
                    role=AssetRoleEnum.VIDEO_REFERENCE,
                )
            ],
        )

        # 2. Extend Video with empty prompt + sticky parent_media_item_id + clip index=1 must run Turn 1 extend on clip 1
        extend_dto = CreateVeoDto(
            workspace_id=1,
            prompt="",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            aspect_ratio="16:9",
            duration_seconds=8,
            source_video_asset_id={"id": 33, "type": "media_item", "index": 1},
            parent_media_item_id=33,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client
        mock_interaction = MagicMock()
        mock_interaction.id = "interaction-12"
        mock_step = MagicMock()
        mock_step.type = "model_output"
        mock_content = MagicMock()
        mock_content.type = "video"
        mock_content.data = "ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz"
        mock_content.mime_type = "video/mp4"
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository"
            ) as mock_source_repo_class,
            patch("src.videos.veo_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_source_repo = AsyncMock()
            mock_source_repo_class.return_value = mock_source_repo

            asset_11 = MagicMock()
            asset_11.gcs_uri = "gs://b/asset_11.mp4"
            asset_11.workspace_id = 1
            asset_11.mime_type = "video/mp4"
            mock_source_repo.get_by_id.return_value = asset_11

            media_22 = MediaItemModel(
                id=22,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/media_22.mp4"],
                thumbnail_uris=[],
            )
            media_33 = MediaItemModel(
                id=33,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/source_33_0.mp4", "gs://b/source_33_1.mp4"],
                thumbnail_uris=[],
                raw_data={
                    "interaction_id": "prev-1",
                    "signature": "sig-1",
                    "interactions": [
                        {"interaction_id": "prev-1", "signature": "sig-1"}
                    ],
                },
            )
            mock_media_repo.get_by_id.side_effect = lambda item_id: {
                22: media_22,
                33: media_33,
            }.get(item_id)

            mock_gcs_service = MagicMock()
            mock_gcs_class.return_value = mock_gcs_service
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/out.mp4"
            )

            _process_video_in_background(
                media_item_id=2001,
                request_dto=r2v_dto,
                user_email="test@user.com",
            )
            r2v_kwargs = mock_vertex_client.interactions.create.call_args[1]
            video_uris = [
                item["uri"]
                for item in r2v_kwargs["input"]
                if item.get("type") == "video"
            ]
            assert video_uris == [
                "gs://b/media_22.mp4",
                "gs://b/asset_11.mp4",
            ]
            assert r2v_kwargs["extra_body"] == {
                "generation_config": {
                    "video_config": {"task": "reference_to_video"}
                }
            }

            mock_vertex_client.interactions.create.reset_mock()
            _process_video_in_background(
                media_item_id=2002,
                request_dto=extend_dto,
                user_email="test@user.com",
            )
            ext_kwargs = mock_vertex_client.interactions.create.call_args[1]
            assert "previous_interaction_id" not in ext_kwargs
            assert ext_kwargs["extra_body"] == {
                "generation_config": {"video_config": {"task": "extend"}}
            }
            assert ext_kwargs["response_format"] == {
                "type": "video",
                "duration": "8s",
            }
            assert "aspect_ratio" not in ext_kwargs["response_format"]
            assert ext_kwargs["input"] == [
                {
                    "type": "text",
                    "text": "Continue the video seamlessly.",
                },
                {
                    "type": "video",
                    "mime_type": "video/mp4",
                    "uri": "gs://b/source_33_1.mp4",
                },
            ]

            mock_vertex_client.interactions.create.reset_mock()
            prompted_extend_dto = extend_dto.model_copy(
                update={"prompt": "Continue camera dolly forward"}
            )
            _process_video_in_background(
                media_item_id=2003,
                request_dto=prompted_extend_dto,
                user_email="test@user.com",
            )
            prompted_ext_kwargs = (
                mock_vertex_client.interactions.create.call_args[1]
            )
            assert prompted_ext_kwargs["response_format"] == {
                "type": "video",
                "duration": "8s",
            }
            assert prompted_ext_kwargs["input"] == [
                {
                    "type": "text",
                    "text": "Continue camera dolly forward",
                },
                {
                    "type": "video",
                    "mime_type": "video/mp4",
                    "uri": "gs://b/source_33_1.mp4",
                },
            ]

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_turn2_with_extra_refs_runs_turn1_r2v(
        self,
        mock_thumb,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            MediaItemModel,
            MimeTypeEnum,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client
        mock_interaction = MagicMock()
        mock_interaction.id = "interaction-t1-r2v"
        mock_step = MagicMock()
        mock_step.type = "model_output"
        mock_content = MagicMock()
        mock_content.type = "video"
        mock_content.data = "ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz"
        mock_content.mime_type = "video/mp4"
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository"
            ) as mock_source_repo_class,
            patch("src.videos.veo_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_source_repo = AsyncMock()
            mock_source_repo_class.return_value = mock_source_repo
            mock_gcs_class.return_value.upload_file_to_gcs.return_value = (
                "gs://bucket/out.mp4"
            )

            asset_img = MagicMock()
            asset_img.gcs_uri = "gs://b/logo.png"
            asset_img.workspace_id = 1
            asset_img.mime_type = "image/png"
            mock_source_repo.get_by_id.return_value = asset_img

            media_33 = MediaItemModel(
                id=33,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/source_33_0.mp4"],
                thumbnail_uris=[],
                raw_data={
                    "interaction_id": "prev-1",
                    "signature": "sig-1",
                    "interactions": [
                        {"interaction_id": "prev-1", "signature": "sig-1"}
                    ],
                },
            )
            mock_media_repo.get_by_id.return_value = media_33

            turn2_plus_img_dto = CreateVeoDto(
                workspace_id=1,
                prompt="Add this logo to the scene",
                generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                duration_seconds=8,
                parent_media_item_id=33,
                reference_images=[{"asset_id": 91, "reference_type": "ASSET"}],
            )
            _process_video_in_background(
                media_item_id=2003,
                request_dto=turn2_plus_img_dto,
                user_email="test@user.com",
            )
            t2_fallback_kwargs = (
                mock_vertex_client.interactions.create.call_args[1]
            )
            assert "previous_interaction_id" not in t2_fallback_kwargs
            assert t2_fallback_kwargs["extra_body"] == {
                "generation_config": {
                    "video_config": {"task": "reference_to_video"}
                }
            }
            input_uris = [
                item.get("uri")
                for item in t2_fallback_kwargs["input"]
                if "uri" in item
            ]
            assert "gs://b/logo.png" in input_uris
            assert "gs://b/source_33_0.mp4" in input_uris

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_fails_cleanly_on_invalid_source_video(
        self,
        mock_thumb,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            JobStatusEnum,
            MediaItemModel,
            MimeTypeEnum,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client

        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GcsService"),
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            media_33 = MediaItemModel(
                id=33,
                workspace_id=1,
                user_id=1,
                user_email="t@t.com",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                gcs_uris=["gs://b/source_33_0.mp4", "gs://b/source_33_1.mp4"],
                thumbnail_uris=[],
                raw_data={
                    "interaction_id": "prev-1",
                    "signature": "sig-1",
                    "interactions": [
                        {"interaction_id": "prev-1", "signature": "sig-1"}
                    ],
                },
            )
            mock_media_repo.get_by_id.return_value = media_33

            bad_extend_dto = CreateVeoDto(
                workspace_id=1,
                prompt="Extend this clip",
                generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                duration_seconds=8,
                source_video_asset_id={
                    "id": 33,
                    "type": "media_item",
                    "index": 9,
                },
                parent_media_item_id=33,
            )
            _process_video_in_background(
                media_item_id=2004,
                request_dto=bad_extend_dto,
                user_email="test@user.com",
            )
            mock_vertex_client.interactions.create.assert_not_called()
            failed_update = mock_media_repo.update.call_args[0][1]
            assert failed_update["status"] == JobStatusEnum.FAILED
            assert "Could not resolve source video" in (
                failed_update.get("error_message") or ""
            )

    @patch("src.database.WorkerDatabase")
    @patch("src.multimodal.gemini_service.GeminiModelSetup.init")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_applies_brand_guidelines_without_enhance_prompt(
        self,
        mock_thumb,
        mock_genai_init,
        mock_gemini_model_init,
        mock_worker_db_class,
    ):
        sample_dto = CreateVeoDto(
            workspace_id=10,
            context_workspace_id=20,
            prompt="A modern desk lamp in motion",
            generation_model=GenerationModelEnum.VEO_3_QUALITY,
            aspect_ratio="16:9",
            duration_seconds=5,
            use_brand_guidelines=True,
            enhance_prompt=False,
            metadata_generation_model=None,
        )

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        mock_client = MagicMock()
        mock_genai_init.return_value = mock_client
        mock_gemini_model_init.return_value = MagicMock()

        from src.config.config_service import config_service as cfg

        mock_generated_video = MagicMock()
        mock_generated_video.video.uri = (
            f"gs://{cfg.GENMEDIA_BUCKET}/output_0.mp4"
        )
        mock_operation = MagicMock(done=True, error=None)
        mock_operation.response.generated_videos = [mock_generated_video]
        mock_client.models.generate_videos.return_value = mock_operation
        mock_client.operations.get.return_value = mock_operation
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        mock_guideline = MagicMock(
            visual_style_summary="Warm cinematic editorial lighting",
            tone_of_voice_summary="Confident minimalist",
        )
        mock_brand_repo = AsyncMock()
        mock_brand_repo.query.return_value = MagicMock(data=[mock_guideline])

        with (
            patch("src.videos.veo_service.MediaRepository") as mock_media_cls,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch(
                "src.brand_guidelines.repository.brand_guideline_repository.BrandGuidelineRepository",
                return_value=mock_brand_repo,
            ),
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
            patch(
                "src.multimodal.gemini_service.GeminiService.generate_structured_prompt"
            ) as mock_structured,
        ):
            mock_media_repo = AsyncMock()
            mock_media_cls.return_value = mock_media_repo

            mock_gcs_service = MagicMock()
            mock_gcs_cls.return_value = mock_gcs_service
            mock_gcs_service.download_from_gcs.return_value = "/tmp/local.mp4"
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/thumb.png"
            )

            _process_video_in_background(
                media_item_id=126,
                request_dto=sample_dto,
                user_email="user@example.com",
            )

        mock_structured.assert_not_called()
        mock_brand_repo.query.assert_awaited_once()
        assert mock_brand_repo.query.call_args.kwargs["workspace_id"] == 20
        assert mock_brand_repo.query.call_args.args[0].workspace_id == 20

        gen_prompt = mock_client.models.generate_videos.call_args.kwargs[
            "prompt"
        ]
        saved_prompt = mock_media_repo.update.call_args.args[1]["prompt"]
        for actual in (gen_prompt, saved_prompt):
            assert actual.startswith(
                "Follow these brand guidelines when generating:"
            )
            assert "Warm cinematic editorial lighting" in actual
            assert "Confident minimalist" in actual
            assert actual.endswith("\n---\n\nA modern desk lamp in motion")

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.multimodal.gemini_service.GeminiModelSetup.init")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_omni_9_16_brand_guidelines_preserves_directive(
        self,
        mock_thumb,
        mock_gemini_init,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import MimeTypeEnum

        mock_gemini_init.return_value = MagicMock()
        sample_dto = CreateVeoDto(
            workspace_id=10,
            context_workspace_id=20,
            prompt="A sleek ceramic mug",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            aspect_ratio="9:16",
            duration_seconds=5,
            enhance_prompt=False,
            use_brand_guidelines=True,
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client
        mock_interaction = MagicMock(id="interaction-916")
        mock_step = MagicMock(type="model_output")
        mock_content = MagicMock(
            type="video",
            data="ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz",
            mime_type=MimeTypeEnum.VIDEO_MP4,
        )
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        mock_guideline = MagicMock(
            visual_style_summary="Warm portrait photography",
            tone_of_voice_summary="",
        )
        mock_brand_repo = AsyncMock()
        mock_brand_repo.query.return_value = MagicMock(data=[mock_guideline])

        brand_repo_target = (
            "src.brand_guidelines.repository."
            "brand_guideline_repository.BrandGuidelineRepository"
        )
        structured_target = (
            "src.multimodal.gemini_service."
            "GeminiService.generate_structured_prompt"
        )
        with (
            patch("src.videos.veo_service.MediaRepository") as mock_media_cls,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch(brand_repo_target, return_value=mock_brand_repo),
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
            patch(structured_target) as mock_structured,
        ):
            mock_media_repo = AsyncMock()
            mock_media_cls.return_value = mock_media_repo
            mock_gcs_service = MagicMock()
            mock_gcs_cls.return_value = mock_gcs_service
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/thumb.png"
            )

            _process_video_in_background(
                media_item_id=127,
                request_dto=sample_dto,
                user_email="user@example.com",
            )

        mock_structured.assert_not_called()
        call_kwargs = mock_vertex_client.interactions.create.call_args.kwargs
        omni_text = call_kwargs["input"][0]["text"]
        assert omni_text.startswith(
            "Follow these brand guidelines when generating:"
        )
        assert "Warm portrait photography" in omni_text
        assert omni_text.endswith(
            "\n---\n\nA sleek ceramic mug\n"
            "Aspect ratio: 9:16 vertical portrait format. Resolution: 720p."
        )

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch("src.multimodal.gemini_service.GeminiModelSetup.init")
    @patch("src.videos.veo_service.generate_thumbnail")
    def test_process_video_in_background_empty_extension_with_brand_guidelines(
        self,
        mock_thumb,
        mock_gemini_init,
        mock_omni_client_init,
        mock_worker_db_class,
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            MimeTypeEnum,
            SourceMediaItemLink,
        )

        mock_gemini_init.return_value = MagicMock()
        sample_dto = CreateVeoDto(
            workspace_id=1,
            prompt="",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            aspect_ratio="16:9",
            duration_seconds=5,
            enhance_prompt=False,
            use_brand_guidelines=True,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=33,
                    media_index=0,
                    role=AssetRoleEnum.VIDEO_EXTENSION_SOURCE,
                ),
            ],
        )

        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        mock_vertex_client = MagicMock()
        mock_omni_client_init.return_value = mock_vertex_client
        mock_interaction = MagicMock(id="interaction-ext")
        mock_step = MagicMock(type="model_output")
        mock_content = MagicMock(
            type="video",
            data="ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz",
            mime_type=MimeTypeEnum.VIDEO_MP4,
        )
        mock_step.content = [mock_content]
        mock_interaction.steps = [mock_step]
        mock_vertex_client.interactions.create.return_value = mock_interaction
        mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

        mock_guideline = MagicMock(
            visual_style_summary="Crisp natural daylight",
            tone_of_voice_summary="",
        )
        mock_brand_repo = AsyncMock()
        mock_brand_repo.query.return_value = MagicMock(data=[mock_guideline])

        brand_repo_target = (
            "src.brand_guidelines.repository."
            "brand_guideline_repository.BrandGuidelineRepository"
        )
        structured_target = (
            "src.multimodal.gemini_service."
            "GeminiService.generate_structured_prompt"
        )
        with (
            patch("src.videos.veo_service.MediaRepository") as mock_media_cls,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch(brand_repo_target, return_value=mock_brand_repo),
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
            patch(structured_target) as mock_structured,
        ):
            mock_media_repo = AsyncMock()
            mock_media_cls.return_value = mock_media_repo
            mock_media_repo.get_by_id.return_value = _build_video_media_item(33)
            mock_gcs_service = MagicMock()
            mock_gcs_cls.return_value = mock_gcs_service
            mock_gcs_service.upload_file_to_gcs.return_value = (
                "gs://bucket/thumb.png"
            )

            _process_video_in_background(
                media_item_id=128,
                request_dto=sample_dto,
                user_email="user@example.com",
            )

        mock_structured.assert_not_called()
        call_kwargs = mock_vertex_client.interactions.create.call_args.kwargs
        omni_text = call_kwargs["input"][0]["text"]
        saved_prompt = mock_media_repo.update.call_args.args[1]["prompt"]
        for actual in (omni_text, saved_prompt):
            assert actual.startswith(
                "Follow these brand guidelines when generating:"
            )
            assert "Crisp natural daylight" in actual
            assert actual.endswith("\n---\n\nContinue the video seamlessly.")

    def test_process_video_in_background_empty_extension_without_guidelines_preserves_empty_prompt(
        self,
    ):
        from src.config.config_service import config_service as cfg

        db_cls = MagicMock()
        db_cls.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        op = MagicMock(done=True, error=None)
        op.response.generated_videos = [
            MagicMock(video=MagicMock(uri=f"gs://{cfg.GENMEDIA_BUCKET}/o.mp4"))
        ]
        client = MagicMock()
        client.models.generate_videos.return_value = op
        client.operations.get.return_value = op
        media_repo = AsyncMock()
        media_repo.get_by_id.return_value = _build_video_media_item(5)
        brand_repo = AsyncMock()
        brand_repo.query.return_value = MagicMock(data=[])
        gcs = MagicMock()
        gcs.download_from_gcs.return_value = "/tmp/local.mp4"
        gcs.upload_file_to_gcs.return_value = "gs://b/t.png"
        dto = CreateVeoDto(
            workspace_id=1,
            prompt="",
            generation_model=GenerationModelEnum.VEO_3_1_GENERATE_001,
            enhance_prompt=False,
            use_brand_guidelines=True,
            source_video_asset_id={"id": 5, "type": "media_item"},
        )
        bg_path = "src.brand_guidelines.repository.brand_guideline_repository.BrandGuidelineRepository"
        with (
            patch("src.database.WorkerDatabase", db_cls),
            patch("src.multimodal.gemini_service.GeminiModelSetup.init"),
            patch.multiple(
                "src.videos.veo_service",
                GenAIModelSetup=MagicMock(
                    get_regional_client=MagicMock(return_value=client),
                    resolve_regional_location=MagicMock(
                        return_value="us-central1"
                    ),
                ),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(),
                GcsService=MagicMock(return_value=gcs),
                generate_thumbnail=MagicMock(return_value="/tmp/t/thumb.png"),
                shutil=MagicMock(),
            ),
            patch(bg_path, return_value=brand_repo),
        ):
            _process_video_in_background(
                media_item_id=129,
                request_dto=dto,
                user_email="user@example.com",
            )
        assert client.models.generate_videos.call_args.kwargs["prompt"] == ""
        assert media_repo.update.call_args.args[1]["prompt"] == ""


def _build_video_media_item(item_id: int, **overrides) -> MediaItemModel:
    """Builds a same-workspace video MediaItem, applying unvalidated overrides."""
    media_item = MediaItemModel(
        id=item_id,
        workspace_id=1,
        user_id=1,
        user_email="t@t.com",
        mime_type=MimeTypeEnum.VIDEO_MP4,
        model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
        aspect_ratio="16:9",
        gcs_uris=[f"gs://b/source_{item_id}_0.mp4"],
        thumbnail_uris=[],
    )
    return media_item.model_copy(update=overrides)


class TestBelongsToWorkspace:
    """Tests for the workspace ownership helper."""

    def test_returns_false_when_workspace_id_is_none(self):

        obj = SimpleNamespace(workspace_id=None)
        assert _belongs_to_workspace(obj, 1) is False

    def test_returns_false_when_workspace_id_attribute_missing(self):

        obj = SimpleNamespace()
        assert _belongs_to_workspace(obj, 1) is False

    def test_returns_true_when_workspace_id_matches(self):

        obj = SimpleNamespace(workspace_id=1)
        assert _belongs_to_workspace(obj, 1) is True

    def test_returns_false_when_workspace_id_differs(self):

        obj = SimpleNamespace(workspace_id=2)
        assert _belongs_to_workspace(obj, 1) is False

    def test_system_scope_bypasses_when_allowed(self):
        from src.source_assets.schema.source_asset_model import AssetScopeEnum

        obj = SimpleNamespace(workspace_id=None, scope=AssetScopeEnum.SYSTEM)
        assert _belongs_to_workspace(obj, 1, allow_system_scope=True) is True

    def test_system_scope_without_flag_and_no_workspace_is_rejected(self):
        from src.source_assets.schema.source_asset_model import AssetScopeEnum

        obj = SimpleNamespace(workspace_id=None, scope=AssetScopeEnum.SYSTEM)
        assert _belongs_to_workspace(obj, 1) is False


class TestValidateWorkspaceReferencesRejectsDeletedMedia:
    """Soft-deleted media items must be treated as not found before queueing."""

    DELETED_AT = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)

    async def _assert_not_found(
        self, veo_service, mock_media_repo, sample_user, item_id, dto
    ):
        mock_media_repo.get_by_id.return_value = _build_video_media_item(
            item_id, deleted_at=self.DELETED_AT
        )
        with pytest.raises(HTTPException) as exc_info:
            await veo_service._validate_workspace_references(
                dto, user=sample_user
            )
        error = exc_info.value
        assert error.status_code == 404
        assert error.detail == f"Media item {item_id} not found."

    @pytest.mark.anyio
    async def test_rejects_deleted_start_image_media_item(
        self, veo_service, mock_media_repo, sample_user
    ):
        dto = CreateVeoDto(
            workspace_id=1,
            prompt="p",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            start_image_asset_id={"id": 41, "type": "media_item", "index": 0},
        )
        await self._assert_not_found(
            veo_service, mock_media_repo, sample_user, 41, dto
        )

    @pytest.mark.anyio
    async def test_rejects_deleted_reference_video_media_item(
        self, veo_service, mock_media_repo, sample_user
    ):
        dto = CreateVeoDto(
            workspace_id=1,
            prompt="p",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            reference_videos=[{"id": 42, "type": "media_item", "index": 0}],
        )
        await self._assert_not_found(
            veo_service, mock_media_repo, sample_user, 42, dto
        )

    @pytest.mark.anyio
    async def test_rejects_deleted_source_media_item_link(
        self, veo_service, mock_media_repo, sample_user
    ):
        dto = CreateVeoDto(
            workspace_id=1,
            prompt="p",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            source_media_items=[
                {
                    "media_item_id": 43,
                    "media_index": 0,
                    "role": "video_reference",
                }
            ],
        )
        await self._assert_not_found(
            veo_service, mock_media_repo, sample_user, 43, dto
        )

    @pytest.mark.anyio
    async def test_rejects_deleted_parent_media_item(
        self, veo_service, mock_media_repo, sample_user
    ):
        dto = CreateVeoDto(
            workspace_id=1,
            prompt="p",
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            parent_media_item_id=44,
        )
        await self._assert_not_found(
            veo_service, mock_media_repo, sample_user, 44, dto
        )


class TestWorkerRejectsInvalidReferenceVideoMediaItems:
    """The background worker must fail jobs whose reference video is unusable."""

    def _run_worker_with_reference_item(self, mock_worker_db_class, item):
        """Runs the worker and returns (omni client mock, list of updates)."""
        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        with (
            patch(
                "src.videos.veo_service.GenAIModelSetup.get_omni_client"
            ) as mock_omni_client_init,
            patch(
                "src.videos.veo_service.generate_thumbnail",
                return_value="/tmp/thumbnails/thumb.png",
            ),
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GcsService"),
        ):
            mock_content = MagicMock()
            mock_content.type = "video"
            mock_content.data = "ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz"
            mock_content.mime_type = "video/mp4"
            mock_step = MagicMock()
            mock_step.type = "model_output"
            mock_step.content = [mock_content]
            mock_interaction = MagicMock()
            mock_interaction.id = "interaction-ref"
            mock_interaction.steps = [mock_step]
            mock_vertex_client = MagicMock()
            mock_vertex_client.interactions.create.return_value = (
                mock_interaction
            )
            mock_omni_client_init.return_value = mock_vertex_client
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_media_repo.get_by_id.return_value = item

            dto = CreateVeoDto(
                workspace_id=1,
                prompt="Use this reference",
                generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                duration_seconds=8,
                reference_videos=[
                    {"id": item.id, "type": "media_item", "index": 0}
                ],
            )
            _process_video_in_background(
                media_item_id=3001,
                request_dto=dto,
                user_email="test@user.com",
            )
            updates = [
                call[0][1] for call in mock_media_repo.update.call_args_list
            ]
            return mock_vertex_client, updates

    def _assert_failed_on_reference(self, mock_worker_db_class, item):
        from src.common.schema.media_item_model import JobStatusEnum

        vertex_client, updates = self._run_worker_with_reference_item(
            mock_worker_db_class, item
        )
        vertex_client.interactions.create.assert_not_called()
        failed_update = updates[-1]
        assert failed_update["status"] == JobStatusEnum.FAILED
        error_message = failed_update.get("error_message") or ""
        assert f"Reference video media_item {item.id}" in error_message
        assert "missing or outside workspace" in error_message

    @patch("src.database.WorkerDatabase")
    def test_valid_reference_media_item_reaches_generation(
        self, mock_worker_db_class
    ):
        item = _build_video_media_item(50)
        vertex_client, updates = self._run_worker_with_reference_item(
            mock_worker_db_class, item
        )
        vertex_client.interactions.create.assert_called()
        error_messages = [u.get("error_message") or "" for u in updates]
        assert not any(
            "Reference video media_item" in message
            for message in error_messages
        )

    @patch("src.database.WorkerDatabase")
    def test_fails_job_when_reference_media_item_has_no_workspace(
        self, mock_worker_db_class
    ):
        item = _build_video_media_item(51, workspace_id=None)
        self._assert_failed_on_reference(mock_worker_db_class, item)

    @patch("src.database.WorkerDatabase")
    def test_fails_job_when_reference_media_item_is_soft_deleted(
        self, mock_worker_db_class
    ):
        item = _build_video_media_item(
            52,
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
        )
        self._assert_failed_on_reference(mock_worker_db_class, item)


class TestConcatenationRejectsDeletedMediaItems:
    """Soft-deleted media items must be treated as missing when concatenating."""

    DELETED_AT = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)

    def _build_request(self) -> ConcatenateVideosDto:
        return ConcatenateVideosDto(
            workspace_id=1,
            name="Concat Video",
            inputs=[
                ConcatenationInput(type="media_item", id=61),
                ConcatenationInput(type="media_item", id=62),
            ],
        )

    @pytest.mark.anyio
    async def test_start_job_rejects_deleted_media_item_as_not_found(
        self, veo_service, mock_media_repo, sample_user
    ):
        mock_media_repo.get_by_id.return_value = _build_video_media_item(
            61, deleted_at=self.DELETED_AT
        )
        mock_media_repo.create.return_value = _build_video_media_item(4000)
        with pytest.raises(HTTPException) as exc_info:
            await veo_service.start_video_concatenation_job(
                request_dto=self._build_request(),
                user=sample_user,
                executor=MagicMock(),
            )
        error = exc_info.value
        assert error.status_code == 400
        assert error.detail == "MediaItem '61' not found or is not a video."
        mock_media_repo.create.assert_not_called()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    def test_worker_fails_job_when_media_item_is_deleted(
        self, mock_concat, mock_worker_db_class
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GcsService"),
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_media_repo.get_by_id.return_value = _build_video_media_item(
                61, deleted_at=self.DELETED_AT
            )
            _process_video_concatenation_in_background(
                media_item_id=4001,
                request_dto=self._build_request(),
            )
            mock_concat.assert_not_called()
            failed_update = mock_media_repo.update.call_args[0][1]
            assert failed_update["status"] == JobStatusEnum.FAILED
            assert "MediaItem '61' not found" in (
                failed_update.get("error_message") or ""
            )


class TestVeoPrivateFirstAndWorkerCrossWorkspace:
    """Private-first workspace routing and cross-workspace worker access."""

    @pytest.mark.anyio
    async def test_shared_workspace_routes_generation_and_concat_to_personal(
        self,
        veo_service,
        mock_media_repo,
        sample_user,
    ):
        from src.workspaces.generation_workspace import GenerationContext

        mock_item = _build_video_media_item(1, workspace_id=30)
        mock_media_repo.get_by_id.return_value = mock_item

        async def _create(item):
            item.id = 880
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ) as ensure_refs,
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 30, 5)),
            ),
            patch(
                "src.videos.veo_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(None, None, 1, None)
                ),
            ),
        ):
            gen_res = await veo_service.start_video_generation_job(
                request_dto=CreateVeoDto(
                    workspace_id=30,
                    prompt="Cross-workspace video",
                    generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                    start_image_asset_id={
                        "id": 1,
                        "type": "media_item",
                        "index": 0,
                    },
                ),
                user=sample_user,
                executor=mock_executor,
            )
            assert gen_res.workspace_id == 10
            assert gen_res.folder_id == 5
            submitted_gen = mock_executor.submit.call_args.kwargs["request_dto"]
            assert submitted_gen.workspace_id == 10
            assert submitted_gen.context_workspace_id == 30
            ensure_refs.assert_awaited()

            mock_media_repo.get_by_id.side_effect = [mock_item, mock_item]
            concat_res = await veo_service.start_video_concatenation_job(
                request_dto=ConcatenateVideosDto(
                    workspace_id=30,
                    name="Concat cross-ws",
                    inputs=[
                        ConcatenationInput(type="media_item", id=1),
                        ConcatenationInput(type="media_item", id=2),
                    ],
                ),
                user=sample_user,
                executor=mock_executor,
            )
            assert concat_res.workspace_id == 10
            assert (
                mock_executor.submit.call_args.kwargs[
                    "request_dto"
                ].workspace_id
                == 10
            )

    @pytest.mark.parametrize(
        ("item_ws", "ctx_ws", "auth_succeeds", "expect_success"),
        [
            (30, 30, False, True),
            (40, 30, True, True),
            (40, 30, False, False),
        ],
        ids=[
            "context-workspace-allowed",
            "third-workspace-authorized",
            "third-workspace-denied",
        ],
    )
    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_omni_client")
    @patch(
        "src.videos.veo_service.generate_thumbnail",
        return_value="/tmp/thumbnails/thumb.png",
    )
    def test_worker_cross_workspace_reference_authorization(
        self,
        _mock_thumb,
        mock_omni_init,
        mock_worker_db_class,
        item_ws,
        ctx_ws,
        auth_succeeds,
        expect_success,
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        mock_content = MagicMock(
            type="video",
            data="ZmFrZS1vbW5pLXZpZGVvLWJ5dGVz",
            mime_type="video/mp4",
        )
        mock_interaction = MagicMock(
            id="interaction-ref",
            steps=[MagicMock(type="model_output", content=[mock_content])],
        )
        mock_client = MagicMock()
        mock_client.interactions.create.return_value = mock_interaction
        mock_omni_init.return_value = mock_client

        auth_mock = (
            AsyncMock(return_value=None)
            if auth_succeeds
            else AsyncMock(side_effect=HTTPException(status_code=403))
        )

        with (
            patch("src.videos.veo_service.MediaRepository") as media_repo_cls,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GcsService"),
            patch("src.videos.veo_service.UserRepository") as user_repo_cls,
            patch("src.videos.veo_service.WorkspaceAuth") as ws_auth_cls,
        ):
            media_repo = AsyncMock()
            media_repo.get_by_id.return_value = _build_video_media_item(
                50, workspace_id=item_ws
            )
            media_repo_cls.return_value = media_repo
            user_repo_cls.return_value.get_by_email = AsyncMock(
                return_value=UserModel(
                    id=1, email="test@user.com", name="Tester", roles=["user"]
                )
            )
            ws_auth_cls.return_value.authorize = auth_mock

            dto = CreateVeoDto(
                workspace_id=10,
                context_workspace_id=ctx_ws,
                prompt="Cross-workspace worker test",
                generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
                aspect_ratio="16:9",
                duration_seconds=8,
                reference_videos=[{"id": 50, "type": "media_item", "index": 0}],
            )
            _process_video_in_background(
                media_item_id=3005,
                request_dto=dto,
                user_email="test@user.com",
            )

        last_update = media_repo.update.call_args_list[-1].args[1]
        if expect_success:
            assert last_update["status"] == JobStatusEnum.COMPLETED
        else:
            assert last_update["status"] == JobStatusEnum.FAILED
            assert "Reference video media_item 50" in (
                last_update.get("error_message") or ""
            )


class TestVeoServiceRevisionLineage:
    """Behavioral tests for video revision lineage scoping and inheritance."""

    @pytest.mark.anyio
    async def test_video_generation_limits_implicit_lineage_to_extensions(
        self, veo_service, mock_media_repo, sample_user
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            SourceMediaItemLink,
        )
        from src.workspaces.generation_workspace import GenerationContext

        captured: list[MediaItemModel] = []
        mock_media_repo.get_by_id.return_value = _build_video_media_item(
            50, workspace_id=10
        )

        async def _create(item: MediaItemModel) -> MediaItemModel:
            captured.append(item)
            item.id = 700
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()

        # Non-extension frame/reference must pass source_media_items=None
        dto_start_frame = CreateVeoDto(
            workspace_id=10,
            prompt="Animate start frame",
            generation_model=GenerationModelEnum.VEO_3_QUALITY,
            start_image_asset_id={"id": 50, "type": "media_item", "index": 0},
        )
        # Video extension source must forward source_media_items to lineage
        dto_extension = CreateVeoDto(
            workspace_id=10,
            prompt="Extend shot",
            generation_model=GenerationModelEnum.VEO_3_1_GENERATE_001,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=50,
                    media_index=0,
                    role=AssetRoleEnum.VIDEO_EXTENSION_SOURCE,
                )
            ],
        )

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, 5)),
            ),
            patch(
                "src.videos.veo_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(
                        revision_root_id=40,
                        revision_parent_id=50,
                        revision_number=2,
                        inherited_folder_id=77,
                    )
                ),
            ) as mock_lineage,
        ):
            await veo_service.start_video_generation_job(
                request_dto=dto_start_frame,
                user=sample_user,
                executor=mock_executor,
            )
            assert mock_lineage.await_args.kwargs["source_media_items"] is None

            await veo_service.start_video_generation_job(
                request_dto=dto_extension,
                user=sample_user,
                executor=mock_executor,
            )
            ext_sources = mock_lineage.await_args.kwargs["source_media_items"]
            assert [s.media_item_id for s in ext_sources] == [50]

        assert captured[1].revision_root_id == 40
        assert captured[1].revision_number == 2
        assert captured[1].folder_id == 77

    @pytest.mark.anyio
    async def test_video_concatenation_validates_and_applies_parent_lineage(
        self, veo_service, mock_media_repo, sample_user
    ):
        from src.workspaces.generation_workspace import GenerationContext

        captured: list[MediaItemModel] = []
        mock_item = _build_video_media_item(1, workspace_id=10)
        mock_media_repo.get_by_id.return_value = mock_item

        async def _create(item: MediaItemModel) -> MediaItemModel:
            captured.append(item)
            item.id = 701
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ) as ensure_refs,
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.videos.veo_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(
                        revision_root_id=88,
                        revision_parent_id=99,
                        revision_number=3,
                        inherited_folder_id=21,
                    )
                ),
            ) as mock_lineage,
        ):
            res = await veo_service.start_video_concatenation_job(
                request_dto=ConcatenateVideosDto(
                    workspace_id=10,
                    name="Concat v3",
                    parent_media_item_id=99,
                    inputs=[
                        ConcatenationInput(type="media_item", id=1),
                        ConcatenationInput(type="media_item", id=2),
                    ],
                ),
                user=sample_user,
                executor=mock_executor,
            )

        assert res.id == 701
        assert ensure_refs.await_args.kwargs["media_item_ids"] == [1, 2, 99]
        assert mock_lineage.await_args.kwargs["explicit_parent_id"] == 99
        assert captured[0].revision_root_id == 88
        assert captured[0].revision_number == 3
        assert captured[0].folder_id == 21


class TestConcatenationWorkerAuthorization:
    """Video concatenation worker must reject cross-workspace and deleted inputs."""

    @staticmethod
    def _build_request(inputs) -> ConcatenateVideosDto:
        return ConcatenateVideosDto(
            workspace_id=10,
            name="Concat Security Check",
            inputs=inputs,
        )

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    def test_worker_rejects_cross_workspace_media_item(
        self, mock_concat, mock_worker_db_class
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        foreign_item = _build_video_media_item(61, workspace_id=99)
        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
            patch("src.videos.veo_service.UserRepository") as mock_user_cls,
            patch("src.videos.veo_service.WorkspaceAuth") as mock_ws_auth_cls,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo.get_by_id.return_value = foreign_item
            mock_media_repo_class.return_value = mock_media_repo
            mock_user_cls.return_value.get_by_email = AsyncMock(
                return_value=UserModel(
                    id=1, email="a@test.com", name="A", roles=["user"]
                )
            )
            mock_ws_auth_cls.return_value.authorize = AsyncMock(
                side_effect=HTTPException(403, detail="Denied")
            )
            _process_video_concatenation_in_background(
                media_item_id=4010,
                request_dto=self._build_request(
                    [
                        ConcatenationInput(type="media_item", id=61),
                        ConcatenationInput(type="media_item", id=62),
                    ]
                ),
                user_email="a@test.com",
            )
            mock_gcs_cls.return_value.download_from_gcs.assert_not_called()
            mock_concat.assert_not_called()
            failed = mock_media_repo.update.call_args[0][1]
            assert failed["status"] == JobStatusEnum.FAILED

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    @patch(
        "src.videos.veo_service.generate_thumbnail",
        return_value="/tmp/thumbnails/thumb.png",
    )
    def test_worker_allows_authorized_shared_media_and_system_asset(
        self, _mock_thumb, mock_concat, mock_worker_db_class
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        shared_item = _build_video_media_item(61, workspace_id=30)
        system_asset = SimpleNamespace(
            id=72,
            workspace_id=999,
            scope="system",
            deleted_at=None,
            gcs_uri="gs://b/system.mp4",
        )
        mock_concat.return_value = "/tmp/concat.mp4"
        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository"
            ) as mock_sa_repo_class,
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
            patch("src.videos.veo_service.UserRepository") as mock_user_cls,
            patch("src.videos.veo_service.WorkspaceAuth") as mock_ws_auth_cls,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo.get_by_id.return_value = shared_item
            mock_media_repo_class.return_value = mock_media_repo
            mock_sa_repo = AsyncMock()
            mock_sa_repo.get_by_id.return_value = system_asset
            mock_sa_repo_class.return_value = mock_sa_repo
            mock_gcs = mock_gcs_cls.return_value
            mock_gcs.download_from_gcs.return_value = "/tmp/clip.mp4"
            mock_gcs.upload_file_to_gcs.return_value = "gs://b/out.mp4"
            mock_user_cls.return_value.get_by_email = AsyncMock(
                return_value=UserModel(
                    id=1, email="a@test.com", name="A", roles=["user"]
                )
            )
            mock_ws_auth_cls.return_value.authorize = AsyncMock(
                return_value=None
            )
            _process_video_concatenation_in_background(
                media_item_id=4012,
                request_dto=self._build_request(
                    [
                        ConcatenationInput(type="media_item", id=61),
                        ConcatenationInput(type="source_asset", id=72),
                    ]
                ),
                user_email="a@test.com",
            )
            mock_concat.assert_called_once()
            completed = mock_media_repo.update.call_args[0][1]
            assert completed["status"] == JobStatusEnum.COMPLETED

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    def test_worker_rejects_deleted_source_asset(
        self, mock_concat, mock_worker_db_class
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        deleted_asset = SimpleNamespace(
            id=73,
            workspace_id=10,
            scope="private",
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            gcs_uri="gs://b/deleted.mp4",
        )
        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository"
            ) as mock_sa_repo_class,
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_sa_repo = AsyncMock()
            mock_sa_repo.get_by_id.return_value = deleted_asset
            mock_sa_repo_class.return_value = mock_sa_repo
            _process_video_concatenation_in_background(
                media_item_id=4013,
                request_dto=self._build_request(
                    [
                        ConcatenationInput(type="source_asset", id=73),
                        ConcatenationInput(type="source_asset", id=74),
                    ]
                ),
                user_email="a@test.com",
            )
            mock_gcs_cls.return_value.download_from_gcs.assert_not_called()
            mock_concat.assert_not_called()
            failed = mock_media_repo.update.call_args[0][1]
            assert failed["status"] == JobStatusEnum.FAILED

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    def test_worker_rejects_cross_workspace_source_asset(
        self, mock_concat, mock_worker_db_class
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        foreign_asset = SimpleNamespace(
            id=71,
            workspace_id=99,
            scope="private",
            deleted_at=None,
            gcs_uri="gs://b/secret.mp4",
        )
        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.videos.veo_service.SourceAssetRepository"
            ) as mock_sa_repo_class,
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
            patch("src.videos.veo_service.UserRepository") as mock_user_cls,
            patch("src.videos.veo_service.WorkspaceAuth") as mock_ws_auth_cls,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_sa_repo = AsyncMock()
            mock_sa_repo.get_by_id.return_value = foreign_asset
            mock_sa_repo_class.return_value = mock_sa_repo
            mock_user_cls.return_value.get_by_email = AsyncMock(
                return_value=UserModel(
                    id=1, email="a@test.com", name="A", roles=["user"]
                )
            )
            mock_ws_auth_cls.return_value.authorize = AsyncMock(
                side_effect=HTTPException(403, detail="Denied")
            )
            _process_video_concatenation_in_background(
                media_item_id=4011,
                request_dto=self._build_request(
                    [
                        ConcatenationInput(type="source_asset", id=71),
                        ConcatenationInput(type="source_asset", id=72),
                    ]
                ),
                user_email="a@test.com",
            )
            mock_gcs_cls.return_value.download_from_gcs.assert_not_called()
            mock_concat.assert_not_called()
            failed = mock_media_repo.update.call_args[0][1]
            assert failed["status"] == JobStatusEnum.FAILED

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    def test_worker_rejects_deleted_media_item(
        self, mock_concat, mock_worker_db_class
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        deleted_media = SimpleNamespace(
            id=75,
            workspace_id=10,
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            gcs_uris=["gs://b/deleted.mp4"],
        )
        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo.get_by_id.return_value = deleted_media
            mock_media_repo_class.return_value = mock_media_repo
            _process_video_concatenation_in_background(
                media_item_id=4014,
                request_dto=self._build_request(
                    [
                        ConcatenationInput(type="media_item", id=75),
                        ConcatenationInput(type="media_item", id=76),
                    ]
                ),
                user_email="a@test.com",
            )
            mock_gcs_cls.return_value.download_from_gcs.assert_not_called()
            mock_concat.assert_not_called()
            failed = mock_media_repo.update.call_args[0][1]
            assert failed["status"] == JobStatusEnum.FAILED

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.concatenate_videos")
    def test_worker_rejects_cross_workspace_when_user_email_missing(
        self, mock_concat, mock_worker_db_class
    ):
        from src.common.schema.media_item_model import JobStatusEnum

        mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        foreign_media = _build_video_media_item(77, workspace_id=99)
        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GcsService") as mock_gcs_cls,
            patch("src.videos.veo_service.UserRepository") as mock_user_cls,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo.get_by_id.return_value = foreign_media
            mock_media_repo_class.return_value = mock_media_repo
            _process_video_concatenation_in_background(
                media_item_id=4015,
                request_dto=self._build_request(
                    [
                        ConcatenationInput(type="media_item", id=77),
                        ConcatenationInput(type="media_item", id=78),
                    ]
                ),
                user_email=None,
            )
            mock_user_cls.return_value.get_by_email.assert_not_called()
            mock_gcs_cls.return_value.download_from_gcs.assert_not_called()
            mock_concat.assert_not_called()
            failed = mock_media_repo.update.call_args[0][1]
            assert failed["status"] == JobStatusEnum.FAILED


class TestVeoOmniParentLineageFallback:
    """Verifies OMNI_EDIT_SOURCE lineage fallback in start_video_generation_job."""

    @pytest.mark.anyio
    async def test_omni_parent_from_source_media_items_video_reference(
        self, veo_service, mock_media_repo, sample_user
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            SourceMediaItemLink,
        )
        from src.lineage.schema.item_lineage_model import (
            LineageItemTypeEnum,
            LineageRoleEnum,
        )
        from src.workspaces.generation_workspace import GenerationContext

        parent_item = _build_video_media_item(42, workspace_id=10)
        parent_item.gcs_uris = ["gs://bucket/v0.mp4", "gs://bucket/v1.mp4"]
        mock_media_repo.get_by_id.return_value = parent_item

        async def _create(item: MediaItemModel) -> MediaItemModel:
            item.id = 801
            return item

        mock_media_repo.create.side_effect = _create
        dto = CreateVeoDto(
            prompt="Make it dusk",
            workspace_id=10,
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            parent_media_item_id=42,
            parent_media_index=1,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=42,
                    media_index=1,
                    role=AssetRoleEnum.VIDEO_REFERENCE,
                )
            ],
        )

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.videos.veo_service.resolve_revision_lineage",
                new=AsyncMock(return_value=RevisionLineage(42, 42, 2, None)),
            ),
            patch(
                "src.videos.veo_service.record_lineage_safely",
                new=AsyncMock(return_value=None),
            ) as mock_record,
        ):
            await veo_service.start_video_generation_job(
                request_dto=dto,
                user=sample_user,
                executor=MagicMock(),
            )

        explicit_primary = mock_record.await_args.kwargs["explicit_primary"]
        assert explicit_primary is not None
        assert explicit_primary.parent_type == LineageItemTypeEnum.MEDIA_ITEM
        assert explicit_primary.parent_id == 42
        assert explicit_primary.parent_index == 1
        assert explicit_primary.role == LineageRoleEnum.OMNI_EDIT_SOURCE.value

    @pytest.mark.anyio
    async def test_omni_direct_parent_id_and_index_without_reference_videos(
        self, veo_service, mock_media_repo, sample_user
    ):
        from src.lineage.schema.item_lineage_model import (
            LineageItemTypeEnum,
            LineageRoleEnum,
        )
        from src.workspaces.generation_workspace import GenerationContext

        parent_item = _build_video_media_item(55, workspace_id=10)
        parent_item.gcs_uris = ["gs://bucket/p0.mp4", "gs://bucket/p1.mp4"]
        mock_media_repo.get_by_id.return_value = parent_item

        async def _create(item: MediaItemModel) -> MediaItemModel:
            item.id = 802
            return item

        mock_media_repo.create.side_effect = _create
        dto = CreateVeoDto(
            prompt="Add gentle snowfall",
            workspace_id=10,
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            parent_media_item_id=55,
            parent_media_index=1,
        )

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.videos.veo_service.resolve_revision_lineage",
                new=AsyncMock(return_value=RevisionLineage(55, 55, 2, None)),
            ),
            patch(
                "src.videos.veo_service.record_lineage_safely",
                new=AsyncMock(return_value=None),
            ) as mock_record,
        ):
            await veo_service.start_video_generation_job(
                request_dto=dto,
                user=sample_user,
                executor=MagicMock(),
            )

        explicit_primary = mock_record.await_args.kwargs["explicit_primary"]
        assert explicit_primary is not None
        assert explicit_primary.parent_type == LineageItemTypeEnum.MEDIA_ITEM
        assert explicit_primary.parent_id == 55
        assert explicit_primary.parent_index == 1
        assert explicit_primary.role == LineageRoleEnum.OMNI_EDIT_SOURCE.value
        assert explicit_primary.action_summary == "Add gentle snowfall"

    @pytest.mark.anyio
    async def test_omni_parent_not_set_when_conflicting_frame_or_non_omni_model(
        self, veo_service, mock_media_repo, sample_user
    ):
        from src.common.schema.media_item_model import (
            AssetRoleEnum,
            SourceMediaItemLink,
        )
        from src.workspaces.generation_workspace import GenerationContext

        parent_item = _build_video_media_item(66, workspace_id=10)
        mock_media_repo.get_by_id.return_value = parent_item

        async def _create(item: MediaItemModel) -> MediaItemModel:
            item.id = 803
            return item

        mock_media_repo.create.side_effect = _create
        dto_with_start_frame = CreateVeoDto(
            prompt="Animate from start frame",
            workspace_id=10,
            generation_model=GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            parent_media_item_id=66,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=66,
                    media_index=0,
                    role=AssetRoleEnum.START_FRAME,
                )
            ],
        )
        dto_non_omni = CreateVeoDto(
            prompt="Fresh Veo generation",
            workspace_id=10,
            generation_model=GenerationModelEnum.VEO_3_1_GENERATE_001,
            parent_media_item_id=66,
        )

        with (
            patch(
                "src.videos.veo_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.videos.veo_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.videos.veo_service.resolve_revision_lineage",
                new=AsyncMock(return_value=RevisionLineage(66, 66, 2, None)),
            ),
            patch(
                "src.videos.veo_service.record_lineage_safely",
                new=AsyncMock(return_value=None),
            ) as mock_record,
        ):
            await veo_service.start_video_generation_job(
                request_dto=dto_with_start_frame,
                user=sample_user,
                executor=MagicMock(),
            )
            assert mock_record.await_args.kwargs["explicit_primary"] is None

            await veo_service.start_video_generation_job(
                request_dto=dto_non_omni,
                user=sample_user,
                executor=MagicMock(),
            )
            assert mock_record.await_args.kwargs["explicit_primary"] is None
