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
"""Regression tests for model routing, Imagen DTO guards, and error UX."""

from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from google.api_core import exceptions as gcp_exceptions
from google.genai import errors as genai_errors
from google.genai._gaos.errors.createinteraction import (
    CreateInteractionClientError,
    CreateInteractionClientErrorData,
)
from google.genai._gaos.types.interactions.error import (
    Error as InteractionsError,
)
import httpx
import pytest
from pydantic import ValidationError

from src.audios.audio_constants import LanguageEnum, VoiceEnum
from src.audios.audio_service import _process_audio_in_background
from src.audios.dto.create_audio_dto import CreateAudioDto
from src.common.base_dto import GenerationModelEnum, MimeTypeEnum
from src.common.request_context import is_agent_request
from src.common.schema.genai_model_setup import GenAIModelSetup
from src.common.schema.media_item_model import JobStatusEnum
from src.common.vertex_error_utils import format_vertex_model_error
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.dto.upscale_imagen_dto import UpscaleImagenDto
from src.images.imagen_service import (
    ImagenService,
    _process_image_in_background,
)
from src.users.user_model import UserModel, UserRoleEnum
from src.videos.dto.create_veo_dto import CreateVeoDto
from src.videos.veo_service import _process_video_in_background
from src.workflows.queue.failure_classifier import ErrorCategory, classify
from src.workflows_executor.step_errors import job_failed_error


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
    """Tests for CreateImagenDto default model and 1K resolution validation."""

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
    """Tests for global vs. regional GenAI client selection and caching."""

    def test_get_regional_client_caches_and_resolves_locations_and_agent_keys(
        self,
    ):
        orig_clients = dict(GenAIModelSetup._regional_clients)
        orig_client = GenAIModelSetup._client
        token = is_agent_request.set(False)
        try:
            GenAIModelSetup._regional_clients.clear()
            GenAIModelSetup._client = None
            with (
                patch(
                    "src.common.schema.genai_model_setup.config_service"
                ) as mock_cfg,
                patch("src.common.schema.genai_model_setup.Client") as mock_cls,
            ):
                mock_cls.side_effect = [
                    MagicMock(name="fe_us"),
                    MagicMock(name="agent_us"),
                    MagicMock(name="fe_eu"),
                ]
                mock_cfg.PROJECT_ID = "proj-123"
                mock_cfg.LOCATION = "global"
                mock_cfg.INIT_VERTEX = True

                assert (
                    GenAIModelSetup.resolve_regional_location() == "us-central1"
                )
                assert (
                    GenAIModelSetup.resolve_regional_location("global")
                    == "us-central1"
                )
                assert (
                    GenAIModelSetup.resolve_regional_location(" GLOBAL ")
                    == "us-central1"
                )
                assert (
                    GenAIModelSetup.resolve_regional_location("europe-west1")
                    == "europe-west1"
                )

                c1 = GenAIModelSetup.get_regional_client()
                c2 = GenAIModelSetup.get_regional_client("global")
                assert c1 is c2
                assert mock_cls.call_count == 1
                assert mock_cls.call_args.kwargs["location"] == "us-central1"
                assert "creative-studio/" in (
                    mock_cls.call_args.kwargs["http_options"]["headers"][
                        "user-agent"
                    ]
                )
                assert "creative-studio/izumi" not in (
                    mock_cls.call_args.kwargs["http_options"]["headers"][
                        "user-agent"
                    ]
                )

                agent_token = is_agent_request.set(True)
                try:
                    c_agent = GenAIModelSetup.get_regional_client()
                    assert c_agent is not c1
                    assert "creative-studio/izumi/" in (
                        mock_cls.call_args.kwargs["http_options"]["headers"][
                            "user-agent"
                        ]
                    )
                finally:
                    is_agent_request.reset(agent_token)

                mock_cfg.LOCATION = "europe-west1"
                assert (
                    GenAIModelSetup.resolve_regional_location()
                    == "europe-west1"
                )
                c_eu = GenAIModelSetup.get_regional_client()
                assert c_eu is not c1
                assert mock_cls.call_args.kwargs["location"] == "europe-west1"

                mock_cfg.PROJECT_ID = ""
                with pytest.raises(ValueError, match="Project ID must be set"):
                    GenAIModelSetup.get_regional_client("asia-northeast1")
        finally:
            is_agent_request.reset(token)
            GenAIModelSetup._regional_clients.clear()
            GenAIModelSetup._regional_clients.update(orig_clients)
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
    def test_video_worker_uses_regional_client_and_formats_lro_error_dict(
        self,
        mock_init,
        mock_get_regional,
        mock_worker_db,
    ):
        mock_worker_db.return_value.__aenter__.return_value = _mock_worker_db()
        regional_client = MagicMock(name="regional_veo_client")
        done_op = MagicMock(
            done=True,
            error={"code": 5, "message": "Publisher model not found"},
        )
        regional_client.models.generate_videos.return_value = done_op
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
                "src.videos.veo_service.GenAIModelSetup.resolve_regional_location",
                return_value="europe-west1",
            ),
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
        assert update_payload["error_message"] == (
            "Model 'veo-3.1-generate-001' is not available in this project or "
            "region (europe-west1). Ask an admin to enable access to this "
            "model in Vertex AI Model Garden or verify the deployment region, "
            "or choose another model."
        )


