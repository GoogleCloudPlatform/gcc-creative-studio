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
"""Regression tests for model routing, Imagen DTO guards, and publisher error UX."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from src.audios.audio_constants import LanguageEnum, VoiceEnum
from src.audios.audio_service import _process_audio_in_background
from src.audios.dto.create_audio_dto import CreateAudioDto
from src.common.base_dto import GenerationModelEnum
from src.common.schema.genai_model_setup import GenAIModelSetup
from src.common.schema.media_item_model import JobStatusEnum
from src.common.vertex_error_utils import format_vertex_model_error
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.imagen_service import _process_image_in_background
from src.users.user_model import UserModel, UserRoleEnum
from src.videos.dto.create_veo_dto import CreateVeoDto
from src.videos.veo_service import _process_video_in_background


def _sample_user() -> UserModel:
    return UserModel(
        id=1,
        email="tester@example.com",
        name="Tester",
        roles=[UserRoleEnum.USER],
    )


def _mock_worker_db():
    mock_db_session = AsyncMock()
    mock_db_factory = MagicMock()
    mock_db_factory.return_value.__aenter__.return_value = mock_db_session
    return mock_db_factory


class TestCreateImagenDtoDefaultsAndGuards:
    def test_default_generation_model_is_non_deprecated_lite(self):
        dto = CreateImagenDto(prompt="A sunny mountain lake", workspace_id=1)
        assert (
            dto.generation_model
            == GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE
        )

    @pytest.mark.parametrize("resolution", ["2K", "4K"])
    def test_text_to_image_flash_lite_rejects_non_1k_resolution(
        self, resolution: str
    ):
        with pytest.raises(ValidationError) as exc_info:
            CreateImagenDto(
                prompt="Text to image without reference inputs",
                workspace_id=1,
                generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
                resolution=resolution,
            )
        assert "only supports 1K resolution" in str(exc_info.value)

    def test_text_to_image_flash_lite_accepts_1k_resolution(self):
        dto = CreateImagenDto(
            prompt="Text to image without reference inputs",
            workspace_id=1,
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
            resolution="1K",
        )
        assert dto.resolution == "1K"


class TestVertexClientRouting:
    def test_get_regional_client_caches_and_resolves_global_location(self):
        orig_client = GenAIModelSetup._client
        try:
            GenAIModelSetup._regional_clients.clear()
            GenAIModelSetup._client = None
            with (
                patch(
                    "src.common.schema.genai_model_setup.config_service"
                ) as mock_cfg,
                patch("src.common.schema.genai_model_setup.Client") as mock_cls,
            ):
                mock_cfg.PROJECT_ID = "proj-123"
                mock_cfg.LOCATION = "global"
                mock_cfg.INIT_VERTEX = True

                c1 = GenAIModelSetup.get_regional_client()
                c2 = GenAIModelSetup.get_regional_client()
                assert c1 is c2
                assert mock_cls.call_count == 1
                assert mock_cls.call_args.kwargs["location"] == "us-central1"
                assert GenAIModelSetup.resolve_regional_location() == (
                    "us-central1"
                )
        finally:
            GenAIModelSetup._regional_clients.clear()
            GenAIModelSetup._client = orig_client

    @patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
    @patch("src.database.WorkerDatabase")
    @patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
    @patch("src.images.imagen_service.GenAIModelSetup.init")
    def test_image_worker_uses_global_client_for_nano_banana_pro(
        self,
        mock_init,
        mock_get_global,
        mock_worker_db,
        mock_thumb,
    ):
        mock_worker_db.return_value.__aenter__.return_value = _mock_worker_db()
        mock_thumb.return_value = "gs://bucket/thumb.png"
        global_client = MagicMock(name="global_client")
        mock_get_global.return_value = global_client
        mock_init.side_effect = AssertionError(
            "Regional GenAIModelSetup.init() must not be used for Gemini image models"
        )

        dto = CreateImagenDto(
            prompt="Studio portrait",
            workspace_id=1,
            generation_model=GenerationModelEnum.GEMINI_3_PRO_IMAGE,
            number_of_media=1,
        )

        with (
            patch(
                "src.images.imagen_service.MediaRepository"
            ) as mock_media_repo_cls,
            patch("src.images.imagen_service.SourceAssetRepository"),
            patch("src.images.imagen_service.UserRepository"),
            patch(
                "src.brand_guidelines.repository.brand_guideline_repository.BrandGuidelineRepository"
            ),
            patch("src.images.imagen_service.GeminiService"),
            patch("src.images.imagen_service.GcsService") as mock_gcs_cls,
            patch("src.images.imagen_service.IamSignerCredentials"),
            patch(
                "src.images.imagen_service.record_lineage_safely",
                new_callable=AsyncMock,
            ),
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gen,
        ):
            mock_media_repo_cls.return_value = AsyncMock()
            mock_gcs = MagicMock()
            mock_gcs.bucket_name = "bucket"
            mock_gcs_cls.return_value = mock_gcs
            fake_img = MagicMock()
            fake_img.image.gcs_uri = "gs://bucket/out.png"
            mock_gen.return_value = (fake_img, None)

            _process_image_in_background(
                media_item_id=101,
                request_dto=dto,
                current_user=_sample_user(),
            )

            mock_get_global.assert_called_once()
            mock_gen.assert_called_once()
            assert mock_gen.call_args.kwargs["vertexai_client"] is global_client

    @patch("src.database.WorkerDatabase")
    @patch("src.audios.audio_service.MediaRepository")
    @patch("src.audios.audio_service.GenAIModelSetup")
    @patch("src.audios.audio_service.GcsService")
    def test_audio_worker_uses_global_client_for_gemini_tts(
        self,
        mock_gcs,
        mock_genai,
        mock_repo_cls,
        mock_worker_db,
    ):
        mock_worker_db.return_value.__aenter__.return_value = _mock_worker_db()
        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo
        mock_gcs.return_value.store_to_gcs.return_value = "gs://b/tts.wav"

        global_client = MagicMock(name="global_tts_client")
        part = MagicMock()
        part.inline_data = MagicMock(data="SGVsbG8=")
        cand = MagicMock(content=MagicMock(parts=[part]))
        global_client.models.generate_content.return_value = MagicMock(
            candidates=[cand]
        )
        mock_genai.get_global_client.return_value = global_client
        mock_genai.init.side_effect = AssertionError(
            "Regional GenAIModelSetup.init() must not be used for Gemini TTS models"
        )

        dto = CreateAudioDto(
            workspace_id=1,
            prompt="Read this sentence clearly.",
            model=GenerationModelEnum.GEMINI_3_1_FLASH_TTS_PREVIEW,
            sample_count=1,
            language_code=LanguageEnum.EN_US,
            voice_name=VoiceEnum.PUCK,
        )

        with patch(
            "src.audios.audio_service.record_lineage_safely",
            new_callable=AsyncMock,
        ):
            _process_audio_in_background(
                media_item_id=202,
                request_dto=dto,
                user_email="tester@example.com",
                user_id=1,
            )

        mock_genai.get_global_client.assert_called_once()
        global_client.models.generate_content.assert_called_once()

    @patch("src.database.WorkerDatabase")
    @patch("src.videos.veo_service.GenAIModelSetup.get_regional_client")
    @patch("src.videos.veo_service.GenAIModelSetup.init")
    def test_video_worker_uses_regional_client_for_veo(
        self,
        mock_init,
        mock_get_regional,
        mock_worker_db,
    ):
        mock_worker_db.return_value.__aenter__.return_value = _mock_worker_db()
        regional_client = MagicMock(name="regional_veo_client")
        regional_client.models.generate_videos.side_effect = RuntimeError(
            "404 NOT_FOUND. Publisher Model "
            "projects/my-secret-proj/locations/europe-west1/"
            "publishers/google/models/veo-3.1-generate-001 was not found "
            "or your project does not have access to it."
        )
        mock_get_regional.return_value = regional_client
        mock_init.side_effect = AssertionError(
            "GenAIModelSetup.init() must not be used for Veo regional models"
        )

        dto = CreateVeoDto(
            prompt="Ocean waves at sunrise",
            workspace_id=1,
            generation_model=GenerationModelEnum.VEO_3_1_GENERATE_001,
        )

        with (
            patch(
                "src.videos.veo_service.MediaRepository"
            ) as mock_media_repo_cls,
            patch("src.videos.veo_service.SourceAssetRepository"),
            patch("src.videos.veo_service.GeminiService"),
            patch("src.videos.veo_service.GcsService"),
            patch(
                "src.brand_guidelines.repository.brand_guideline_repository.BrandGuidelineRepository"
            ),
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_cls.return_value = mock_media_repo

            _process_video_in_background(
                media_item_id=303,
                request_dto=dto,
                user_email="tester@example.com",
            )

        mock_get_regional.assert_called_once()
        update_payload = mock_media_repo.update.call_args[0][1]
        assert update_payload["status"] == JobStatusEnum.FAILED
        assert "veo-3.1-generate-001" in update_payload["error_message"]
        assert "europe-west1" in update_payload["error_message"]
        assert "my-secret-proj" not in update_payload["error_message"]
        assert "Vertex AI" in update_payload["error_message"]


class TestPublisherErrorUx:
    def test_format_vertex_model_error_parses_nested_model_and_region(self):
        err = RuntimeError(
            "404 NOT_FOUND. Publisher Model "
            "projects/secret-proj/locations/global/"
            "publishers/google/models/gemini-3.1-flash-image was not found"
        )
        msg = format_vertex_model_error(
            err,
            model_name="veo-3.1-generate-001",
            location="us-central1",
        )
        assert msg is not None
        assert "gemini-3.1-flash-image" in msg
        assert "(global)" in msg
        assert "secret-proj" not in msg

    def test_format_vertex_model_error_handles_veo_lro_grpc_dict_codes(self):
        lro_not_found = RuntimeError(
            {
                "code": 5,
                "message": "Publisher model not found",
            }
        )
        msg_404 = format_vertex_model_error(
            lro_not_found,
            model_name="veo-3.1-generate-001",
            location="europe-west1",
        )
        assert msg_404 is not None
        assert "veo-3.1-generate-001" in msg_404
        assert "europe-west1" in msg_404

        lro_perm = RuntimeError(
            {
                "code": 7,
                "message": "Permission denied",
            }
        )
        msg_403 = format_vertex_model_error(
            lro_perm,
            model_name="veo-3.1-generate-001",
            location="us-central1",
        )
        assert msg_403 is not None
        assert "denied" in msg_403.lower()
        assert "IAM permissions" in msg_403

    def test_format_vertex_model_error_ignores_non_vertex_errors(self):
        assert format_vertex_model_error(ValueError("Invalid prompt")) is None
        assert (
            format_vertex_model_error(
                RuntimeError("Workspace 42 not found in database")
            )
            is None
        )

    @patch("src.database.WorkerDatabase")
    @patch("src.audios.audio_service.MediaRepository")
    @patch("src.audios.audio_service.GenAIModelSetup")
    @patch("src.audios.audio_service.GcsService")
    def test_lyria3_publisher_404_surfaces_remediation_not_generic_error(
        self,
        mock_gcs,
        mock_genai,
        mock_repo_cls,
        mock_worker_db,
    ):
        mock_worker_db.return_value.__aenter__.return_value = _mock_worker_db()
        mock_repo = AsyncMock()
        mock_repo_cls.return_value = mock_repo
        mock_gcs.return_value = MagicMock()

        omni_client = MagicMock()
        omni_client.interactions.create.side_effect = RuntimeError(
            "404 NOT_FOUND. {'error': {'code': 404, 'message': "
            "'Publisher Model projects/internal-proj/locations/global/"
            "publishers/google/models/lyria-3-clip-preview was not found "
            "or your project does not have access to it.', 'status': 'NOT_FOUND'}}"
        )
        mock_genai.get_omni_client.return_value = omni_client

        dto = CreateAudioDto(
            workspace_id=1,
            prompt="Upbeat synthwave instrumental",
            model=GenerationModelEnum.LYRIA_3_CLIP_PREVIEW,
            sample_count=1,
        )

        _process_audio_in_background(
            media_item_id=404,
            request_dto=dto,
            user_email="tester@example.com",
            user_id=1,
        )

        update_payload = mock_repo.update.call_args[0][1]
        assert update_payload["status"] == JobStatusEnum.FAILED
        assert "lyria-3-clip-preview" in update_payload["error_message"]
        assert "Vertex AI" in update_payload["error_message"]
        assert "internal-proj" not in update_payload["error_message"]
        assert (
            update_payload["error_message"]
            != "Failed to generate any audio samples."
        )