class TestPublisherErrorUx:
    """Tests for Vertex publisher 404/403 error formatting and worker UX."""

    def test_format_vertex_model_error_exact_output_and_punctuation_handling(
        self,
    ):
        err_404 = RuntimeError(
            "404 NOT_FOUND. Publisher Model "
            "`projects/secret-proj/locations/global/"
            "publishers/google/models/gemini-3.1-flash-image.` was not found"
        )
        assert format_vertex_model_error(
            err_404,
            model_name="veo-3.1-generate-001",
            location="us-central1",
        ) == (
            "Model 'gemini-3.1-flash-image' is not available in this project or "
            "region (global). Ask an admin to enable access to this model in "
            "Vertex AI Model Garden or verify the deployment region, or "
            "choose another model."
        )

        err_403 = RuntimeError(
            "403 PERMISSION_DENIED: Access denied on "
            "projects/secret-proj/locations/europe-west1/"
            "publishers/google/models/gemini-3-pro-image."
        )
        assert format_vertex_model_error(err_403) == (
            "Access to Model 'gemini-3-pro-image' was denied (europe-west1). "
            "Ask an admin to enable Vertex AI access and required IAM "
            "permissions for this model, or choose another model."
        )

    def test_format_vertex_model_error_handles_veo_lro_grpc_dict_codes(self):
        lro_not_found = RuntimeError(
            {"code": 5, "message": "Publisher model not found"}
        )
        assert format_vertex_model_error(
            lro_not_found,
            model_name="veo-3.1-generate-001",
            location="europe-west1",
        ) == (
            "Model 'veo-3.1-generate-001' is not available in this project or "
            "region (europe-west1). Ask an admin to enable access to this "
            "model in Vertex AI Model Garden or verify the deployment region, "
            "or choose another model."
        )

        lro_perm = RuntimeError({"code": 7, "message": "Permission denied"})
        assert format_vertex_model_error(
            lro_perm,
            model_name="veo-3.1-generate-001",
            location="us-central1",
        ) == (
            "Access to Model 'veo-3.1-generate-001' was denied (us-central1). "
            "Ask an admin to enable Vertex AI access and required IAM "
            "permissions for this model, or choose another model."
        )

    def test_format_vertex_model_error_ignores_non_vertex_and_resource_errors(
        self,
    ):
        assert format_vertex_model_error(ValueError("Invalid prompt")) is None
        assert (
            format_vertex_model_error(
                RuntimeError("Workspace 42 not found in database")
            )
            is None
        )
        assert (
            format_vertex_model_error(
                FileNotFoundError("/app/models/user_model.py not found")
            )
            is None
        )
        assert (
            format_vertex_model_error(
                gcp_exceptions.NotFound(
                    "No such object: gs://bucket/models/hero.png"
                )
            )
            is None
        )
        assert (
            format_vertex_model_error(
                gcp_exceptions.PermissionDenied(
                    "Cloud Text-to-Speech API (texttospeech.googleapis.com) "
                    "has not been enabled."
                ),
                model_name="chirp_3",
            )
            is None
        )
        genai_gcs_err = genai_errors.ClientError(
            404,
            {
                "error": {
                    "code": 404,
                    "message": (
                        "Cannot fetch content from gs://my-bucket/deleted.png: "
                        "Object not found."
                    ),
                }
            },
        )
        assert (
            format_vertex_model_error(
                genai_gcs_err,
                model_name="gemini-3-pro-image",
                location="global",
            )
            is None
        )
        genai_rate_limit = genai_errors.ClientError(
            429,
            {"error": {"code": 429, "message": "Resource exhausted"}},
        )
        assert (
            format_vertex_model_error(
                genai_rate_limit,
                model_name="gemini-3-pro-image",
                location="global",
            )
            is None
        )

    @pytest.mark.anyio
    async def test_upscale_image_for_user_sanitizes_vertex_404(self):
        service = ImagenService(
            media_repo=AsyncMock(),
            source_asset_repo=AsyncMock(),
            gemini_service=AsyncMock(),
            gcs_service=MagicMock(),
            iam_signer_credentials=MagicMock(),
        )
        dto = UpscaleImagenDto(
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            user_image="data:image/png;base64,iVBORw0KGgo=",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            upscale_factor="x2",
        )
        with patch.object(
            service,
            "upscale_image",
            new=AsyncMock(
                side_effect=RuntimeError(
                    "404 NOT_FOUND. Publisher Model "
                    "projects/secret-proj/locations/global/"
                    "publishers/google/models/gemini-3.1-flash-image was not found"
                )
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await service.upscale_image_for_user(
                    request_dto=dto,
                    user=_sample_user(),
                )
        assert exc_info.value.status_code == 502
        assert exc_info.value.detail == (
            "Model 'gemini-3.1-flash-image' is not available in this project or "
            "region (global). Ask an admin to enable access to this model in "
            "Vertex AI Model Garden or verify the deployment region, or "
            "choose another model."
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
        assert update_payload["error_message"] == (
            "Model 'lyria-3-clip-preview' is not available in this project or "
            "region (global). Ask an admin to enable access to this model in "
            "Vertex AI Model Garden or verify the deployment region, or "
            "choose another model."
        )

    def test_formatted_404_and_403_errors_do_not_trigger_transient_retries(
        self,
    ):
        msg_404 = format_vertex_model_error(
            RuntimeError(
                "404 NOT_FOUND. Publisher Model "
                "projects/secret-proj/locations/global/"
                "publishers/google/models/gemini-3-pro-image was not found"
            )
        )
        msg_403 = format_vertex_model_error(
            RuntimeError(
                "403 PERMISSION_DENIED: Access denied on "
                "projects/secret-proj/locations/global/"
                "publishers/google/models/gemini-3-pro-image"
            )
        )
        assert msg_404 is not None
        assert msg_403 is not None

        for msg in (msg_404, msg_403):
            classification = classify({"error_message": msg})
            assert classification.category != ErrorCategory.TRANSIENT
            assert job_failed_error(msg).status_code != 503

    def test_format_vertex_model_error_handles_create_interaction_errors(
        self,
    ):
        err_404 = CreateInteractionClientError(
            data=CreateInteractionClientErrorData(
                error=InteractionsError(
                    code="not_found",
                    message="Model resource was not found",
                )
            ),
            raw_response=httpx.Response(
                404,
                text=(
                    '{"error": {"code": "not_found", "message": '
                    '"projects/secret-proj/locations/global/'
                    'publishers/google/models/lyria-3-clip-preview"}}'
                ),
            ),
        )
        assert format_vertex_model_error(err_404) == (
            "Model 'lyria-3-clip-preview' is not available in this project or "
            "region (global). Ask an admin to enable access to this model in "
            "Vertex AI Model Garden or verify the deployment region, or "
            "choose another model."
        )

        err_403 = CreateInteractionClientError(
            data=CreateInteractionClientErrorData(
                error=InteractionsError(
                    code="permission_denied",
                    message="Caller lacks permission",
                )
            ),
            raw_response=httpx.Response(
                403,
                text=(
                    '{"error": {"code": "permission_denied", "message": '
                    '"projects/secret-proj/locations/global/'
                    'publishers/google/models/lyria-3-clip-preview"}}'
                ),
            ),
        )
        assert format_vertex_model_error(err_403) == (
            "Access to Model 'lyria-3-clip-preview' was denied (global). "
            "Ask an admin to enable Vertex AI access and required IAM "
            "permissions for this model, or choose another model."
        )

        err_gcs_body = CreateInteractionClientError(
            data=CreateInteractionClientErrorData(
                error=InteractionsError(
                    code="not_found",
                    message="Object missing",
                )
            ),
            raw_response=httpx.Response(
                404,
                text=(
                    '{"error": {"message": "Cannot read '
                    'gs://my-bucket/ref.mp3"}}'
                ),
            ),
        )
        assert (
            format_vertex_model_error(
                err_gcs_body,
                model_name="lyria-3-clip-preview",
                location="global",
            )
            is None
        )

        err_400 = CreateInteractionClientError(
            data=CreateInteractionClientErrorData(
                error=InteractionsError(
                    code="invalid_argument",
                    message="Parameter not found in request",
                )
            ),
            raw_response=httpx.Response(400, text="{}"),
        )
        assert (
            format_vertex_model_error(
                err_400,
                model_name="lyria-3-clip-preview",
                location="global",
            )
            is None
        )

        err_bytes_body = RuntimeError("404 NOT_FOUND")
        err_bytes_body.body = (  # type: ignore[attr-defined]
            b'{"error": {"message": "projects/secret/locations/global/'
            b'publishers/google/models/lyria-3-clip-preview"}}'
        )
        assert format_vertex_model_error(err_bytes_body) == (
            "Model 'lyria-3-clip-preview' is not available in this project or "
            "region (global). Ask an admin to enable access to this model in "
            "Vertex AI Model Garden or verify the deployment region, or "
            "choose another model."
        )

    def test_format_vertex_model_error_enforces_status_code_precedence(self):
        err_400 = genai_errors.ClientError(
            400,
            {
                "error": {
                    "code": 400,
                    "message": (
                        "Invalid argument: parameter not found for "
                        "projects/p/locations/global/publishers/google/"
                        "models/gemini-3-pro-image"
                    ),
                }
            },
        )
        assert (
            format_vertex_model_error(
                err_400,
                model_name="gemini-3-pro-image",
                location="global",
            )
            is None
        )

        err_403_with_not_found_text = genai_errors.ClientError(
            403,
            {
                "error": {
                    "code": 403,
                    "message": (
                        "Publisher model projects/p/locations/global/"
                        "publishers/google/models/gemini-3-pro-image "
                        "not found or caller lacks permission"
                    ),
                }
            },
        )
        assert format_vertex_model_error(err_403_with_not_found_text) == (
            "Access to Model 'gemini-3-pro-image' was denied (global). "
            "Ask an admin to enable Vertex AI access and required IAM "
            "permissions for this model, or choose another model."
        )
