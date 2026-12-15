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
"""Tests for Imagen Service."""


import datetime
import io
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from PIL import Image as PILImage
from pydantic import ValidationError

from src.common.base_dto import AspectRatioEnum, GenerationModelEnum
from src.common.schema.media_item_model import (
    AssetRoleEnum,
    JobStatusEnum,
    MediaItemModel,
    MimeTypeEnum,
)
from src.config.config_service import config_service
from src.galleries.revision_lineage import RevisionLineage
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.dto.upscale_imagen_dto import UpscaleImagenDto
from src.images.dto.vto_dto import VtoDto, VtoInputLink, VtoSourceMediaItemLink
from src.images.imagen_service import (
    ImagenService,
    _process_image_in_background,
    _process_upload_upscale_in_background,
    _process_vto_in_background,
    gemini_generate_image,
)
from src.source_assets.schema.source_asset_model import AssetScopeEnum
from src.users.user_model import UserModel
from src.workspaces.generation_workspace import GenerationContext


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
def fixture_mock_gcs_service(monkeypatch):
    monkeypatch.setattr(config_service, "GENMEDIA_BUCKET", "test-bucket")
    service = MagicMock()
    service.download_bytes_from_gcs.return_value = b"fake_bytes"
    service.store_to_gcs.return_value = "gs://bucket/uploaded.png"
    service.upload_bytes_to_gcs.return_value = "gs://bucket/uploaded_bytes.png"
    service.bucket_name = "test-bucket"
    return service


@pytest.fixture(name="imagen_service")
def fixture_imagen_service(
    mock_media_repo,
    mock_source_asset_repo,
    mock_gemini_service,
    mock_gcs_service,
):
    return ImagenService(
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


@pytest.fixture(name="sample_create_imagen_dto")
def fixture_sample_create_imagen_dto():
    return CreateImagenDto(
        workspace_id=1,
        prompt="A sunset on a beach",
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
        aspect_ratio="1:1",
    )


RESOLVED_FOLDER_ID = 77


async def _assign_placeholder_id(item: MediaItemModel) -> MediaItemModel:
    """``media_repo.create`` stand-in that returns the saved placeholder."""
    item.id = 900
    return item


def _start_imagen_job(imagen_service, job, user, executor, folder_id):
    """Starts the generate, VTO or upscale job with an output folder."""
    if job == "generate":
        return imagen_service.start_image_generation_job(
            request_dto=CreateImagenDto(
                workspace_id=1, prompt="A cat", folder_id=folder_id
            ),
            user=user,
            executor=executor,
        )
    if job == "vto":
        return imagen_service.start_vto_generation_job(
            request_dto=VtoDto(
                workspace_id=1,
                person_image={"source_asset_id": 101},
                top_image={"source_asset_id": 102},
                folder_id=folder_id,
            ),
            user=user,
            executor=executor,
        )
    return imagen_service.start_upload_upscale_job(
        user=user,
        executor=executor,
        workspace_id=1,
        mime_type="image/png",
        file_bytes=b"fake_bytes",
        folder_id=folder_id,
    )


class TestImagenServiceMethods:
    """Tests for ImagenService wrapper methods."""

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
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ) as ensure_refs,
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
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
            yield repo_cls, auth_cls, ensure_refs

    @pytest.mark.anyio
    async def test_start_upload_upscale_job_success(
        self,
        imagen_service,
        mock_media_repo,
        mock_source_asset_repo,
        sample_user,
    ):
        _ = mock_source_asset_repo
        # Setup
        placeholder = MediaItemModel(
            id=456,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            aspect_ratio="1:1",
            gcs_uris=[],
            original_gcs_uris=[],
        )

        mock_media_repo.create.return_value = placeholder

        mock_executor = MagicMock()

        # Call
        response = await imagen_service.start_upload_upscale_job(
            user=sample_user,
            executor=mock_executor,
            workspace_id=1,
            mime_type="image/png",
            file_bytes=b"fake_bytes",  # pass bytes to bypass validation GCS check
        )

        # Assert
        assert response.id == 456
        mock_media_repo.create.assert_called_once()
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    async def test_upscale_image_gemini_success(self, imagen_service):
        request_dto = UpscaleImagenDto(
            user_image="gs://test-bucket/input.png",
            upscale_factor="x4",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )

        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gen_img = MagicMock()
            mock_gen_img.image.gcs_uri = "gs://test-bucket/upscaled.png"
            mock_gemini_gen.return_value = (mock_gen_img, None)

            result = await imagen_service.upscale_image(request_dto)

            assert result is not None
            assert result.image.gcs_uri == "gs://test-bucket/upscaled.png"
            # Verify prompt contains default preservation
            called_prompt = mock_gemini_gen.call_args.kwargs["prompt"]
            assert "Faithfully preserve the exact composition" in called_prompt

    @pytest.mark.anyio
    async def test_upscale_image_with_enhancement_and_strict_preservation(
        self, imagen_service
    ):
        request_dto = UpscaleImagenDto(
            user_image="gs://test-bucket/input.png",
            upscale_factor="x2",
            enhance_input_image=True,
            image_preservation_factor=0.9,
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )

        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gen_img = MagicMock()
            mock_gen_img.image.gcs_uri = "gs://test-bucket/upscaled.png"
            mock_gemini_gen.return_value = (mock_gen_img, None)

            result = await imagen_service.upscale_image(request_dto)

            assert result is not None
            called_prompt = mock_gemini_gen.call_args.kwargs["prompt"]
            assert "Apply active enhancement" in called_prompt
            assert "strict preservation" in called_prompt
            assert "0.90" in called_prompt

    @pytest.mark.anyio
    async def test_upscale_image_with_balanced_and_creative_preservation(
        self, imagen_service
    ):
        # Test balanced preservation
        request_dto_balanced = UpscaleImagenDto(
            user_image="gs://test-bucket/input.png",
            upscale_factor="x2",
            image_preservation_factor=0.5,
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )
        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gen_img = MagicMock()
            mock_gen_img.image.gcs_uri = "gs://test-bucket/upscaled.png"
            mock_gemini_gen.return_value = (mock_gen_img, None)

            await imagen_service.upscale_image(request_dto_balanced)
            called_prompt = mock_gemini_gen.call_args.kwargs["prompt"]
            assert "balanced preservation" in called_prompt
            assert "0.50" in called_prompt

        # Test creative preservation
        request_dto_creative = UpscaleImagenDto(
            user_image="gs://test-bucket/input.png",
            upscale_factor="x2",
            image_preservation_factor=0.2,
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )
        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gen_img = MagicMock()
            mock_gen_img.image.gcs_uri = "gs://test-bucket/upscaled.png"
            mock_gemini_gen.return_value = (mock_gen_img, None)

            await imagen_service.upscale_image(request_dto_creative)
            called_prompt = mock_gemini_gen.call_args.kwargs["prompt"]
            assert "creative detail generation" in called_prompt
            assert "0.20" in called_prompt

    @pytest.mark.anyio
    async def test_upscale_image_gemini_resize_and_4k_limit(
        self, imagen_service
    ):
        # Create a real 1000x500 image
        input_img = PILImage.new("RGB", (1000, 500), color="blue")
        input_io = io.BytesIO()
        input_img.save(input_io, format="PNG")
        input_bytes = input_io.getvalue()

        # Generated image from Gemini at 2048x1024
        gen_img = PILImage.new("RGB", (2048, 1024), color="blue")
        gen_io = io.BytesIO()
        gen_img.save(gen_io, format="PNG")
        gen_bytes = gen_io.getvalue()

        imagen_service.gcs_service.download_bytes_from_gcs = MagicMock(
            side_effect=[input_bytes, gen_bytes]
        )
        imagen_service.gcs_service.store_to_gcs = MagicMock(
            return_value="gs://test-bucket/upscaled_images/upscaled_x4_resized.png"
        )

        request_dto = UpscaleImagenDto(
            user_image="gs://test-bucket/input.png",
            upscale_factor="x4",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )

        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gen = MagicMock()
            mock_gen.image.gcs_uri = "gs://test-bucket/gemini_images/raw.png"
            mock_gemini_gen.return_value = (mock_gen, None)

            result = await imagen_service.upscale_image(request_dto)

            assert result is not None
            # 1000x500 * 4 = 4000x2000 (within 4096)
            # Verify store_to_gcs was called with resized bytes
            imagen_service.gcs_service.store_to_gcs.assert_called_once()
            assert (
                result.image.gcs_uri
                == "gs://test-bucket/upscaled_images/upscaled_x4_resized.png"
            )

    @pytest.mark.anyio
    async def test_upscale_image_gemini_base64_capped_4k(self, imagen_service):
        import base64

        # Create a 2000x1500 image -> * 4 would be 8000x6000 -> capped to 4096x3072
        input_img = PILImage.new("RGB", (2000, 1500), color="red")
        input_io = io.BytesIO()
        input_img.save(input_io, format="PNG")
        b64_str = base64.b64encode(input_io.getvalue()).decode("utf-8")

        gen_img = PILImage.new("RGB", (2048, 1536), color="red")
        gen_io = io.BytesIO()
        gen_img.save(gen_io, format="PNG")
        gen_bytes = gen_io.getvalue()

        imagen_service.gcs_service.download_bytes_from_gcs = MagicMock(
            return_value=gen_bytes
        )
        imagen_service.gcs_service.store_to_gcs = MagicMock(
            return_value="gs://test-bucket/upscaled_images/upscaled_x4_capped.png"
        )

        request_dto = UpscaleImagenDto(
            user_image=b64_str,
            upscale_factor="x4",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )

        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gen = MagicMock()
            mock_gen.image.gcs_uri = "gs://test-bucket/gemini_images/raw.png"
            mock_gemini_gen.return_value = (mock_gen, None)

            result = await imagen_service.upscale_image(request_dto)

            assert result is not None
            imagen_service.gcs_service.store_to_gcs.assert_called_once()

    @pytest.mark.anyio
    async def test_upscale_image_gemini_failure(self, imagen_service):
        request_dto = UpscaleImagenDto(
            user_image="gs://test-bucket/input.png",
            upscale_factor="x2",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )

        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gemini_gen.return_value = (None, None)

            with pytest.raises(
                ValueError,
                match="Image upscaling generation failed or returned no data",
            ):
                await imagen_service.upscale_image(request_dto)

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "bad_user_image",
        [
            "gs://other-bucket/secret.png",
            "gs://test-bucket-evil/secret.png",
            f" gs://{config_service.GENMEDIA_BUCKET}/secret.png",
            f"gs://{config_service.GENMEDIA_BUCKET}/secret.png ",
            "GS://other-bucket/secret.png",
            "gs://test-bucket/",
            "gs://test-bucket",
            "http://example.com/secret.png",
            "javascript:alert(1)",
            "blob:https://example.com/123",
            "not-valid-base64!!!",
        ],
    )
    async def test_upscale_image_rejects_disallowed_or_malformed_user_image(
        self, imagen_service, bad_user_image
    ):
        if bad_user_image != "not-valid-base64!!!":
            with pytest.raises(ValidationError):
                UpscaleImagenDto(
                    user_image=bad_user_image,
                    upscale_factor="x2",
                    generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
                )

        request_dto = UpscaleImagenDto.model_construct(
            user_image=bad_user_image,
            upscale_factor="x2",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )

        with patch(
            "src.images.imagen_service.gemini_generate_image"
        ) as mock_gemini_gen:
            with pytest.raises(ValueError):
                await imagen_service.upscale_image(request_dto)

        imagen_service.gcs_service.download_bytes_from_gcs.assert_not_called()
        mock_gemini_gen.assert_not_called()

    @pytest.mark.anyio
    async def test_start_image_generation_job_success(
        self,
        imagen_service,
        mock_media_repo,
        sample_user,
    ):
        request_dto = CreateImagenDto(
            workspace_id=1,
            prompt="A beautiful sunset",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            aspect_ratio="1:1",
        )

        # Mock media_repo.create return
        placeholder = MediaItemModel(
            id=789,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            aspect_ratio="1:1",
            gcs_uris=[],
            original_gcs_uris=[],
        )
        mock_media_repo.create.return_value = placeholder

        mock_executor = MagicMock()

        # Call
        response = await imagen_service.start_image_generation_job(
            request_dto=request_dto,
            user=sample_user,
            executor=mock_executor,
        )

        assert response.id == 789
        mock_media_repo.create.assert_called_once()
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    async def test_start_upload_upscale_job_large_image(
        self,
        imagen_service,
        mock_source_asset_repo,
        mock_gcs_service,
        sample_user,
    ):
        asset = MagicMock()
        asset.id = 101
        asset.gcs_uri = "gs://bucket/large.png"
        mock_source_asset_repo.get_by_id.return_value = asset
        mock_gcs_service.download_bytes_from_gcs.return_value = (
            b"fake_image_bytes"
        )

        with (
            patch(
                "src.images.imagen_service.config_service.NANO_BANANA_3_MODEL_ID",
                "",
            ),
            patch("PIL.Image.open") as mock_pil_open,
        ):
            mock_pil = MagicMock()
            mock_pil.width = 5000
            mock_pil.height = 5000
            mock_pil_open.return_value = mock_pil

            mock_executor = MagicMock()

            # Call & Assert Exception
            with pytest.raises(HTTPException) as exc_info:
                await imagen_service.start_upload_upscale_job(
                    user=sample_user,
                    executor=mock_executor,
                    workspace_id=1,
                    source_asset_id=101,
                    upscale_factor="x4",
                    mime_type="image/png",
                )

            assert exc_info.value.status_code == 400
            assert "too large" in exc_info.value.detail

    @pytest.mark.anyio
    async def test_start_upload_upscale_job_existing_media_item(
        self,
        imagen_service,
        mock_media_repo,
        mock_gcs_service,
        sample_user,
    ):
        media = MagicMock()
        media.id = 111
        media.gcs_uris = ["gs://bucket/existing_media.png"]
        mock_media_repo.get_by_id.return_value = media

        placeholder = MediaItemModel(
            id=456,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            aspect_ratio="1:1",
            gcs_uris=[],
            original_gcs_uris=[],
        )
        mock_media_repo.create.return_value = placeholder
        mock_executor = MagicMock()
        mock_gcs_service.download_bytes_from_gcs.return_value = (
            None  # Skip PIL open
        )

        # Call
        response = await imagen_service.start_upload_upscale_job(
            user=sample_user,
            executor=mock_executor,
            workspace_id=1,
            media_item_id_existing=111,
            upscale_factor="x4",
            mime_type="image/png",
        )

        assert response is not None
        mock_media_repo.get_by_id.assert_called_with(111)

    @pytest.mark.anyio
    async def test_start_vto_generation_job_success(
        self,
        imagen_service,
        mock_media_repo,
        sample_user,
    ):
        from src.images.dto.vto_dto import VtoDto

        request_dto = VtoDto(
            workspace_id=1,
            person_image={"source_asset_id": 101},
            top_image={"source_asset_id": 102},
        )

        placeholder = MediaItemModel(
            id=222,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.VTO,
            aspect_ratio=AspectRatioEnum.RATIO_9_16,
            gcs_uris=[],
            original_gcs_uris=[],
        )
        mock_media_repo.create.return_value = placeholder

        mock_executor = MagicMock()

        # Call
        response = await imagen_service.start_vto_generation_job(
            request_dto=request_dto,
            user=sample_user,
            executor=mock_executor,
        )

        assert response.id == 222
        mock_media_repo.create.assert_called_once()
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    @pytest.mark.parametrize("requested_folder_id", [42, None])
    @pytest.mark.parametrize("job", ["generate", "vto", "upscale"])
    async def test_start_job_places_item_in_resolved_output_folder(
        self,
        job,
        requested_folder_id,
        imagen_service,
        mock_media_repo,
        sample_user,
    ):
        mock_media_repo.create.side_effect = _assign_placeholder_id
        mock_executor = MagicMock()

        with patch(
            "src.workspaces.generation_workspace.resolve_output_folder_id",
            AsyncMock(return_value=RESOLVED_FOLDER_ID),
        ) as resolver:
            response = await _start_imagen_job(
                imagen_service,
                job,
                sample_user,
                mock_executor,
                requested_folder_id,
            )

        resolver.assert_awaited_once_with(
            mock_media_repo.db, 1, sample_user, requested_folder_id
        )
        placeholder = mock_media_repo.create.call_args.args[0]
        assert placeholder.folder_id == RESOLVED_FOLDER_ID
        assert response.folder_id == RESOLVED_FOLDER_ID
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    @pytest.mark.parametrize("job", ["generate", "vto", "upscale"])
    async def test_start_job_with_invalid_output_folder_creates_nothing(
        self, job, imagen_service, mock_media_repo, sample_user
    ):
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
            await _start_imagen_job(
                imagen_service, job, sample_user, mock_executor, 999
            )

        assert exc_info.value.status_code == 422
        mock_media_repo.create.assert_not_called()
        mock_executor.submit.assert_not_called()

    @pytest.mark.anyio
    async def test_shared_workspace_routes_to_personal_and_guards_refs(
        self,
        _mock_generation_workspace,
        imagen_service,
        mock_media_repo,
        sample_user,
    ):
        repo_cls, auth_cls, ensure_refs = _mock_generation_workspace
        shared_ws = MagicMock(id=30, scope="private")
        personal_ws = MagicMock(id=10, scope="personal")
        auth_cls.return_value.authorize.return_value = shared_ws
        repo_cls.return_value.ensure_personal_workspace.return_value = (
            personal_ws
        )
        mock_media_repo.create.side_effect = _assign_placeholder_id
        mock_executor = MagicMock()

        response = await imagen_service.start_image_generation_job(
            request_dto=CreateImagenDto(
                workspace_id=30,
                prompt="Brand shot",
                source_asset_ids=[5],
                reference_video={"id": 88, "type": "media_item", "index": 0},
            ),
            user=sample_user,
            executor=mock_executor,
        )

        ensure_refs.assert_awaited_once_with(
            mock_media_repo.db,
            sample_user,
            media_item_ids=[88],
            source_asset_ids=[5],
        )
        assert response.workspace_id == 10
        submitted_dto = mock_executor.submit.call_args.kwargs["request_dto"]
        assert submitted_dto.workspace_id == 10
        assert submitted_dto.context_workspace_id == 30

        vto_response = await imagen_service.start_vto_generation_job(
            request_dto=VtoDto(
                workspace_id=30,
                context_workspace_id=30,
                person_image={"source_asset_id": 11},
                top_image={
                    "source_media_item": {"media_item_id": 12, "media_index": 0}
                },
            ),
            user=sample_user,
            executor=mock_executor,
        )
        assert vto_response.workspace_id == 10
        vto_worker_dto = mock_executor.submit.call_args.kwargs["request_dto"]
        assert vto_worker_dto.workspace_id == 10
        assert vto_worker_dto.context_workspace_id == 30

        ensure_refs.side_effect = HTTPException(status_code=403, detail="Nope")
        mock_media_repo.create.reset_mock()
        with pytest.raises(HTTPException) as exc_info:
            await imagen_service.start_vto_generation_job(
                request_dto=VtoDto(
                    workspace_id=30,
                    person_image={"source_asset_id": 999},
                    top_image={"source_asset_id": 998},
                ),
                user=sample_user,
                executor=mock_executor,
            )
        assert exc_info.value.status_code == 403
        mock_media_repo.create.assert_not_called()

    @pytest.mark.anyio
    async def test_get_media_item_with_presigned_urls_success(
        self,
        imagen_service,
        mock_media_repo,
    ):
        media_item = MediaItemModel(
            id=111,
            workspace_id=1,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            aspect_ratio="1:1",
            gcs_uris=["gs://bucket/image.png"],
            original_gcs_uris=[],
        )
        mock_media_repo.get_by_id.return_value = media_item

        imagen_service.iam_signer_credentials = MagicMock()
        imagen_service.iam_signer_credentials.generate_presigned_url.return_value = (
            "https://signed.url/image.png"
        )

        # Call
        response = await imagen_service.get_media_item_with_presigned_urls(
            media_id=111
        )

        assert response is not None
        assert response.id == 111
        assert "https://signed.url/image.png" in response.presigned_urls


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)

    # Mock WorkerDatabase Context
    mock_db_context = AsyncMock()
    # Use MagicMock so calling it returns the context manager directly, not a coroutine
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    # Mock GenAI SDK client
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    mock_thumb_mu.return_value = "gs://bucket/thumb_0.png"
    mock_thumb_is.return_value = "gs://bucket/thumb_0.png"

    # Patch Repos inside _async_worker execution
    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository",
        ) as mock_source_asset_repo_class,
        patch(
            "src.images.imagen_service.GeminiService",
        ) as mock_gemini_service_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
        patch(
            "src.images.imagen_service.IamSignerCredentials",
        ) as mock_iam_class,
        patch(
            "src.images.imagen_service.gemini_generate_image",
        ) as mock_gemini_gen,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_gemini_service = AsyncMock()
        mock_gemini_service.enhance_prompt_from_dto.return_value = (
            "Enhanced Prompt"
        )
        mock_gemini_service_class.return_value = mock_gemini_service

        mock_gcs = AsyncMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs_class.return_value = mock_gcs

        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_0.png"
        mock_result.image.mime_type = MimeTypeEnum.IMAGE_PNG
        mock_gemini_gen.return_value = (mock_result, None)

        # Call the worker function
        _process_image_in_background(
            media_item_id=123,
            request_dto=sample_create_imagen_dto,
            current_user=sample_user,
        )

        # Assertions
        mock_media_repo.update.assert_called_once()
        args, kwargs = mock_media_repo.update.call_args
        assert args[0] == 123
        update_data = args[1]
        assert update_data["status"] == JobStatusEnum.COMPLETED
        assert "gs://bucket/output_0.png" in update_data["gcs_uris"]


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_gemini_model(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import GenerationModelEnum

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.google_search = False
    sample_create_imagen_dto.resolution = "1024x1024"

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_gemini.png"
        mock_gemini_gen.return_value = (mock_result, None)

        with (
            patch(
                "src.images.imagen_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.images.imagen_service.GeminiService",
            ) as mock_gemini_service_class,
            patch(
                "src.images.imagen_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_gemini_service = AsyncMock()
            mock_gemini_service.enhance_prompt_from_dto.return_value = (
                "Enhanced Prompt"
            )
            mock_gemini_service_class.return_value = mock_gemini_service

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs

            _process_image_in_background(
                media_item_id=124,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_gemini_gen.assert_called_once()
            mock_media_repo.update.assert_called_once()


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_with_upscale(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    sample_create_imagen_dto.upscale_factor = "x4"

    # Worker database mocks
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.GeminiService",
        ) as mock_gemini_service_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
        patch(
            "src.images.imagen_service.ImagenService.upscale_image",
        ) as mock_upscale_method,
        patch(
            "src.images.imagen_service.gemini_generate_image",
        ) as mock_gemini_gen,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_gemini_service = AsyncMock()
        mock_gemini_service.enhance_prompt_from_dto.return_value = (
            "Enhanced Prompt"
        )
        mock_gemini_service_class.return_value = mock_gemini_service

        mock_gcs = AsyncMock()
        mock_gcs.bucket_name = config_service.GENMEDIA_BUCKET
        mock_gcs_class.return_value = mock_gcs

        mock_result = MagicMock()
        mock_result.image.gcs_uri = (
            f"gs://{config_service.GENMEDIA_BUCKET}/generated.png"
        )
        mock_result.image.mime_type = MimeTypeEnum.IMAGE_PNG
        mock_gemini_gen.return_value = (mock_result, None)

        # Mock upscale result
        mock_upscale_result = MagicMock()
        mock_upscale_result.image.gcs_uri = (
            f"gs://{config_service.GENMEDIA_BUCKET}/upscaled.png"
        )
        mock_upscale_method.return_value = mock_upscale_result

        _process_image_in_background(
            media_item_id=125,
            request_dto=sample_create_imagen_dto,
            current_user=sample_user,
        )

        mock_upscale_method.assert_called_once()
        mock_media_repo.update.assert_called_once()
        args, kwargs = mock_media_repo.update.call_args
        update_data = args[1]
        assert (
            f"gs://{config_service.GENMEDIA_BUCKET}/upscaled.png"
            in update_data["gcs_uris"]
        )


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_gemini_image_to_image(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import GenerationModelEnum
    from src.common.schema.media_item_model import SourceMediaItemLink

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.source_media_items = [
        SourceMediaItemLink(
            media_item_id=999, media_index=0, role=AssetRoleEnum.INPUT
        ),
    ]

    # Worker database mocks
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_gemini_i2i.png"
        mock_gemini_gen.return_value = (mock_result, None)

        with (
            patch(
                "src.images.imagen_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.images.imagen_service.GcsService",
            ) as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            # Mock source media item fetch
            source_item = MediaItemModel(
                workspace_id=1,
                user_email="admin@test.com",
                model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
                prompt="Source",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                aspect_ratio=AspectRatioEnum.RATIO_1_1,
                gcs_uris=["gs://b/source.png"],
            )
            mock_media_repo.get_by_id.return_value = source_item

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs
            mock_gcs.download_bytes_from_gcs.return_value = b"fake-source-bytes"

            _process_image_in_background(
                media_item_id=126,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_gemini_gen.assert_called_once()
            mock_media_repo.update.assert_called_once()


def test_gemini_generate_image_base64_reconstruct(mock_gcs_service):

    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_candidate = MagicMock()
    mock_part = MagicMock()
    mock_part.inline_data.data = "YmFzZTY0X2ltYWdl"  # base64 for 'base64_image'
    mock_part.inline_data.mime_type = "image/png"
    mock_candidate.content.parts = [mock_part]
    mock_response.candidates = [mock_candidate]
    mock_client.models.generate_content.return_value = mock_response

    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/out.png"

    image_obj, grounding_metadata = gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt="Test",
        model=GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW,
        bucket_name="bucket",
    )

    assert image_obj.image.gcs_uri == "gs://bucket/out.png"

    assert image_obj.image.mime_type == "image/png"

    mock_gcs_service.store_to_gcs.assert_called_once()


def test_gemini_generate_image_auto_aspect_ratio(mock_gcs_service):
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_candidate = MagicMock()
    mock_part = MagicMock()
    mock_part.inline_data.data = "YmFzZTY0X2ltYWdl"
    mock_part.inline_data.mime_type = "image/png"
    mock_candidate.content.parts = [mock_part]
    mock_response.candidates = [mock_candidate]
    mock_client.models.generate_content.return_value = mock_response

    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/out.png"

    image_obj, grounding_metadata = gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt="Test Auto Ratio",
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
        aspect_ratio=AspectRatioEnum.AUTO,
    )

    assert image_obj.image.gcs_uri == "gs://bucket/out.png"
    # Verify that types.GenerateContentConfig was called with image_config.aspect_ratio == None
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    config = call_kwargs.get("config")
    assert config is not None
    assert config.image_config.aspect_ratio is None


def test_gemini_generate_image_skips_thought_images_for_high_res(
    mock_gcs_service,
):
    from google.genai import types

    mock_client = MagicMock()
    thought_img_part = types.Part(
        thought=True,
        inline_data=types.Blob(data=b"draft-1k-bytes", mime_type="image/png"),
    )
    thought_text_part = types.Part(thought=True, text="Drafting layout")
    final_img_part = types.Part(
        thought=False,
        inline_data=types.Blob(data=b"final-4k-bytes", mime_type="image/png"),
    )
    response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[thought_img_part, thought_text_part, final_img_part],
                )
            )
        ]
    )
    mock_client.models.generate_content.return_value = response
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/final-4k.png"

    image_obj, _ = gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt="High resolution studio product photo",
        model=GenerationModelEnum.GEMINI_3_PRO_IMAGE,
        bucket_name="bucket",
        resolution="4K",
    )

    assert image_obj is not None
    assert image_obj.image.gcs_uri == "gs://bucket/final-4k.png"
    mock_gcs_service.store_to_gcs.assert_called_once()
    assert (
        mock_gcs_service.store_to_gcs.call_args.kwargs["contents"]
        == b"final-4k-bytes"
    )
    config = mock_client.models.generate_content.call_args.kwargs["config"]
    assert config.image_config.image_size == "4K"


def test_gemini_generate_image_returns_none_when_only_thought_images(
    mock_gcs_service,
):
    from google.genai import types

    mock_client = MagicMock()
    thought_img_part = types.Part(
        thought=True,
        inline_data=types.Blob(data=b"draft-1k-bytes", mime_type="image/png"),
    )
    response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[thought_img_part])
            )
        ]
    )
    mock_client.models.generate_content.return_value = response

    image_obj, grounding = gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt="Only thought draft",
        model=GenerationModelEnum.GEMINI_3_PRO_IMAGE,
        bucket_name="bucket",
        resolution="2K",
    )

    assert image_obj is None
    assert grounding is None
    mock_gcs_service.store_to_gcs.assert_not_called()


def test_gemini_generate_image_prefers_last_non_thought_image(
    mock_gcs_service,
):
    from google.genai import types

    mock_client = MagicMock()
    first_part = types.Part(
        inline_data=types.Blob(data=b"first-bytes", mime_type="image/png"),
    )
    final_part = types.Part(
        inline_data=types.Blob(data=b"final-2k-bytes", mime_type="image/jpeg"),
    )
    response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model", parts=[first_part, final_part]
                )
            )
        ]
    )
    mock_client.models.generate_content.return_value = response
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/final-2k.jpg"

    image_obj, _ = gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt="Multi-part response",
        model=GenerationModelEnum.GEMINI_3_PRO_IMAGE,
        bucket_name="bucket",
        resolution="2K",
    )

    assert image_obj is not None
    assert image_obj.image.gcs_uri == "gs://bucket/final-2k.jpg"
    assert image_obj.image.mime_type == "image/jpeg"
    mock_gcs_service.store_to_gcs.assert_called_once()
    assert (
        mock_gcs_service.store_to_gcs.call_args.kwargs["contents"]
        == b"final-2k-bytes"
    )


def _make_gemini_image_response(data: bytes = b"generated-img-bytes"):
    from google.genai import types

    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            inline_data=types.Blob(
                                data=data, mime_type="image/png"
                            )
                        )
                    ],
                )
            )
        ]
    )


def test_gemini_generate_image_i2i_adds_typography_preservation_guidance(
    mock_gcs_service,
):
    from google.genai import types
    from src.multimodal.gemini_service import (
        GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE,
    )

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = (
        _make_gemini_image_response()
    )
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/product.png"

    ref_img = types.Image(
        gcs_uri="gs://bucket/reference-bottle.png",
        mime_type="image/png",
    )
    user_prompt = "Place this beverage bottle on a sunlit marble counter."

    image_obj, _ = gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt=user_prompt,
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
        reference_images=[ref_img],
    )

    assert image_obj is not None
    sent_contents = mock_client.models.generate_content.call_args.kwargs[
        "contents"
    ]
    assert len(sent_contents[0].parts) == 2
    assert (
        sent_contents[0].parts[0].text
        == f"{user_prompt}\n\n{GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE}"
    )
    assert (
        sent_contents[0].parts[1].file_data.file_uri
        == "gs://bucket/reference-bottle.png"
    )


@pytest.mark.parametrize(
    ("case_name", "part_factory", "expected_part_count"),
    [
        (
            "uri_image",
            lambda t: [
                t.Part.from_uri(
                    file_uri="gs://bucket/reference-box.png",
                    mime_type="image/png",
                )
            ],
            2,
        ),
        (
            "bytes_inline_image_uppercase_mime",
            lambda t: [
                t.Part.from_bytes(
                    data=b"\x89PNG\r\n\x1a\n",
                    mime_type="IMAGE/PNG",
                )
            ],
            2,
        ),
        (
            "mixed_video_then_image",
            lambda t: [
                t.Part.from_uri(
                    file_uri="gs://bucket/clip.mp4",
                    mime_type="video/mp4",
                ),
                t.Part.from_bytes(
                    data=b"\x89PNG\r\n\x1a\n",
                    mime_type="image/jpeg",
                ),
            ],
            3,
        ),
    ],
)
def test_gemini_generate_image_i2i_with_image_reference_part_adds_guidance(
    mock_gcs_service,
    case_name,
    part_factory,
    expected_part_count,
):
    from google.genai import types
    from src.multimodal.gemini_service import (
        GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE,
    )

    del case_name
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = (
        _make_gemini_image_response()
    )
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/product-part.png"

    user_prompt = "Show this product box in a studio lightbox."
    gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt=user_prompt,
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
        reference_parts=part_factory(types),
    )

    sent_contents = mock_client.models.generate_content.call_args.kwargs[
        "contents"
    ]
    assert len(sent_contents[0].parts) == expected_part_count
    assert (
        sent_contents[0].parts[0].text
        == f"{user_prompt}\n\n{GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE}"
    )


def test_gemini_generate_image_text_to_image_leaves_prompt_unchanged(
    mock_gcs_service,
):
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = (
        _make_gemini_image_response()
    )
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/t2i.png"

    user_prompt = "A minimalist ceramic mug on an oak desk"
    gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt=user_prompt,
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
    )

    sent_contents = mock_client.models.generate_content.call_args.kwargs[
        "contents"
    ]
    assert len(sent_contents[0].parts) == 1
    assert sent_contents[0].parts[0].text == user_prompt


@pytest.mark.parametrize(
    ("case_name", "ref_images_factory", "ref_parts_factory"),
    [
        (
            "video_uri_only",
            lambda _t: None,
            lambda t: [
                t.Part.from_uri(
                    file_uri="gs://bucket/clip.mp4",
                    mime_type="video/mp4",
                )
            ],
        ),
        (
            "text_part_only",
            lambda _t: None,
            lambda t: [t.Part.from_text(text="auxiliary note")],
        ),
        (
            "non_image_inline_bytes",
            lambda _t: None,
            lambda t: [
                t.Part.from_bytes(
                    data=b"audio-bytes",
                    mime_type="audio/wav",
                )
            ],
        ),
        (
            "empty_reference_image_placeholder",
            lambda t: [t.Image()],
            lambda _t: None,
        ),
    ],
)
def test_gemini_generate_image_video_only_reference_leaves_prompt_unchanged(
    mock_gcs_service,
    case_name,
    ref_images_factory,
    ref_parts_factory,
):
    from google.genai import types

    del case_name
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = (
        _make_gemini_image_response()
    )
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/vidref.png"

    user_prompt = "Capture a keyframe inspired by this video."
    gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt=user_prompt,
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
        reference_images=ref_images_factory(types),
        reference_parts=ref_parts_factory(types),
    )

    sent_contents = mock_client.models.generate_content.call_args.kwargs[
        "contents"
    ]
    assert sent_contents[0].parts[0].text == user_prompt


def test_gemini_generate_image_i2i_does_not_duplicate_existing_guidance(
    mock_gcs_service,
):
    from google.genai import types

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = (
        _make_gemini_image_response()
    )
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/dedup.png"

    ref_img = types.Image(
        gcs_uri="gs://bucket/reference-label.png",
        mime_type="image/png",
    )
    enhanced_prompt = (
        "**Text & Label Fidelity:** Reproduce labels verbatim.\n\n"
        "**User's Request:** Place product on slate table."
    )
    gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt=enhanced_prompt,
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
        reference_images=[ref_img],
    )

    sent_contents = mock_client.models.generate_content.call_args.kwargs[
        "contents"
    ]
    sent_text = sent_contents[0].parts[0].text
    assert sent_text == enhanced_prompt
    assert sent_text.count("**Text & Label Fidelity:**") == 1


def test_gemini_generate_image_respects_preserve_reference_text_false(
    mock_gcs_service,
):
    from google.genai import types

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = (
        _make_gemini_image_response()
    )
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/upscale.png"

    ref_img = types.Image(
        gcs_uri="gs://bucket/reference.png",
        mime_type="image/png",
    )
    upscale_prompt = "Upscale and enhance this image to ultra-high resolution."
    gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt=upscale_prompt,
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
        reference_images=[ref_img],
        preserve_reference_text=False,
    )

    sent_contents = mock_client.models.generate_content.call_args.kwargs[
        "contents"
    ]
    assert sent_contents[0].parts[0].text == upscale_prompt


def test_gemini_generate_image_rejects_non_gemini_model(mock_gcs_service):
    with pytest.raises(ValueError, match="not a Gemini image model"):
        gemini_generate_image(
            gcs_service=mock_gcs_service,
            vertexai_client=MagicMock(),
            prompt="Place product on marble.",
            model=GenerationModelEnum.IMAGEN_4_001,
            bucket_name="bucket",
        )


def test_build_gemini_image_prompt_whitespace_only_returns_guidance():
    from src.images.imagen_service import build_gemini_image_prompt
    from src.multimodal.gemini_service import (
        GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE,
    )

    result = build_gemini_image_prompt("   ", has_reference_images=True)
    assert result == GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE


@pytest.mark.anyio
async def test_gemini_i2i_enhanced_prompt_not_duplicated_by_generator(
    mock_gcs_service,
):
    from google.genai import types
    from src.multimodal.gemini_service import (
        GEMINI_I2I_TEXT_PRESERVATION_HEADER,
        GeminiService,
        PromptTargetEnum,
    )

    with patch("src.multimodal.gemini_service.GeminiModelSetup.init"):
        gemini_svc = GeminiService()

    dto = CreateImagenDto(
        prompt="Place this glass jar on a wooden shelf.",
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        workspace_id=1,
        source_asset_ids=[99],
        enhance_prompt=True,
    )
    enhanced = await gemini_svc.enhance_prompt_from_dto(
        dto, PromptTargetEnum.IMAGE
    )

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = (
        _make_gemini_image_response()
    )
    mock_gcs_service.store_to_gcs.return_value = "gs://bucket/jar.png"
    ref_img = types.Image(
        gcs_uri="gs://bucket/jar-ref.png", mime_type="image/png"
    )

    gemini_generate_image(
        gcs_service=mock_gcs_service,
        vertexai_client=mock_client,
        prompt=enhanced,
        model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        bucket_name="bucket",
        reference_images=[ref_img],
    )

    sent_text = (
        mock_client.models.generate_content.call_args.kwargs["contents"][0]
        .parts[0]
        .text
    )
    assert sent_text == enhanced
    assert sent_text.count(GEMINI_I2I_TEXT_PRESERVATION_HEADER) == 1


@pytest.mark.anyio
async def test_upscale_image_passes_preserve_reference_text_false(
    imagen_service,
):
    from google.genai import types

    buf = io.BytesIO()
    PILImage.new("RGB", (64, 64), color="white").save(buf, format="PNG")
    imagen_service.gcs_service.download_bytes_from_gcs.return_value = (
        buf.getvalue()
    )
    request_dto = UpscaleImagenDto(
        user_image="gs://test-bucket/source.png",
        upscale_factor="x2",
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        image_preservation_factor=0.3,
    )

    with (
        patch(
            "src.images.imagen_service.GenAIModelSetup.get_global_client",
            return_value=MagicMock(),
        ),
        patch(
            "src.images.imagen_service.gemini_generate_image",
            return_value=(
                types.GeneratedImage(
                    image=types.Image(
                        gcs_uri="gs://test-bucket/out.png",
                        mime_type="image/png",
                    )
                ),
                None,
            ),
        ) as mock_gen,
    ):
        await imagen_service.upscale_image(request_dto)

    mock_gen.assert_called_once()
    assert mock_gen.call_args.kwargs["preserve_reference_text"] is False


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_regional_client")
def test_process_vto_in_background_sync(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)

    # Mock WorkerDatabase Context
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    # Mock GenAI SDK client
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    # response structure for recontext_image usually returns GeneratedImage
    mock_response = MagicMock()
    mock_generated_image = MagicMock()
    mock_generated_image.image.gcs_uri = "gs://bucket/output_vto.png"
    mock_response.generated_images = [mock_generated_image]
    mock_client.models.recontext_image.return_value = mock_response

    sample_vto_dto = VtoDto(
        workspace_id=1,
        person_image=VtoInputLink(source_asset_id=101),
        top_image=VtoInputLink(source_asset_id=102),
    )

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository",
        ) as mock_source_asset_repo_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_sa_repo = AsyncMock()
        mock_source_asset_repo_class.return_value = mock_sa_repo

        # Setup source asset mock returns for get_by_id
        person_asset = MagicMock()
        person_asset.id = 101
        person_asset.workspace_id = 1
        person_asset.deleted_at = None
        person_asset.gcs_uri = "gs://bucket/person.png"

        top_asset = MagicMock()
        top_asset.id = 102
        top_asset.workspace_id = 1
        top_asset.deleted_at = None
        top_asset.gcs_uri = "gs://bucket/garment.png"

        def get_by_id_side_effect(asset_id):
            if asset_id == 101:
                return person_asset
            if asset_id == 102:
                return top_asset
            return None

        mock_sa_repo.get_by_id.side_effect = get_by_id_side_effect

        mock_gcs = MagicMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs.download_bytes_from_gcs.return_value = b"fake_bytes"
        mock_gcs.store_to_gcs.return_value = "gs://bucket/output_vto.png"
        mock_gcs_class.return_value = mock_gcs

        # Call
        _process_vto_in_background(
            media_item_id=222,
            request_dto=sample_vto_dto,
            current_user=sample_user,
        )

        args, kwargs = mock_media_repo.update.call_args
        assert args[0] == 222
        assert args[1]["status"] == JobStatusEnum.COMPLETED


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
def test_process_upload_upscale_in_background_sync(
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)

    # Mock WorkerDatabase Context
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository",
        ) as mock_source_asset_repo_class,
        patch(
            "src.images.imagen_service.ImagenService",
        ) as mock_imagen_service_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
        patch(
            "src.images.imagen_service.IamSignerCredentials",
        ) as mock_iam_signer_class,
        patch(
            "src.images.imagen_service.GeminiService",
        ) as mock_gemini_service_class,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_sa_repo = AsyncMock()
        mock_source_asset_repo_class.return_value = mock_sa_repo

        # Mock upscale_image on ImagenService
        mock_imagen_service = AsyncMock()
        mock_imagen_service_class.return_value = mock_imagen_service

        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/upscaled.png"
        mock_imagen_service.upscale_image.return_value = mock_result

        mock_gcs = AsyncMock()
        mock_gcs_class.return_value = mock_gcs

        # Mock existing asset return for Case 2
        existing_asset = MagicMock()
        existing_asset.id = 301
        existing_asset.workspace_id = 1
        existing_asset.deleted_at = None
        existing_asset.scope = "private"
        existing_asset.gcs_uri = (
            f"gs://{config_service.GENMEDIA_BUCKET}/original.png"
        )
        mock_sa_repo.get_by_id.return_value = existing_asset

        # Call the worker
        _process_upload_upscale_in_background(
            media_item_id=333,
            workspace_id=1,
            user=sample_user,
            gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/original.png",
            file_bytes=None,
            filename=None,
            upscale_factor="x4",
            aspect_ratio=None,
            source_asset_id=301,
        )

        args, kwargs = mock_media_repo.update.call_args
        assert args[0] == 333
        assert args[1]["status"] == JobStatusEnum.COMPLETED


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
def test_process_upload_upscale_in_background_metadata_uses_configured_model(
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.config.config_service import config_service

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository",
        ) as mock_source_asset_repo_class,
        patch(
            "src.images.imagen_service.ImagenService",
        ) as mock_imagen_service_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
        patch(
            "src.images.imagen_service.IamSignerCredentials",
        ),
        patch(
            "src.images.imagen_service.GeminiService",
        ) as mock_gemini_service_class,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_sa_repo = AsyncMock()
        mock_source_asset_repo_class.return_value = mock_sa_repo

        mock_imagen_service = AsyncMock()
        mock_imagen_service_class.return_value = mock_imagen_service

        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/upscaled.png"
        mock_imagen_service.upscale_image.return_value = mock_result

        mock_gcs = AsyncMock()
        mock_gcs_class.return_value = mock_gcs

        existing_asset = MagicMock()
        existing_asset.id = 301
        existing_asset.workspace_id = 1
        existing_asset.deleted_at = None
        existing_asset.scope = "private"
        existing_asset.gcs_uri = (
            f"gs://{config_service.GENMEDIA_BUCKET}/original.png"
        )
        existing_asset.titles = None
        existing_asset.descriptions = None
        existing_asset.original_filename = None
        mock_sa_repo.get_by_id.return_value = existing_asset

        mock_gemini_service = MagicMock()
        mock_gemini_service.generate_media_metadata.return_value = {
            "titles": ["Upscaled Title"],
            "descriptions": ["Upscaled Description"],
        }
        mock_gemini_service_class.return_value = mock_gemini_service

        _process_upload_upscale_in_background(
            media_item_id=334,
            workspace_id=1,
            user=sample_user,
            gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/original.png",
            file_bytes=None,
            filename=None,
            upscale_factor="x4",
            aspect_ratio=None,
            source_asset_id=301,
        )

        mock_gemini_service.generate_media_metadata.assert_called_once()
        metadata_kwargs = (
            mock_gemini_service.generate_media_metadata.call_args.kwargs
        )
        assert metadata_kwargs["model_name"] == config_service.GEMINI_MODEL_ID
        assert metadata_kwargs["model_name"] == "gemini-4-argon"
        assert metadata_kwargs["mime_type"] == "image/png"

        # JPEG upload-upscale forwards image/jpeg to generate_media_metadata
        mock_gemini_service.generate_media_metadata.reset_mock()
        existing_asset.gcs_uri = (
            f"gs://{config_service.GENMEDIA_BUCKET}/original.jpg"
        )
        existing_asset.mime_type = MimeTypeEnum.IMAGE_JPEG
        mock_result.image.gcs_uri = (
            f"gs://{config_service.GENMEDIA_BUCKET}/upscaled.jpg"
        )
        _process_upload_upscale_in_background(
            media_item_id=335,
            workspace_id=1,
            user=sample_user,
            gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/original.jpg",
            file_bytes=None,
            filename=None,
            upscale_factor="x4",
            aspect_ratio=None,
            source_asset_id=301,
            mime_type="image/jpeg",
        )
        jpeg_metadata_kwargs = (
            mock_gemini_service.generate_media_metadata.call_args.kwargs
        )
        assert jpeg_metadata_kwargs["mime_type"] == "image/jpeg"


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
def test_process_upload_upscale_in_background_sync_new_file(
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)

    # Mock WorkerDatabase Context
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository",
        ) as mock_source_asset_repo_class,
        patch(
            "src.source_assets.source_asset_service.SourceAssetService",
        ) as mock_sa_service_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
        patch(
            "src.images.imagen_service.IamSignerCredentials",
        ) as mock_iam_signer_class,
        patch(
            "src.images.imagen_service.GeminiService",
        ) as mock_gemini_service_class,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_sa_repo = AsyncMock()
        mock_source_asset_repo_class.return_value = mock_sa_repo

        # Mock SourceAssetService.upload_asset
        mock_sa_service = AsyncMock()
        mock_sa_service_class.return_value = mock_sa_service
        mock_asset_response = MagicMock()
        mock_asset_response.id = 501
        mock_asset_response.gcs_uri = "gs://bucket/upscaled.png"
        mock_asset_response.original_gcs_uri = "gs://bucket/original.png"
        mock_sa_service.upload_asset.return_value = mock_asset_response

        mock_gcs = AsyncMock()
        mock_gcs_class.return_value = mock_gcs

        with patch(
            "src.images.imagen_service.upscale_bytes_via_nb3",
            new=AsyncMock(
                return_value=(b"up", "image/png", "gs://bucket/nb3-up.png")
            ),
        ) as mock_nb3_up:
            # Call the worker with file_bytes (Case 1)
            _process_upload_upscale_in_background(
                media_item_id=444,
                workspace_id=1,
                user=sample_user,
                gcs_uri="",
                file_bytes=b"fake_bytes",
                filename="test.png",
                upscale_factor="x4",
                aspect_ratio=None,
                source_asset_id=None,
            )

        assert (
            mock_sa_service.upload_asset.call_args.kwargs["upscale_factor"]
            is None
        )
        mock_nb3_up.assert_awaited_once()
        args, kwargs = mock_media_repo.update.call_args
        assert args[0] == 444
        assert args[1]["status"] == JobStatusEnum.COMPLETED
        assert args[1]["gcs_uris"] == ["gs://bucket/nb3-up.png"]


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
def test_process_upload_upscale_nb3_large_image_and_failure(
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_user,
):
    """Direct file_bytes NB3 worker supports >17MP inputs and fails closed on upstream errors."""
    import io as _io
    from PIL import Image as _PILImage
    from src.images.nano_banana_3_adapter import NanoBanana3ApiError

    _ = (mock_thumb_mu, mock_thumb_is)
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    # 2400x2000 * (x2^2) = 19.2MP > legacy 17MP Imagen-4 cap.
    buf = _io.BytesIO()
    _PILImage.new("RGB", (2400, 2000), color="navy").save(buf, format="PNG")
    large_png = buf.getvalue()

    with (
        patch("src.images.imagen_service.MediaRepository") as mock_mr_cls,
        patch("src.images.imagen_service.SourceAssetRepository"),
        patch(
            "src.source_assets.source_asset_service.SourceAssetService"
        ) as mock_sa_cls,
        patch("src.images.imagen_service.GcsService") as mock_gcs_cls,
        patch("src.images.imagen_service.IamSignerCredentials"),
        patch("src.images.imagen_service.GeminiService"),
        patch(
            "src.images.imagen_service.upscale_bytes_via_nb3",
            new=AsyncMock(
                return_value=(b"up", "image/png", "gs://bucket/nb3-4k.png")
            ),
        ) as mock_nb3_up,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo.db = AsyncMock()
        mock_mr_cls.return_value = mock_media_repo
        mock_sa = AsyncMock()
        mock_sa_cls.return_value = mock_sa
        mock_sa.upload_asset.return_value = MagicMock(
            id=701,
            gcs_uri="gs://bucket/orig-large.png",
            original_gcs_uri="gs://bucket/orig-large.png",
            titles=["Large"],
            descriptions=["Desc"],
        )
        mock_gcs_cls.return_value = MagicMock()

        _process_upload_upscale_in_background(
            media_item_id=777,
            workspace_id=1,
            user=sample_user,
            gcs_uri="",
            file_bytes=large_png,
            filename="large.png",
            upscale_factor="x2",
            aspect_ratio=None,
            source_asset_id=None,
        )
        assert mock_sa.upload_asset.call_args.kwargs["upscale_factor"] is None
        mock_nb3_up.assert_awaited_once()
        upd = mock_media_repo.update.call_args.args[1]
        assert upd["status"] == JobStatusEnum.COMPLETED
        assert upd["gcs_uris"] == ["gs://bucket/nb3-4k.png"]

        # Upstream NB3 failure must mark FAILED rather than falling back to original bytes.
        mock_media_repo.update.reset_mock()
        mock_nb3_up.side_effect = NanoBanana3ApiError(503, "Backend overloaded")
        _process_upload_upscale_in_background(
            media_item_id=778,
            workspace_id=1,
            user=sample_user,
            gcs_uri="",
            file_bytes=large_png,
            filename="large.png",
            upscale_factor="x2",
            aspect_ratio=None,
            source_asset_id=None,
        )
        fail_upd = mock_media_repo.update.call_args.args[1]
        assert fail_upd["status"] == JobStatusEnum.FAILED
        assert "Backend overloaded" in (fail_upd["error_message"] or "")


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_regional_client")
def test_process_vto_in_background_sync_media_item(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)

    # Mock WorkerDatabase Context
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    # Mock GenAI SDK client
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    # response structure for recontext_image usually returns GeneratedImage
    mock_response = MagicMock()
    mock_generated_image = MagicMock()
    mock_generated_image.image.gcs_uri = "gs://bucket/output_vto.png"
    mock_response.generated_images = [mock_generated_image]
    mock_client.models.recontext_image.return_value = mock_response

    sample_vto_dto = VtoDto(
        workspace_id=1,
        person_image=VtoInputLink(
            source_media_item=VtoSourceMediaItemLink(
                media_item_id=111, media_index=0
            ),
        ),
        top_image=VtoInputLink(source_asset_id=102),
    )

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository",
        ) as mock_source_asset_repo_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_sa_repo = AsyncMock()
        mock_source_asset_repo_class.return_value = mock_sa_repo

        # Setup media item return for person_image
        parent_item = MagicMock()
        parent_item.id = 111
        parent_item.workspace_id = 1
        parent_item.deleted_at = None
        parent_item.gcs_uris = ["gs://bucket/person_gen.png"]

        # Make get_by_id return parent_item if id matches 111
        def get_by_id_media_side_effect(media_id):
            if media_id == 111:
                return parent_item
            return None

        mock_media_repo.get_by_id.side_effect = get_by_id_media_side_effect

        # Setup source asset return for top clothing
        top_asset = MagicMock()
        top_asset.id = 102
        top_asset.workspace_id = 1
        top_asset.deleted_at = None
        top_asset.gcs_uri = "gs://bucket/garment.png"
        mock_sa_repo.get_by_id.return_value = top_asset

        mock_gcs = MagicMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs.download_bytes_from_gcs.return_value = b"fake_bytes"
        mock_gcs.store_to_gcs.return_value = "gs://bucket/output_vto.png"
        mock_gcs_class.return_value = mock_gcs

        # Call
        _process_vto_in_background(
            media_item_id=223,
            request_dto=sample_vto_dto,
            current_user=sample_user,
        )

        args, kwargs = mock_media_repo.update.call_args
        assert args[0] == 223
        assert args[1]["status"] == JobStatusEnum.COMPLETED


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_edit_image(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)

    # Mock WorkerDatabase Context
    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    # Mock GenAI SDK client
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    # DTO with reference image
    request_dto = CreateImagenDto(
        workspace_id=1,
        prompt="Add a hat",
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
        source_asset_ids=[101],
    )

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository",
        ) as mock_source_asset_repo_class,
        patch(
            "src.images.imagen_service.GeminiService",
        ) as mock_gemini_service_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
        patch(
            "src.images.imagen_service.gemini_generate_image",
        ) as mock_gemini_gen,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_gemini_service = AsyncMock()
        mock_gemini_service.enhance_prompt_from_dto.return_value = (
            "Enhanced Prompt"
        )
        mock_gemini_service_class.return_value = mock_gemini_service

        mock_sa_repo = AsyncMock()
        mock_source_asset_repo_class.return_value = mock_sa_repo

        # Setup source asset return for the input
        asset = MagicMock()
        asset.id = 101
        asset.workspace_id = 1
        asset.deleted_at = None
        asset.gcs_uri = "gs://bucket/input.png"
        asset.mime_type = "image/png"
        mock_sa_repo.get_by_id.return_value = asset

        mock_gcs = AsyncMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs_class.return_value = mock_gcs

        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_edit.png"
        mock_result.image.mime_type = MimeTypeEnum.IMAGE_PNG
        mock_gemini_gen.return_value = (mock_result, None)

        # Call the worker
        _process_image_in_background(
            media_item_id=777,
            request_dto=request_dto,
            current_user=sample_user,
        )

        args, kwargs = mock_media_repo.update.call_args
        assert args[0] == 777
        assert args[1]["status"] == JobStatusEnum.COMPLETED


def test_create_imagen_dto_validation_failures():
    import pytest
    from pydantic import ValidationError

    from src.common.base_dto import GenerationModelEnum
    from src.images.dto.create_imagen_dto import CreateImagenDto

    # 1. Empty prompt
    with pytest.raises(ValidationError) as exc_info:
        CreateImagenDto(
            prompt="   ",
            workspace_id=1,
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
        )
    assert "Prompt cannot be empty" in str(exc_info.value)

    # 2. Too many inputs
    with pytest.raises(ValidationError) as exc_info:
        CreateImagenDto(
            prompt="Generate image",
            workspace_id=1,
            generation_model=GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
            source_asset_ids=[1, 2, 3],
        )
    assert "maximum" in str(exc_info.value)

    # 3. Invalid aspect ratio for model
    from src.common.base_dto import AspectRatioEnum

    with pytest.raises(ValidationError) as exc_info:
        CreateImagenDto(
            prompt="Generate image",
            workspace_id=1,
            generation_model=GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
            aspect_ratio=AspectRatioEnum.RATIO_1_4,
        )
    assert "is not supported" in str(exc_info.value)

    # 4. Invalid generation model for imagen
    with pytest.raises(ValidationError) as exc_info:
        CreateImagenDto(
            prompt="Generate image",
            workspace_id=1,
            generation_model=GenerationModelEnum.VEO_3_FAST,
        )
    assert "Invalid generation model" in str(exc_info.value)

    # 5. Simultaneous video reference and YouTube URL
    from src.common.base_dto import AssetReferenceDto

    with pytest.raises(ValidationError) as exc_info:
        CreateImagenDto(
            prompt="Video to image",
            workspace_id=1,
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            reference_video=AssetReferenceDto(id=10, type="source_asset"),
            external_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
    assert "Cannot provide both" in str(exc_info.value)


def test_upscale_imagen_dto_validation_failures():
    import pytest
    from pydantic import ValidationError

    from src.common.base_dto import GenerationModelEnum, MimeTypeEnum
    from src.images.dto.upscale_imagen_dto import UpscaleImagenDto

    # 1. Invalid model for upscale
    with pytest.raises(ValidationError) as exc_info:
        UpscaleImagenDto(
            generation_model=GenerationModelEnum.VEO_3_FAST,
            user_image="base64str",
        )
    assert "Invalid generation model" in str(exc_info.value)

    # 2. Invalid mime type
    with pytest.raises(ValidationError) as exc_info:
        UpscaleImagenDto(
            user_image="base64str", mime_type=MimeTypeEnum.AUDIO_WAV
        )
    assert "Invalid mime type" in str(exc_info.value)

    # 3. Invalid image_preservation_factor (< 0.0)
    with pytest.raises(ValidationError) as exc_info:
        UpscaleImagenDto(user_image="base64str", image_preservation_factor=-0.1)
    assert "image_preservation_factor must be between 0.0 and 1.0" in str(
        exc_info.value
    )

    # 4. Invalid image_preservation_factor (> 1.0)
    with pytest.raises(ValidationError) as exc_info:
        UpscaleImagenDto(user_image="base64str", image_preservation_factor=1.5)
    assert "image_preservation_factor must be between 0.0 and 1.0" in str(
        exc_info.value
    )


def test_vto_dto_validation_failures():
    import pytest
    from pydantic import ValidationError

    from src.images.dto.vto_dto import VtoDto, VtoInputLink

    # 1. Invalid VtoInputLink (Both provided)
    with pytest.raises(ValidationError) as exc_info:
        VtoInputLink(
            source_asset_id=1,
            source_media_item={"media_item_id": 1, "media_index": 0},
        )
    assert "Exactly one" in str(exc_info.value)

    # 2. VtoDto with no garment
    valid_input = VtoInputLink(source_asset_id=1)
    with pytest.raises(ValidationError) as exc_info:
        VtoDto(workspace_id=1, person_image=valid_input)
    assert "At least one garment" in str(exc_info.value)


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_video_ref_source_asset(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import AssetReferenceDto, GenerationModelEnum
    from src.source_assets.schema.source_asset_model import SourceAssetModel

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.reference_video = AssetReferenceDto(
        id=555, type="source_asset"
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_vto_asset.png"
        mock_gemini_gen.return_value = (mock_result, None)

        with (
            patch(
                "src.images.imagen_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.images.imagen_service.SourceAssetRepository"
            ) as mock_sa_repo_class,
            patch("src.images.imagen_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_sa_repo = AsyncMock()
            mock_sa_repo_class.return_value = mock_sa_repo
            mock_sa_repo.get_by_id.return_value = SourceAssetModel(
                workspace_id=1,
                user_id=1,
                user_email="admin@test.com",
                original_filename="video.mp4",
                file_hash="fakehash",
                mime_type="video/mp4",
                gcs_uri="gs://b/video.mp4",
            )

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs

            _process_image_in_background(
                media_item_id=200,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_gemini_gen.assert_called_once()
            mock_media_repo.update.assert_called_once()
            call_kwargs = mock_media_repo.update.call_args[0][1]
            assert call_kwargs["source_assets"][0]["asset_id"] == 555
            assert call_kwargs["source_assets"][0]["role"] == "video_reference"


def test_create_imagen_dto_flash_lite_accepts_video_references():
    from pydantic import ValidationError

    from src.common.base_dto import AssetReferenceDto, GenerationModelEnum
    from src.images.dto.create_imagen_dto import CreateImagenDto

    lite_model = GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE
    video_reference = AssetReferenceDto(id=10, type="source_asset")
    youtube_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    file_dto = CreateImagenDto(
        prompt="Video to image",
        workspace_id=1,
        generation_model=lite_model,
        reference_video=video_reference,
    )
    assert file_dto.generation_model == lite_model
    assert file_dto.reference_video == video_reference

    youtube_dto = CreateImagenDto(
        prompt="Video to image",
        workspace_id=1,
        generation_model=lite_model,
        external_url=youtube_url,
    )
    assert youtube_dto.external_url == youtube_url

    with pytest.raises(ValidationError) as exc_info:
        CreateImagenDto(
            prompt="Video to image",
            workspace_id=1,
            generation_model=lite_model,
            reference_video=video_reference,
            resolution="2K",
        )
    assert "only supports 1K resolution" in str(exc_info.value)


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_flash_lite_forwards_video_reference(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import AssetReferenceDto, GenerationModelEnum
    from src.source_assets.schema.source_asset_model import SourceAssetModel

    lite_model = GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE
    video_gcs_uri = "gs://b/lite_video.mp4"
    sample_create_imagen_dto.generation_model = lite_model
    sample_create_imagen_dto.resolution = "1K"
    sample_create_imagen_dto.reference_video = AssetReferenceDto(
        id=777, type="source_asset"
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    mock_genai_init.return_value = MagicMock()

    with (
        patch(
            "src.images.imagen_service.gemini_generate_image"
        ) as mock_gemini_gen,
        patch(
            "src.images.imagen_service.MediaRepository"
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository"
        ) as mock_sa_repo_class,
        patch("src.images.imagen_service.GcsService") as mock_gcs_class,
    ):
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_lite.png"
        mock_gemini_gen.return_value = (mock_result, None)

        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_sa_repo = AsyncMock()
        mock_sa_repo_class.return_value = mock_sa_repo
        mock_sa_repo.get_by_id.return_value = SourceAssetModel(
            workspace_id=1,
            user_id=1,
            user_email="admin@test.com",
            original_filename="lite_video.mp4",
            file_hash="fakehash",
            mime_type="video/mp4",
            gcs_uri=video_gcs_uri,
        )

        mock_gcs = AsyncMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs_class.return_value = mock_gcs

        _process_image_in_background(
            media_item_id=201,
            request_dto=sample_create_imagen_dto,
            current_user=sample_user,
        )

        mock_gemini_gen.assert_called_once()
        gen_kwargs = mock_gemini_gen.call_args.kwargs
        assert gen_kwargs["model"] == lite_model
        reference_parts = gen_kwargs["reference_parts"]
        assert len(reference_parts) == 1
        assert reference_parts[0].file_data.file_uri == video_gcs_uri

        mock_media_repo.update.assert_called_once()
        linked_asset = mock_media_repo.update.call_args[0][1]["source_assets"][
            0
        ]
        assert linked_asset["asset_id"] == 777
        assert linked_asset["role"] == "video_reference"


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_video_ref_media_item(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import (
        AssetReferenceDto,
        GenerationModelEnum,
        MimeTypeEnum,
    )

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.reference_video = AssetReferenceDto(
        id=666, type="media_item", index=0
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_vto_mi.png"
        mock_gemini_gen.return_value = (mock_result, None)

        with (
            patch(
                "src.images.imagen_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.images.imagen_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_media_repo.get_by_id.return_value = MediaItemModel(
                workspace_id=1,
                user_email="admin@test.com",
                model=GenerationModelEnum.VEO_3_QUALITY,
                prompt="Video",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                aspect_ratio=AspectRatioEnum.RATIO_16_9,
                gcs_uris=["gs://b/video.mp4"],
            )

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs

            _process_image_in_background(
                media_item_id=201,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_gemini_gen.assert_called_once()
            mock_media_repo.update.assert_called_once()
            call_kwargs = mock_media_repo.update.call_args[0][1]
            assert call_kwargs["source_media_items"][0]["media_item_id"] == 666
            assert (
                call_kwargs["source_media_items"][0]["role"]
                == "video_reference"
            )


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_video_ref_youtube_url(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import GenerationModelEnum

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.external_url = (
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_vto_yt.png"
        mock_gemini_gen.return_value = (mock_result, None)

        with (
            patch(
                "src.images.imagen_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.images.imagen_service.SourceAssetRepository"
            ) as mock_source_asset_repo_class,
            patch(
                "src.images.imagen_service.UserRepository"
            ) as mock_user_repo_class,
            patch("src.images.imagen_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_media_item = MagicMock()
            mock_media_item.user_id = 1
            mock_media_item.workspace_id = 1
            mock_media_item.user_email = "test@example.com"
            mock_media_repo.get_by_id.return_value = mock_media_item

            mock_source_asset_repo = AsyncMock()
            mock_source_asset_repo_class.return_value = mock_source_asset_repo
            mock_source_asset_repo.find_by_external_url.return_value = None
            mock_source_asset_repo.create.return_value = MagicMock(id=987)

            mock_user_repo = AsyncMock()
            mock_user_repo_class.return_value = mock_user_repo
            mock_user_repo.get_by_email.return_value = sample_user

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs

            _process_image_in_background(
                media_item_id=202,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_gemini_gen.assert_called_once()
            mock_media_repo.update.assert_called_once()


def test_create_imagen_dto_youtube_url_validator():
    from src.common.base_dto import GenerationModelEnum
    from src.images.dto.create_imagen_dto import CreateImagenDto
    from pydantic import ValidationError

    # Valid youtube URL
    dto = CreateImagenDto(
        workspace_id=1,
        prompt="test",
        generation_model=GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW,
        external_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    assert dto.external_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    # Invalid URL domain
    with pytest.raises(ValidationError):
        CreateImagenDto(
            workspace_id=1,
            prompt="test",
            generation_model=GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW,
            external_url="https://www.google.com",
        )


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_video_ref_media_item_out_of_bounds(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import (
        AssetReferenceDto,
        AspectRatioEnum,
        GenerationModelEnum,
        MimeTypeEnum,
    )
    from src.common.schema.media_item_model import MediaItemModel

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.reference_video = AssetReferenceDto(
        id=666, type="media_item", index=5
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        with patch(
            "src.images.imagen_service.MediaRepository"
        ) as mock_media_repo_class:
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_media_repo.get_by_id.return_value = MediaItemModel(
                workspace_id=1,
                user_email="admin@test.com",
                model=GenerationModelEnum.VEO_3_QUALITY,
                prompt="Video",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                aspect_ratio=AspectRatioEnum.RATIO_16_9,
                gcs_uris=["gs://b/video.mp4"],
            )

            _process_image_in_background(
                media_item_id=203,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_media_repo.get_by_id.assert_called_once_with(666)


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_no_images_generated(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import GenerationModelEnum
    from src.common.schema.media_item_model import JobStatusEnum

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_gemini_gen.return_value = (None, None)
        with (
            patch(
                "src.images.imagen_service.MediaRepository"
            ) as mock_media_repo_class,
            patch("src.images.imagen_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs

            _process_image_in_background(
                media_item_id=204,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_media_repo.update.assert_called_once()
            call_kwargs = mock_media_repo.update.call_args[0][1]
            assert call_kwargs["status"] == JobStatusEnum.FAILED
            assert call_kwargs["error_message"] == "No images generated"


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_regional_client")
def test_process_image_in_background_sync_imagen_text_to_image(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import GenerationModelEnum

    sample_create_imagen_dto.generation_model = GenerationModelEnum.IMAGEN_4_001

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client
    mock_response = MagicMock()
    mock_gen_img = MagicMock()
    mock_gen_img.image.gcs_uri = "gs://b/out.png"
    mock_response.generated_images = [mock_gen_img]
    mock_client.models.generate_images.return_value = mock_response

    with (
        patch(
            "src.images.imagen_service.MediaRepository"
        ) as mock_media_repo_class,
        patch("src.images.imagen_service.GcsService") as mock_gcs_class,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo
        mock_gcs = AsyncMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs_class.return_value = mock_gcs

        _process_image_in_background(
            media_item_id=205,
            request_dto=sample_create_imagen_dto,
            current_user=sample_user,
        )
        assert mock_client.models.generate_images.called


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_regional_client")
def test_process_image_in_background_sync_imagen_edit_image(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import GenerationModelEnum
    from src.source_assets.schema.source_asset_model import SourceAssetModel

    sample_create_imagen_dto.generation_model = GenerationModelEnum.IMAGEN_4_001
    sample_create_imagen_dto.source_asset_ids = [10]

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client
    mock_response = MagicMock()
    mock_gen_img = MagicMock()
    mock_gen_img.image.gcs_uri = "gs://b/out_edit.png"
    mock_response.generated_images = [mock_gen_img]
    mock_client.models.edit_image.return_value = mock_response

    with (
        patch(
            "src.images.imagen_service.MediaRepository"
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.SourceAssetRepository"
        ) as mock_sa_repo_class,
        patch("src.images.imagen_service.GcsService") as mock_gcs_class,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo
        mock_sa_repo = AsyncMock()
        mock_sa_repo_class.return_value = mock_sa_repo
        mock_sa_repo.get_by_id.return_value = SourceAssetModel(
            workspace_id=1,
            user_id=1,
            user_email="admin@test.com",
            original_filename="img.png",
            file_hash="hash",
            mime_type="image/png",
            gcs_uri="gs://b/img.png",
        )
        mock_gcs = AsyncMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs_class.return_value = mock_gcs

        _process_image_in_background(
            media_item_id=206,
            request_dto=sample_create_imagen_dto,
            current_user=sample_user,
        )
        assert mock_client.models.edit_image.called


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_with_metadata_generation(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    sample_create_imagen_dto.metadata_generation_model = "gemini-3.5-flash"

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory

    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with (
        patch(
            "src.images.imagen_service.MediaRepository",
        ) as mock_media_repo_class,
        patch(
            "src.images.imagen_service.GeminiService",
        ) as mock_gemini_service_class,
        patch(
            "src.images.imagen_service.GcsService",
        ) as mock_gcs_class,
        patch(
            "src.images.imagen_service.gemini_generate_image",
        ) as mock_gemini_gen,
    ):
        mock_media_repo = AsyncMock()
        mock_media_repo_class.return_value = mock_media_repo

        mock_gemini_service = MagicMock()
        mock_gemini_service.enhance_prompt_from_dto = AsyncMock(
            return_value="Enhanced Prompt"
        )
        mock_gemini_service.generate_media_metadata.return_value = {
            "titles": ["Generated Image Title"],
            "descriptions": ["Generated Image Description"],
        }
        mock_gemini_service_class.return_value = mock_gemini_service

        mock_gcs = AsyncMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs_class.return_value = mock_gcs

        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_0.png"
        mock_result.image.mime_type = MimeTypeEnum.IMAGE_PNG
        mock_gemini_gen.return_value = (mock_result, None)

        _process_image_in_background(
            media_item_id=123,
            request_dto=sample_create_imagen_dto,
            current_user=sample_user,
        )

        mock_media_repo.update.assert_called_once()
        args, kwargs = mock_media_repo.update.call_args
        assert args[0] == 123
        update_data = args[1]
        assert update_data["status"] == JobStatusEnum.COMPLETED
        assert update_data["titles"] == ["Generated Image Title"]
        assert update_data["descriptions"] == ["Generated Image Description"]


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_video_ref_source_asset_youtube_resolved(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import (
        AssetReferenceDto,
        GenerationModelEnum,
    )
    from src.source_assets.schema.source_asset_model import (
        SourceAssetModel,
        AssetTypeEnum,
        AssetScopeEnum,
    )
    from src.common.base_dto import MimeTypeEnum

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.reference_video = AssetReferenceDto(
        id=50, type="source_asset"
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_yt.png"
        mock_gemini_gen.return_value = (mock_result, None)

        with (
            patch(
                "src.images.imagen_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.images.imagen_service.SourceAssetRepository"
            ) as mock_source_asset_repo_class,
            patch(
                "src.images.imagen_service.UserRepository"
            ) as mock_user_repo_class,
            patch("src.images.imagen_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo
            mock_media_item = MagicMock()
            mock_media_item.user_id = 1
            mock_media_item.workspace_id = 1
            mock_media_item.user_email = "test@example.com"
            mock_media_repo.get_by_id.return_value = mock_media_item

            mock_source_asset_repo = AsyncMock()
            mock_source_asset_repo_class.return_value = mock_source_asset_repo

            # YouTube SourceAsset mock
            youtube_source_asset = SourceAssetModel(
                id=50,
                workspace_id=1,
                user_id=1,
                gcs_uri=None,
                original_filename="YouTube Video",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                aspect_ratio="16:9",
                file_hash=None,
                scope=AssetScopeEnum.PRIVATE,
                asset_type=AssetTypeEnum.YOUTUBE_VIDEO,
                external_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            )
            mock_source_asset_repo.get_by_id.return_value = youtube_source_asset

            mock_user_repo = AsyncMock()
            mock_user_repo_class.return_value = mock_user_repo
            mock_user_repo.get_by_email.return_value = sample_user

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs

            _process_image_in_background(
                media_item_id=202,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_gemini_gen.assert_called_once()
            args, kwargs = mock_gemini_gen.call_args
            reference_parts = kwargs.get("reference_parts")
            assert reference_parts is not None
            assert len(reference_parts) == 1
            assert (
                reference_parts[0].file_data.file_uri
                == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            )


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
@patch("src.database.WorkerDatabase")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_sync_video_ref_media_item_youtube_resolved(
    mock_genai_init,
    mock_worker_db_class,
    mock_thumb_mu,
    mock_thumb_is,
    sample_create_imagen_dto,
    sample_user,
):
    _ = (mock_thumb_mu, mock_thumb_is)
    from src.common.base_dto import (
        AssetReferenceDto,
        GenerationModelEnum,
    )
    from src.common.schema.media_item_model import MediaItemModel
    from src.common.base_dto import MimeTypeEnum

    sample_create_imagen_dto.generation_model = (
        GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW
    )
    sample_create_imagen_dto.reference_video = AssetReferenceDto(
        id=60, type="media_item", index=0
    )

    mock_db_context = AsyncMock()
    mock_db_factory = MagicMock(return_value=mock_db_context)
    mock_worker_db_class.return_value.__aenter__.return_value = mock_db_factory
    mock_client = MagicMock()
    mock_genai_init.return_value = mock_client

    with patch(
        "src.images.imagen_service.gemini_generate_image"
    ) as mock_gemini_gen:
        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_yt_media.png"
        mock_gemini_gen.return_value = (mock_result, None)

        with (
            patch(
                "src.images.imagen_service.MediaRepository"
            ) as mock_media_repo_class,
            patch(
                "src.images.imagen_service.SourceAssetRepository"
            ) as mock_source_asset_repo_class,
            patch(
                "src.images.imagen_service.UserRepository"
            ) as mock_user_repo_class,
            patch("src.images.imagen_service.GcsService") as mock_gcs_class,
        ):
            mock_media_repo = AsyncMock()
            mock_media_repo_class.return_value = mock_media_repo

            # Mocking get_by_id to return:
            # - When fetching the placeholder media item (id=202): returns placeholder_item
            # - When fetching the reference media item (id=60): returns a youtube reference media item
            placeholder_item = MagicMock()
            placeholder_item.user_id = 1
            placeholder_item.workspace_id = 1
            placeholder_item.user_email = "test@example.com"

            youtube_media_item = MediaItemModel(
                workspace_id=1,
                user_email="test@example.com",
                model=GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW,
                prompt="YouTube video in media item",
                mime_type=MimeTypeEnum.VIDEO_MP4,
                aspect_ratio="16:9",
                gcs_uris=["https://www.youtube.com/watch?v=dQw4w9WgXcQ"],
            )

            def get_by_id_side_effect(item_id):
                if item_id == 202:
                    return placeholder_item
                if item_id == 60:
                    return youtube_media_item
                return None

            mock_media_repo.get_by_id.side_effect = get_by_id_side_effect

            mock_source_asset_repo = AsyncMock()
            mock_source_asset_repo_class.return_value = mock_source_asset_repo

            mock_user_repo = AsyncMock()
            mock_user_repo_class.return_value = mock_user_repo
            mock_user_repo.get_by_email.return_value = sample_user

            mock_gcs = AsyncMock()
            mock_gcs.bucket_name = "test-bucket"
            mock_gcs_class.return_value = mock_gcs

            _process_image_in_background(
                media_item_id=202,
                request_dto=sample_create_imagen_dto,
                current_user=sample_user,
            )

            mock_gemini_gen.assert_called_once()
            args, kwargs = mock_gemini_gen.call_args
            reference_parts = kwargs.get("reference_parts")
            assert reference_parts is not None
            assert len(reference_parts) == 1
            assert (
                reference_parts[0].file_data.file_uri
                == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            )


@patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
@patch("src.images.imagen_service.WorkerDatabase")
@patch("src.multimodal.gemini_service.GeminiModelSetup.init")
@patch("src.images.imagen_service.GenAIModelSetup.get_global_client")
def test_process_image_in_background_applies_brand_guidelines_without_enhance_prompt(
    mock_genai_init,
    mock_gemini_model_init,
    mock_worker_db_class,
    mock_thumb_is,
    imagen_service,
    mock_media_repo,
    sample_user,
):
    import asyncio
    from src.workspaces.generation_workspace import GenerationContext

    mock_thumb_is.return_value = "gs://bucket/thumb_0.png"
    job_dto = CreateImagenDto(
        workspace_id=20,
        prompt="A modern desk lamp",
        use_brand_guidelines=True,
        enhance_prompt=False,
        metadata_generation_model=None,
    )
    mock_media_repo.create.side_effect = _assign_placeholder_id
    mock_executor = MagicMock()
    ctx_mock = AsyncMock(return_value=GenerationContext(10, 20, None))
    lin_mock = AsyncMock(return_value=RevisionLineage(None, None, 1, None))
    with patch.multiple(
        "src.images.imagen_service",
        ensure_can_reference_inputs=AsyncMock(),
        resolve_generation_context=ctx_mock,
        resolve_revision_lineage=lin_mock,
    ):
        asyncio.run(
            imagen_service.start_image_generation_job(
                request_dto=job_dto, user=sample_user, executor=mock_executor
            )
        )
    placeholder = mock_media_repo.create.call_args.args[0]
    assert placeholder.original_prompt == "A modern desk lamp"
    assert placeholder.prompt is None
    dto = mock_executor.submit.call_args.kwargs["request_dto"]

    mock_db_context = AsyncMock()
    mock_worker_db_class.return_value.__aenter__.return_value = MagicMock(
        return_value=mock_db_context
    )
    mock_genai_init.return_value = MagicMock()
    mock_gemini_model_init.return_value = MagicMock()

    mock_guideline = MagicMock(
        visual_style_summary="Warm cinematic editorial lighting",
        tone_of_voice_summary="Confident minimalist",
    )
    mock_brand_repo = AsyncMock()
    mock_brand_repo.query.return_value = MagicMock(data=[mock_guideline])

    with (
        patch("src.images.imagen_service.MediaRepository") as mock_media_cls,
        patch("src.images.imagen_service.SourceAssetRepository"),
        patch("src.images.imagen_service.UserRepository"),
        patch(
            "src.brand_guidelines.repository.brand_guideline_repository.BrandGuidelineRepository",
            return_value=mock_brand_repo,
        ),
        patch("src.images.imagen_service.GcsService") as mock_gcs_cls,
        patch("src.images.imagen_service.IamSignerCredentials"),
        patch(
            "src.images.imagen_service.gemini_generate_image"
        ) as mock_gemini_gen,
        patch(
            "src.multimodal.gemini_service.GeminiService.generate_structured_prompt"
        ) as mock_structured,
    ):
        mock_media_repo = AsyncMock()
        mock_media_cls.return_value = mock_media_repo

        mock_gcs = MagicMock()
        mock_gcs.bucket_name = "test-bucket"
        mock_gcs_cls.return_value = mock_gcs

        mock_result = MagicMock()
        mock_result.image.gcs_uri = "gs://bucket/output_0.png"
        mock_result.image.mime_type = MimeTypeEnum.IMAGE_PNG
        mock_gemini_gen.return_value = (mock_result, None)

        _process_image_in_background(
            media_item_id=126,
            request_dto=dto,
            current_user=sample_user,
        )

    assert mock_worker_db_class.called
    mock_structured.assert_not_called()
    mock_brand_repo.query.assert_awaited_once()
    assert mock_brand_repo.query.call_args.kwargs["workspace_id"] == 20
    assert mock_brand_repo.query.call_args.args[0].workspace_id == 20

    assert "original_prompt" not in mock_media_repo.update.call_args.args[1]
    gen_prompt = mock_gemini_gen.call_args.kwargs["prompt"]
    saved_prompt = mock_media_repo.update.call_args.args[1]["prompt"]
    for actual in (gen_prompt, saved_prompt):
        assert actual.startswith(
            "Follow these brand guidelines when generating:"
        )
        assert "Warm cinematic editorial lighting" in actual
        assert "Confident minimalist" in actual
        assert actual.endswith("\n---\n\nA modern desk lamp")


def test_process_image_in_background_skips_brand_guidelines_for_gemini_i2i(
    sample_user,
):
    dto = CreateImagenDto(
        workspace_id=10,
        prompt="Edit shirt",
        use_brand_guidelines=True,
        enhance_prompt=False,
        metadata_generation_model=None,
        source_asset_ids=[1],
    )
    db_cls = MagicMock()
    db_cls.return_value.__aenter__.return_value = MagicMock(
        return_value=AsyncMock()
    )
    brand_repo, media_repo = AsyncMock(), AsyncMock()
    sa_item = MagicMock(
        workspace_id=10,
        deleted_at=None,
        asset_type=None,
        external_url=None,
        gcs_uri="gs://b/s.png",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    res = MagicMock()
    res.image.gcs_uri = "gs://b/o.png"
    res.image.mime_type = MimeTypeEnum.IMAGE_PNG
    gen = MagicMock(return_value=(res, None))
    bg_path = "src.brand_guidelines.repository.brand_guideline_repository.BrandGuidelineRepository"
    with (
        patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=db_cls,
            GenAIModelSetup=MagicMock(),
            MediaRepository=MagicMock(return_value=media_repo),
            SourceAssetRepository=MagicMock(
                return_value=AsyncMock(
                    get_by_id=AsyncMock(return_value=sa_item)
                )
            ),
            UserRepository=MagicMock(),
            GcsService=MagicMock(return_value=MagicMock(bucket_name="b")),
            IamSignerCredentials=MagicMock(),
            generate_image_thumbnail_from_gcs=MagicMock(
                return_value="gs://b/t.png"
            ),
            gemini_generate_image=gen,
        ),
        patch("src.multimodal.gemini_service.GeminiModelSetup.init"),
        patch(bg_path, return_value=brand_repo),
    ):
        _process_image_in_background(
            media_item_id=127, request_dto=dto, current_user=sample_user
        )
    assert db_cls.called
    brand_repo.query.assert_not_called()
    assert gen.call_args.kwargs["prompt"] == "Edit shirt"
    assert media_repo.update.call_args.args[1]["prompt"] == "Edit shirt"


class TestImagenServiceRevisionLineage:
    """Behavioral tests for revision lineage wiring across image generation jobs."""

    @staticmethod
    def _build_placeholder(
        item_id: int, workspace_id: int = 10
    ) -> MediaItemModel:
        return MediaItemModel(
            id=item_id,
            workspace_id=workspace_id,
            user_id=1,
            user_email="test@example.com",
            mime_type=MimeTypeEnum.IMAGE_PNG,
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            aspect_ratio="1:1",
            gcs_uris=[],
            original_gcs_uris=[],
        )

    @pytest.mark.anyio
    async def test_generate_image_persists_revision_lineage_and_inherited_folder(
        self, imagen_service, mock_media_repo, sample_user
    ):
        from src.workspaces.generation_workspace import GenerationContext

        captured_models: list[MediaItemModel] = []

        async def _create(item: MediaItemModel) -> MediaItemModel:
            captured_models.append(item)
            item.id = 502
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()
        dto = CreateImagenDto(
            workspace_id=30,
            prompt="Refine lighting",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            parent_media_item_id=500,
        )

        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ) as ensure_refs,
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 30, 88)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(
                        revision_root_id=400,
                        revision_parent_id=500,
                        revision_number=3,
                        inherited_folder_id=77,
                    )
                ),
            ) as mock_lineage,
        ):
            res = await imagen_service.start_image_generation_job(
                request_dto=dto,
                user=sample_user,
                executor=mock_executor,
            )

        assert res.id == 502
        assert ensure_refs.await_args.kwargs["media_item_ids"] == [500]
        assert mock_lineage.await_args.kwargs["explicit_parent_id"] == 500
        saved = captured_models[0]
        assert saved.workspace_id == 10
        assert saved.folder_id == 77
        assert saved.revision_root_id == 400
        assert saved.revision_parent_id == 500
        assert saved.revision_number == 3

    @pytest.mark.anyio
    async def test_upload_upscale_falls_back_to_existing_media_id_for_lineage(
        self, imagen_service, mock_media_repo, sample_user
    ):
        from src.workspaces.generation_workspace import GenerationContext

        captured_models: list[MediaItemModel] = []
        existing = MagicMock(id=210, gcs_uris=["gs://bucket/src.png"])
        mock_media_repo.get_by_id.return_value = existing

        async def _create(item: MediaItemModel) -> MediaItemModel:
            captured_models.append(item)
            item.id = 211
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()

        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ) as ensure_refs,
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(
                        revision_root_id=200,
                        revision_parent_id=210,
                        revision_number=2,
                        inherited_folder_id=19,
                    )
                ),
            ) as mock_lineage,
        ):
            res = await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                file_bytes=b"fake_bytes",
                media_item_id_existing=210,
            )

        assert res.id == 211
        assert ensure_refs.await_args.kwargs["media_item_ids"] == [210]
        assert mock_lineage.await_args.kwargs["explicit_parent_id"] == 210
        assert captured_models[0].revision_root_id == 200
        assert captured_models[0].revision_number == 2
        assert captured_models[0].folder_id == 19

    @pytest.mark.anyio
    async def test_vto_persists_lineage_from_person_media_item(
        self, imagen_service, mock_media_repo, sample_user
    ):
        from src.workspaces.generation_workspace import GenerationContext

        captured_models: list[MediaItemModel] = []

        async def _create(item: MediaItemModel) -> MediaItemModel:
            captured_models.append(item)
            item.id = 602
            return item

        mock_media_repo.create.side_effect = _create
        mock_executor = MagicMock()
        dto = VtoDto(
            workspace_id=10,
            person_image=VtoInputLink(
                source_media_item=VtoSourceMediaItemLink(
                    media_item_id=600, media_index=0
                )
            ),
            top_image=VtoInputLink(source_asset_id=102),
            parent_media_item_id=601,
        )

        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ) as ensure_refs,
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, 5)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(
                        revision_root_id=600,
                        revision_parent_id=601,
                        revision_number=2,
                        inherited_folder_id=5,
                    )
                ),
            ) as mock_lineage,
        ):
            res = await imagen_service.start_vto_generation_job(
                request_dto=dto,
                user=sample_user,
                executor=mock_executor,
            )

        assert res.id == 602
        assert sorted(ensure_refs.await_args.kwargs["media_item_ids"]) == [
            600,
            601,
        ]
        assert mock_lineage.await_args.kwargs["explicit_parent_id"] == 601
        assert (
            mock_lineage.await_args.kwargs["source_media_items"][
                0
            ].media_item_id
            == 600
        )
        assert captured_models[0].revision_root_id == 600
        assert captured_models[0].revision_number == 2

    @pytest.mark.anyio
    async def test_upload_upscale_validates_gcs_pixels_before_locking_lineage(
        self, imagen_service, mock_media_repo, mock_gcs_service, sample_user
    ):
        from src.workspaces.generation_workspace import GenerationContext

        buf = io.BytesIO()
        PILImage.new("RGB", (4000, 4000)).save(buf, format="PNG")
        mock_gcs_service.download_bytes_from_gcs.return_value = buf.getvalue()
        mock_media_repo.get_by_id.return_value = MagicMock(
            id=210, gcs_uris=["gs://bucket/huge.png"]
        )
        mock_executor = MagicMock()

        with (
            patch(
                "src.images.imagen_service.config_service.NANO_BANANA_3_MODEL_ID",
                "",
            ),
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(),
            ) as mock_lineage,
        ):
            with pytest.raises(HTTPException) as exc:
                await imagen_service.start_upload_upscale_job(
                    user=sample_user,
                    executor=mock_executor,
                    workspace_id=10,
                    mime_type="image/png",
                    media_item_id_existing=210,
                    upscale_factor="x4",
                )

        assert exc.value.status_code == 400
        mock_gcs_service.download_bytes_from_gcs.assert_called_once_with(
            "gs://bucket/huge.png"
        )
        mock_lineage.assert_not_awaited()

    @pytest.mark.anyio
    async def test_authorize_and_prepare_generation_target_resolves_lineage(
        self, imagen_service, mock_media_repo, sample_user
    ):
        from src.common.schema.media_item_model import SourceMediaItemLink
        from src.galleries.revision_lineage import RevisionLineage
        from src.workspaces.generation_workspace import GenerationContext

        links = [
            SourceMediaItemLink(
                media_item_id=501, media_index=0, role=AssetRoleEnum.INPUT
            )
        ]
        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=None),
            ) as mock_refs,
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, 8)),
            ) as mock_ctx,
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(
                        revision_root_id=500,
                        revision_parent_id=501,
                        revision_number=2,
                        inherited_folder_id=4,
                    )
                ),
            ) as mock_lin,
        ):
            auth_ctx = await imagen_service._authorize_generation_target(
                user=sample_user,
                workspace_id=10,
                folder_id=None,
                media_ids=[501],
                asset_ids=[12],
            )
            ctx, lin, eff_folder = (
                await imagen_service._prepare_generation_target(
                    user=sample_user,
                    workspace_id=10,
                    folder_id=None,
                    media_ids=[501],
                    asset_ids=[12],
                    explicit_parent_id=501,
                    source_media_items=links,
                )
            )

        assert auth_ctx == ctx == GenerationContext(10, 10, 8)
        assert lin.revision_root_id == 500
        assert eff_folder == 4
        assert mock_refs.await_count == 2
        assert mock_ctx.await_count == 2
        mock_lin.assert_awaited_once()


class TestImagenWorkersRejectUnauthorizedReferences:
    """Background image, VTO, and upscale workers must reject cross-tenant or deleted refs."""

    @staticmethod
    def _mock_db():
        db_cls = MagicMock()
        db_cls.return_value.__aenter__.return_value = MagicMock(
            return_value=AsyncMock()
        )
        return db_cls

    def test_image_worker_rejects_cross_workspace_source_media_item(
        self, sample_user
    ):
        from src.common.schema.media_item_model import SourceMediaItemLink

        dto = CreateImagenDto(
            workspace_id=10,
            prompt="Use private image",
            metadata_generation_model=None,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=888, media_index=0, role=AssetRoleEnum.INPUT
                )
            ],
        )
        foreign_item = MediaItemModel(
            id=888,
            workspace_id=99,
            user_email="victim@example.com",
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            mime_type=MimeTypeEnum.IMAGE_PNG,
            aspect_ratio=AspectRatioEnum.RATIO_1_1,
            gcs_uris=["gs://b/secret.png"],
        )
        media_repo = AsyncMock()
        media_repo.get_by_id = AsyncMock(return_value=foreign_item)
        gen = MagicMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                GenAIModelSetup=MagicMock(),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=AsyncMock()),
                UserRepository=MagicMock(),
                GcsService=MagicMock(),
                IamSignerCredentials=MagicMock(),
                gemini_generate_image=gen,
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_image_in_background(
                media_item_id=1201, request_dto=dto, current_user=sample_user
            )

        gen.assert_not_called()
        update_payload = media_repo.update.call_args.args[1]
        assert update_payload["status"] == JobStatusEnum.FAILED
        assert "source_media_items" not in update_payload

    def test_image_worker_rejects_cross_workspace_source_asset(
        self, sample_user
    ):
        dto = CreateImagenDto(
            workspace_id=10,
            prompt="Use private asset",
            metadata_generation_model=None,
            source_asset_ids=[777],
        )
        foreign_asset = MagicMock(
            id=777,
            workspace_id=99,
            scope="private",
            deleted_at=None,
            asset_type=None,
            external_url=None,
            gcs_uri="gs://b/secret.png",
            mime_type=MimeTypeEnum.IMAGE_PNG,
        )
        media_repo = AsyncMock()
        sa_repo = AsyncMock(get_by_id=AsyncMock(return_value=foreign_asset))
        gen = MagicMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                GenAIModelSetup=MagicMock(),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=sa_repo),
                UserRepository=MagicMock(),
                GcsService=MagicMock(),
                IamSignerCredentials=MagicMock(),
                gemini_generate_image=gen,
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_image_in_background(
                media_item_id=1202, request_dto=dto, current_user=sample_user
            )

        gen.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    def test_vto_worker_rejects_cross_workspace_inputs(self, sample_user):
        dto = VtoDto(
            workspace_id=10,
            person_image=VtoInputLink(
                source_media_item=VtoSourceMediaItemLink(
                    media_item_id=888, media_index=0
                )
            ),
            top_image=VtoInputLink(source_asset_id=777),
        )
        foreign_item = MediaItemModel(
            id=888,
            workspace_id=99,
            user_email="victim@example.com",
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            mime_type=MimeTypeEnum.IMAGE_PNG,
            aspect_ratio=AspectRatioEnum.RATIO_1_1,
            gcs_uris=["gs://b/secret_person.png"],
        )
        media_repo = AsyncMock()
        media_repo.get_by_id = AsyncMock(return_value=foreign_item)
        gcs = MagicMock()
        client = MagicMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                GenAIModelSetup=MagicMock(
                    get_global_client=MagicMock(return_value=client),
                    get_regional_client=MagicMock(return_value=client),
                    resolve_regional_location=MagicMock(
                        return_value="us-central1"
                    ),
                ),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=AsyncMock()),
                GcsService=MagicMock(return_value=gcs),
                IamSignerCredentials=MagicMock(),
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_vto_in_background(
                media_item_id=1203, request_dto=dto, current_user=sample_user
            )

        gcs.download_bytes_from_gcs.assert_not_called()
        client.models.recontext_image.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    def test_upload_upscale_worker_rejects_cross_workspace_source_asset(
        self, sample_user
    ):
        foreign_asset = MagicMock(
            id=777,
            workspace_id=99,
            scope="private",
            deleted_at=None,
            gcs_uri="gs://b/secret.png",
            titles=None,
            descriptions=None,
            original_filename="secret.png",
        )
        media_repo = AsyncMock()
        sa_repo = AsyncMock(get_by_id=AsyncMock(return_value=foreign_asset))
        imagen_inst = AsyncMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=sa_repo),
                ImagenService=MagicMock(return_value=imagen_inst),
                GcsService=MagicMock(),
                IamSignerCredentials=MagicMock(),
                GeminiService=MagicMock(),
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_upload_upscale_in_background(
                media_item_id=1204,
                workspace_id=10,
                user=sample_user,
                gcs_uri="",
                file_bytes=None,
                filename=None,
                upscale_factor="x4",
                aspect_ratio=None,
                source_asset_id="777",
            )

        imagen_inst.upscale_image.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    def test_image_worker_rejects_soft_deleted_and_cross_workspace_video_ref(
        self, sample_user
    ):
        import datetime
        from src.common.base_dto import AssetReferenceDto

        dto = CreateImagenDto(
            workspace_id=10,
            prompt="Use cross-workspace ref video",
            metadata_generation_model=None,
            reference_video=AssetReferenceDto(
                id=900, type="media_item", index=0
            ),
        )
        foreign_video = MediaItemModel(
            id=900,
            workspace_id=99,
            user_email="victim@example.com",
            model=GenerationModelEnum.VEO_3_QUALITY,
            mime_type=MimeTypeEnum.VIDEO_MP4,
            aspect_ratio=AspectRatioEnum.RATIO_16_9,
            gcs_uris=["gs://b/secret.mp4"],
        )
        media_repo = AsyncMock(get_by_id=AsyncMock(return_value=foreign_video))
        gen = MagicMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                GenAIModelSetup=MagicMock(),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=AsyncMock()),
                UserRepository=MagicMock(),
                GcsService=MagicMock(),
                IamSignerCredentials=MagicMock(),
                gemini_generate_image=gen,
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_image_in_background(
                media_item_id=1205, request_dto=dto, current_user=sample_user
            )

        gen.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

        deleted_dto = CreateImagenDto(
            workspace_id=10,
            prompt="Use deleted asset",
            metadata_generation_model=None,
            source_asset_ids=[778],
        )
        deleted_asset = MagicMock(
            id=778,
            workspace_id=10,
            scope="private",
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            gcs_uri="gs://b/deleted.png",
        )
        media_repo_2 = AsyncMock()
        sa_repo_2 = AsyncMock(get_by_id=AsyncMock(return_value=deleted_asset))
        with patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=self._mock_db(),
            GenAIModelSetup=MagicMock(),
            MediaRepository=MagicMock(return_value=media_repo_2),
            SourceAssetRepository=MagicMock(return_value=sa_repo_2),
            UserRepository=MagicMock(),
            GcsService=MagicMock(),
            IamSignerCredentials=MagicMock(),
            gemini_generate_image=gen,
        ):
            _process_image_in_background(
                media_item_id=1206,
                request_dto=deleted_dto,
                current_user=sample_user,
            )

        gen.assert_not_called()
        assert media_repo_2.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    def test_vto_worker_allows_system_asset_and_authorized_shared_media(
        self, sample_user
    ):
        dto = VtoDto(
            workspace_id=10,
            context_workspace_id=30,
            person_image=VtoInputLink(
                source_media_item=VtoSourceMediaItemLink(
                    media_item_id=501, media_index=0
                )
            ),
            top_image=VtoInputLink(source_asset_id=502),
        )
        shared_person = MediaItemModel(
            id=501,
            workspace_id=40,
            user_email="colleague@example.com",
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            mime_type=MimeTypeEnum.IMAGE_PNG,
            aspect_ratio=AspectRatioEnum.RATIO_1_1,
            gcs_uris=["gs://b/shared_person.png"],
        )
        system_top = MagicMock(
            id=502,
            workspace_id=999,
            scope="system",
            deleted_at=None,
            gcs_uri="gs://b/system_top.png",
        )
        media_repo = AsyncMock(get_by_id=AsyncMock(return_value=shared_person))
        sa_repo = AsyncMock(get_by_id=AsyncMock(return_value=system_top))
        gcs = MagicMock(bucket_name="test-bucket")
        gcs.download_bytes_from_gcs.return_value = b"fake_bytes"
        gcs.store_to_gcs.return_value = "gs://bucket/vto_ok.png"
        mock_gen_img = MagicMock()
        mock_gen_img.image.image_bytes = b"out_bytes"
        mock_gen_img.image.mime_type = MimeTypeEnum.IMAGE_PNG
        client = MagicMock()
        client.models.recontext_image.return_value = MagicMock(
            generated_images=[mock_gen_img]
        )
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                GenAIModelSetup=MagicMock(
                    get_global_client=MagicMock(return_value=client),
                    get_regional_client=MagicMock(return_value=client),
                    resolve_regional_location=MagicMock(
                        return_value="us-central1"
                    ),
                ),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=sa_repo),
                GcsService=MagicMock(return_value=gcs),
                IamSignerCredentials=MagicMock(),
                generate_image_thumbnail_from_gcs=MagicMock(
                    return_value="gs://bucket/vto_thumb.png"
                ),
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(return_value=None),
            ) as mock_auth,
        ):
            _process_vto_in_background(
                media_item_id=1207, request_dto=dto, current_user=sample_user
            )

        mock_auth.assert_awaited_once_with(40, sample_user)
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.COMPLETED
        )

    def test_upload_upscale_worker_rejects_cross_workspace_media_item(
        self, sample_user
    ):
        foreign_media = MediaItemModel(
            id=889,
            workspace_id=99,
            user_email="victim@example.com",
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            mime_type=MimeTypeEnum.IMAGE_PNG,
            aspect_ratio=AspectRatioEnum.RATIO_1_1,
            gcs_uris=["gs://b/secret.png"],
        )
        media_repo = AsyncMock(get_by_id=AsyncMock(return_value=foreign_media))
        imagen_inst = AsyncMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=AsyncMock()),
                ImagenService=MagicMock(return_value=imagen_inst),
                GcsService=MagicMock(),
                IamSignerCredentials=MagicMock(),
                GeminiService=MagicMock(),
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_upload_upscale_in_background(
                media_item_id=1208,
                workspace_id=10,
                user=sample_user,
                gcs_uri="",
                file_bytes=None,
                filename=None,
                upscale_factor="x4",
                aspect_ratio=None,
                media_item_id_existing=889,
            )

        imagen_inst.upscale_image.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    @pytest.mark.anyio
    async def test_start_upload_upscale_rejects_non_positive_source_asset_id(
        self, imagen_service, mock_media_repo, sample_user
    ):
        with pytest.raises(HTTPException) as exc_info:
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=MagicMock(),
                workspace_id=10,
                mime_type="image/png",
                source_asset_id=0,
            )
        assert exc_info.value.status_code == 400
        assert "Invalid source asset id" in exc_info.value.detail
        mock_media_repo.create.assert_not_called()

    @pytest.mark.anyio
    async def test_start_upload_upscale_requires_a_file_or_reference(
        self, imagen_service, mock_media_repo, sample_user
    ):
        mock_executor = MagicMock()
        with pytest.raises(HTTPException) as exc_info:
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                file_bytes=None,
                source_asset_id=None,
                media_item_id_existing=None,
            )
        assert exc_info.value.status_code == 400
        mock_media_repo.create.assert_not_called()
        mock_executor.submit.assert_not_called()

    def test_upload_upscale_worker_rejects_raw_gcs_uri_without_reference(
        self, sample_user
    ):
        media_repo = AsyncMock()
        imagen_inst = AsyncMock()
        with patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=self._mock_db(),
            MediaRepository=MagicMock(return_value=media_repo),
            SourceAssetRepository=MagicMock(return_value=AsyncMock()),
            ImagenService=MagicMock(return_value=imagen_inst),
            GcsService=MagicMock(),
            IamSignerCredentials=MagicMock(),
            GeminiService=MagicMock(),
        ):
            _process_upload_upscale_in_background(
                media_item_id=1209,
                workspace_id=10,
                user=sample_user,
                gcs_uri="gs://victim-bucket/secret.png",
                file_bytes=None,
                filename=None,
                upscale_factor="x4",
                aspect_ratio=None,
                source_asset_id=0,
                media_item_id_existing=None,
            )
        imagen_inst.upscale_image.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    def test_upload_upscale_worker_allows_system_asset_and_coerces_str_id(
        self, sample_user
    ):
        bucket = config_service.GENMEDIA_BUCKET
        system_asset = MagicMock(
            id=777,
            workspace_id=999,
            scope="system",
            deleted_at=None,
            gcs_uri=f"gs://{bucket}/system.png",
            titles=["System asset"],
            descriptions=["Authorized system image"],
            original_filename="system.png",
        )
        media_repo = AsyncMock()
        sa_repo = AsyncMock(get_by_id=AsyncMock(return_value=system_asset))
        imagen_inst = AsyncMock()
        upscale_img = MagicMock(gcs_uri=f"gs://{bucket}/upscaled.png")
        imagen_inst.upscale_image.return_value = MagicMock(image=upscale_img)
        with patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=self._mock_db(),
            MediaRepository=MagicMock(return_value=media_repo),
            SourceAssetRepository=MagicMock(return_value=sa_repo),
            ImagenService=MagicMock(return_value=imagen_inst),
            GcsService=MagicMock(),
            IamSignerCredentials=MagicMock(),
            GeminiService=MagicMock(),
            generate_image_thumbnail_from_gcs=MagicMock(
                return_value=f"gs://{bucket}/thumb.png"
            ),
        ):
            _process_upload_upscale_in_background(
                media_item_id=1210,
                workspace_id=10,
                user=sample_user,
                gcs_uri="gs://attacker/override.png",
                file_bytes=None,
                filename=None,
                upscale_factor="x4",
                aspect_ratio=None,
                source_asset_id="777",
            )

        sa_repo.get_by_id.assert_awaited_once_with(777)
        upscale_dto = imagen_inst.upscale_image.call_args.args[0]
        assert upscale_dto.user_image == f"gs://{bucket}/system.png"
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.COMPLETED
        )

    def test_upload_upscale_worker_rejects_deleted_references(
        self, sample_user
    ):
        import datetime

        deleted_asset = MagicMock(
            id=779,
            workspace_id=10,
            scope="private",
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            gcs_uri="gs://b/deleted.png",
        )
        media_repo = AsyncMock()
        sa_repo = AsyncMock(get_by_id=AsyncMock(return_value=deleted_asset))
        imagen_inst = AsyncMock()
        with patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=self._mock_db(),
            MediaRepository=MagicMock(return_value=media_repo),
            SourceAssetRepository=MagicMock(return_value=sa_repo),
            ImagenService=MagicMock(return_value=imagen_inst),
            GcsService=MagicMock(),
            IamSignerCredentials=MagicMock(),
            GeminiService=MagicMock(),
        ):
            _process_upload_upscale_in_background(
                media_item_id=1211,
                workspace_id=10,
                user=sample_user,
                gcs_uri="",
                file_bytes=None,
                filename=None,
                upscale_factor="x4",
                aspect_ratio=None,
                source_asset_id=779,
            )
        imagen_inst.upscale_image.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

        deleted_media = MagicMock(
            id=890,
            workspace_id=10,
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            gcs_uris=["gs://b/deleted_media.png"],
        )
        media_repo_2 = AsyncMock(
            get_by_id=AsyncMock(return_value=deleted_media)
        )
        imagen_inst_2 = AsyncMock()
        with patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=self._mock_db(),
            MediaRepository=MagicMock(return_value=media_repo_2),
            SourceAssetRepository=MagicMock(return_value=AsyncMock()),
            ImagenService=MagicMock(return_value=imagen_inst_2),
            GcsService=MagicMock(),
            IamSignerCredentials=MagicMock(),
            GeminiService=MagicMock(),
        ):
            _process_upload_upscale_in_background(
                media_item_id=1212,
                workspace_id=10,
                user=sample_user,
                gcs_uri="",
                file_bytes=None,
                filename=None,
                upscale_factor="x4",
                aspect_ratio=None,
                media_item_id_existing=890,
            )
        imagen_inst_2.upscale_image.assert_not_called()
        assert media_repo_2.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    def test_vto_worker_rejects_foreign_asset_and_deleted_media_ref(
        self, sample_user
    ):
        import datetime
        from src.images.dto.vto_dto import VtoDto, VtoInputLink

        dto_asset = VtoDto(
            workspace_id=10,
            person_image=VtoInputLink(
                source_media_item=VtoSourceMediaItemLink(
                    media_item_id=510, media_index=0
                )
            ),
            top_image=VtoInputLink(source_asset_id=511),
        )
        local_person = MediaItemModel(
            id=510,
            workspace_id=10,
            user_email="test@example.com",
            model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            mime_type=MimeTypeEnum.IMAGE_PNG,
            aspect_ratio=AspectRatioEnum.RATIO_1_1,
            gcs_uris=["gs://b/local_person.png"],
        )
        foreign_top = MagicMock(
            id=511,
            workspace_id=99,
            scope="private",
            deleted_at=None,
            gcs_uri="gs://b/foreign_top.png",
        )
        media_repo = AsyncMock(get_by_id=AsyncMock(return_value=local_person))
        sa_repo = AsyncMock(get_by_id=AsyncMock(return_value=foreign_top))
        client = MagicMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                GenAIModelSetup=MagicMock(
                    get_global_client=MagicMock(return_value=client),
                    get_regional_client=MagicMock(return_value=client),
                    resolve_regional_location=MagicMock(
                        return_value="us-central1"
                    ),
                ),
                MediaRepository=MagicMock(return_value=media_repo),
                SourceAssetRepository=MagicMock(return_value=sa_repo),
                GcsService=MagicMock(),
                IamSignerCredentials=MagicMock(),
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_vto_in_background(
                media_item_id=1213,
                request_dto=dto_asset,
                current_user=sample_user,
            )
        client.models.recontext_image.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

        dto_deleted = VtoDto(
            workspace_id=10,
            person_image=VtoInputLink(
                source_media_item=VtoSourceMediaItemLink(
                    media_item_id=512, media_index=0
                )
            ),
            top_image=VtoInputLink(source_asset_id=511),
        )
        deleted_person = MagicMock(
            id=512,
            workspace_id=10,
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            gcs_uris=["gs://b/deleted_person.png"],
        )
        media_repo_2 = AsyncMock(
            get_by_id=AsyncMock(return_value=deleted_person)
        )
        client_2 = MagicMock()
        with patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=self._mock_db(),
            GenAIModelSetup=MagicMock(
                get_global_client=MagicMock(return_value=client_2),
                get_regional_client=MagicMock(return_value=client_2),
                resolve_regional_location=MagicMock(return_value="us-central1"),
            ),
            MediaRepository=MagicMock(return_value=media_repo_2),
            SourceAssetRepository=MagicMock(return_value=AsyncMock()),
            GcsService=MagicMock(),
            IamSignerCredentials=MagicMock(),
        ):
            _process_vto_in_background(
                media_item_id=1214,
                request_dto=dto_deleted,
                current_user=sample_user,
            )
        client_2.models.recontext_image.assert_not_called()
        assert media_repo_2.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

    def test_image_worker_rejects_deleted_media_item_and_foreign_ref_video_asset(
        self, sample_user
    ):
        import datetime
        from src.common.base_dto import AssetReferenceDto
        from src.common.schema.media_item_model import SourceMediaItemLink

        dto_deleted = CreateImagenDto(
            workspace_id=10,
            prompt="Deleted source media",
            metadata_generation_model=None,
            source_media_items=[
                SourceMediaItemLink(
                    media_item_id=891, media_index=0, role=AssetRoleEnum.INPUT
                )
            ],
        )
        deleted_item = MagicMock(
            id=891,
            workspace_id=10,
            deleted_at=datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            gcs_uris=["gs://b/deleted.png"],
        )
        media_repo = AsyncMock(get_by_id=AsyncMock(return_value=deleted_item))
        gen = MagicMock()
        with patch.multiple(
            "src.images.imagen_service",
            WorkerDatabase=self._mock_db(),
            GenAIModelSetup=MagicMock(),
            MediaRepository=MagicMock(return_value=media_repo),
            SourceAssetRepository=MagicMock(return_value=AsyncMock()),
            UserRepository=MagicMock(),
            GcsService=MagicMock(),
            IamSignerCredentials=MagicMock(),
            gemini_generate_image=gen,
        ):
            _process_image_in_background(
                media_item_id=1215,
                request_dto=dto_deleted,
                current_user=sample_user,
            )
        gen.assert_not_called()
        assert media_repo.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )

        dto_ref_asset = CreateImagenDto(
            workspace_id=10,
            prompt="Cross-workspace ref video asset",
            metadata_generation_model=None,
            reference_video=AssetReferenceDto(
                id=901, type="source_asset", index=0
            ),
        )
        foreign_video_asset = MagicMock(
            id=901,
            workspace_id=99,
            scope="private",
            deleted_at=None,
            gcs_uri="gs://b/foreign.mp4",
            mime_type=MimeTypeEnum.VIDEO_MP4,
        )
        media_repo_2 = AsyncMock()
        sa_repo_2 = AsyncMock(
            get_by_id=AsyncMock(return_value=foreign_video_asset)
        )
        gen_2 = MagicMock()
        with (
            patch.multiple(
                "src.images.imagen_service",
                WorkerDatabase=self._mock_db(),
                GenAIModelSetup=MagicMock(),
                MediaRepository=MagicMock(return_value=media_repo_2),
                SourceAssetRepository=MagicMock(return_value=sa_repo_2),
                UserRepository=MagicMock(),
                GcsService=MagicMock(),
                IamSignerCredentials=MagicMock(),
                gemini_generate_image=gen_2,
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(side_effect=HTTPException(403, detail="Denied")),
            ),
        ):
            _process_image_in_background(
                media_item_id=1216,
                request_dto=dto_ref_asset,
                current_user=sample_user,
            )
        gen_2.assert_not_called()
        assert media_repo_2.update.call_args.args[1]["status"] == (
            JobStatusEnum.FAILED
        )


class TestUpscaleSecurity:
    """Tests enforcing tenant and ownership authorization on Imagen upscale paths."""

    @pytest.mark.anyio
    async def test_start_upload_upscale_job_enforces_real_reference_auth(
        self,
        imagen_service,
        mock_media_repo,
        mock_source_asset_repo,
        mock_gcs_service,
        sample_user,
    ):
        mock_media_repo.create.side_effect = _assign_placeholder_id
        mock_gcs_service.download_bytes_from_gcs.return_value = None
        mock_source_asset_repo.get_by_id.return_value = MagicMock(
            id=101,
            workspace_id=10,
            deleted_at=None,
            gcs_uri="gs://test-bucket/legit.png",
        )
        mock_executor = MagicMock()

        # 1. Verify exact asset_ids / media_item_ids forwarded to ensure_can_reference_inputs
        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value={10}),
            ) as mock_refs,
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(None, None, 1, None)
                ),
            ),
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                source_asset_id=101,
                media_item_id_existing=202,
                parent_media_item_id=303,
            )
        mock_refs.assert_awaited_once_with(
            mock_media_repo.db,
            sample_user,
            media_item_ids=[202, 303],
            source_asset_ids=[101],
        )

        # 2. Exercise real ensure_can_reference_inputs: foreign SourceAsset -> 403
        mock_media_repo.create.reset_mock()
        mock_executor.submit.reset_mock()
        foreign_asset_res = MagicMock()
        foreign_asset_res.all.return_value = [
            (999, AssetScopeEnum.PRIVATE.value)
        ]
        mock_media_repo.db.execute = AsyncMock(return_value=foreign_asset_res)
        with (
            patch(
                "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
                new=AsyncMock(
                    side_effect=HTTPException(
                        status_code=403, detail="Forbidden"
                    )
                ),
            ) as mock_ws_auth_asset,
            pytest.raises(HTTPException) as exc_asset,
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                source_asset_id=101,
            )
        assert exc_asset.value.status_code == 403
        mock_ws_auth_asset.assert_awaited_once_with(999, sample_user)
        mock_media_repo.create.assert_not_called()
        mock_executor.submit.assert_not_called()

        # 3. Exercise real ensure_can_reference_inputs: foreign MediaItem -> 403
        foreign_media_res = MagicMock()
        foreign_media_res.all.return_value = [(999,)]
        mock_media_repo.db.execute = AsyncMock(return_value=foreign_media_res)
        with (
            patch(
                "src.workspaces.generation_workspace.WorkspaceAuth.authorize",
                new=AsyncMock(
                    side_effect=HTTPException(
                        status_code=403, detail="Forbidden"
                    )
                ),
            ) as mock_ws_auth_media,
            pytest.raises(HTTPException) as exc_media,
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                media_item_id_existing=202,
            )
        assert exc_media.value.status_code == 403
        mock_ws_auth_media.assert_awaited_once_with(999, sample_user)
        mock_media_repo.create.assert_not_called()
        mock_executor.submit.assert_not_called()

    @pytest.mark.anyio
    async def test_start_upload_upscale_job_never_forwards_gcs_uri(
        self,
        imagen_service,
        mock_media_repo,
        mock_source_asset_repo,
        mock_gcs_service,
        sample_user,
    ):
        asset = MagicMock(
            id=101,
            workspace_id=10,
            deleted_at=None,
            gcs_uri="gs://test-bucket/legit.png",
        )
        mock_source_asset_repo.get_by_id.return_value = asset
        mock_gcs_service.download_bytes_from_gcs.return_value = None
        mock_media_repo.create.side_effect = _assign_placeholder_id
        mock_executor = MagicMock()

        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value={10}),
            ),
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(None, None, 1, None)
                ),
            ),
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                source_asset_id=101,
            )

        submit_kwargs = mock_executor.submit.call_args.kwargs
        assert submit_kwargs["gcs_uri"] is None
        assert submit_kwargs["source_asset_id"] == 101

    @pytest.mark.anyio
    async def test_upscale_image_rejects_foreign_bucket_and_unauthorized_gcs_uri(
        self, imagen_service, mock_media_repo, sample_user, monkeypatch
    ):
        monkeypatch.setattr(config_service, "GENMEDIA_BUCKET", "app-bucket")
        imagen_service.gcs_service.bucket_name = "app-bucket"

        # 1. Foreign bucket rejected at DTO boundary and service defense-in-depth
        with pytest.raises(ValidationError):
            UpscaleImagenDto(user_image="gs://victim-bucket/secret.png")
        with pytest.raises(HTTPException) as exc_foreign:
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto.model_construct(
                    user_image="gs://victim-bucket/secret.png"
                ),
                user=sample_user,
            )
        assert exc_foreign.value.status_code == 403

        # 2. HTTP/HTTPS SSRF URI rejected at DTO boundary and service layer
        with pytest.raises(ValidationError):
            UpscaleImagenDto(user_image="https://example.com/secret.png")
        with pytest.raises(ValueError, match="HTTP/HTTPS"):
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto.model_construct(
                    user_image="https://example.com/secret.png"
                ),
                user=sample_user,
            )

        # 3. Invalid base64 never falls back to gcs_uri
        with pytest.raises(ValueError, match="Invalid base64"):
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(user_image="not-valid-base64!"),
                user=sample_user,
            )

        # 4. In-bucket GCS URI belonging to unauthorized workspace rejected
        asset_res = MagicMock()
        asset_res.all.return_value = [(999, "private")]
        media_res = MagicMock()
        media_res.all.return_value = []
        mock_media_repo.db.execute = AsyncMock(
            side_effect=[asset_res, media_res]
        )
        with (
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(
                    side_effect=HTTPException(
                        status_code=403, detail="Forbidden"
                    )
                ),
            ),
            pytest.raises(HTTPException) as exc_unauth,
        ):
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(
                    user_image="gs://app-bucket/private/secret.png"
                ),
                user=sample_user,
            )
        assert exc_unauth.value.status_code == 403

        # 5. Soft-deleted or untracked GCS URI rejected
        empty_res_1 = MagicMock()
        empty_res_1.all.return_value = []
        empty_res_2 = MagicMock()
        empty_res_2.all.return_value = []
        mock_media_repo.db.execute = AsyncMock(
            side_effect=[empty_res_1, empty_res_2]
        )
        with pytest.raises(HTTPException) as exc_untracked:
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(
                    user_image="gs://app-bucket/brand-guidelines/secret.pdf"
                ),
                user=sample_user,
            )
        assert exc_untracked.value.status_code == 403

        # 6. Path traversal, query, fragment, backslash, control/non-space whitespace, double-slash, and empty-path URIs rejected
        for bad_uri in (
            "gs://app-bucket/dir/../secret.png",
            "gs://app-bucket/dir/img.png?alt=media",
            "gs://app-bucket/dir/img.png#frag",
            "gs://app-bucket/dir\\img.png",
            "gs://app-bucket/dir/\x00img.png",
            "gs://app-bucket/dir/\nimg.png",
            "gs://app-bucket/dir/\x7fimg.png",
            "gs://app-bucket/dir//img.png",
            "gs://app-bucket/",
        ):
            with pytest.raises(ValidationError):
                UpscaleImagenDto(user_image=bad_uri)
            with pytest.raises(HTTPException) as exc_bad_path:
                await imagen_service.upscale_image_for_user(
                    UpscaleImagenDto.model_construct(user_image=bad_uri),
                    user=sample_user,
                )
            assert exc_bad_path.value.status_code == 400

        # 6b. Existing persisted filenames with internal ASCII spaces are allowed
        space_asset = MagicMock()
        space_asset.all.return_value = [(10, AssetScopeEnum.PRIVATE)]
        space_media = MagicMock()
        space_media.all.return_value = []
        mock_media_repo.db.execute = AsyncMock(
            side_effect=[space_asset, space_media]
        )
        with (
            patch(
                "src.images.imagen_service.WorkspaceAuth.authorize",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch.object(
                imagen_service,
                "upscale_image",
                new=AsyncMock(return_value=None),
            ),
        ):
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(
                    user_image="gs://app-bucket/source_assets/1/Screenshot 2026.png"
                ),
                user=sample_user,
            )

        # 7. Uppercase GS://, whitespace/empty input, null workspace_id, unconfigured bucket
        with pytest.raises(ValidationError):
            UpscaleImagenDto(user_image="GS://app-bucket/img.png")
        with pytest.raises(ValueError, match="lowercase gs://"):
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto.model_construct(
                    user_image="GS://app-bucket/img.png"
                ),
                user=sample_user,
            )
        with pytest.raises(ValidationError):
            UpscaleImagenDto(user_image="   ")
        with pytest.raises(ValueError, match="Image input is required"):
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto.model_construct(user_image="   "),
                user=sample_user,
            )

        null_ws_asset = MagicMock()
        null_ws_asset.all.return_value = [(None, "private")]
        null_ws_media = MagicMock()
        null_ws_media.all.return_value = []
        mock_media_repo.db.execute = AsyncMock(
            side_effect=[null_ws_asset, null_ws_media]
        )
        with pytest.raises(HTTPException) as exc_null_ws:
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(user_image="gs://app-bucket/null-ws.png"),
                user=sample_user,
            )
        assert exc_null_ws.value.status_code == 403

        imagen_service.gcs_service.bucket_name = ""
        with pytest.raises(HTTPException) as exc_nobucket:
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(user_image="gs://app-bucket/any.png"),
                user=sample_user,
            )
        assert exc_nobucket.value.status_code == 500

    @pytest.mark.anyio
    async def test_upscale_image_allows_authorized_media_and_system_asset(
        self, imagen_service, mock_media_repo, sample_user, monkeypatch
    ):
        monkeypatch.setattr(config_service, "GENMEDIA_BUCKET", "app-bucket")
        imagen_service.gcs_service.bucket_name = "app-bucket"

        # 1. SYSTEM SourceAsset allowed without WorkspaceAuth
        sys_asset_res = MagicMock()
        sys_asset_res.all.return_value = [(99, AssetScopeEnum.SYSTEM.value)]
        mock_media_repo.db.execute = AsyncMock(return_value=sys_asset_res)

        with (
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(),
            ) as mock_ws_auth,
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_img = MagicMock()
            mock_img.image.gcs_uri = "gs://app-bucket/upscaled_sys.png"
            mock_gen.return_value = (mock_img, None)

            res = await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(user_image="gs://app-bucket/sys/model.png"),
                user=sample_user,
            )
            assert res.image.gcs_uri == "gs://app-bucket/upscaled_sys.png"
            mock_ws_auth.assert_not_awaited()

        # 2. Multi-workspace fallback: first workspace (10) denied, second (999) authorized -> allowed
        asset_res = MagicMock()
        asset_res.all.return_value = [(999, AssetScopeEnum.PRIVATE.value)]
        media_res = MagicMock()
        media_res.all.return_value = [(10,)]
        mock_media_repo.db.execute = AsyncMock(
            side_effect=[asset_res, media_res]
        )
        with (
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(
                    side_effect=[
                        HTTPException(status_code=403, detail="Forbidden"),
                        MagicMock(id=999),
                    ]
                ),
            ) as mock_ws_auth,
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_img = MagicMock()
            mock_img.image.gcs_uri = "gs://app-bucket/upscaled_media.png"
            mock_gen.return_value = (mock_img, None)

            res_media = await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(user_image="gs://app-bucket/media/item.png"),
                user=sample_user,
            )
            assert (
                res_media.image.gcs_uri == "gs://app-bucket/upscaled_media.png"
            )
            assert mock_ws_auth.await_args_list == [
                ((10, sample_user), {}),
                ((999, sample_user), {}),
            ]

        # 3. Valid base64 payload allowed through upscale_image_for_user
        import base64

        valid_b64 = base64.b64encode(b"fake_png_bytes").decode("ascii")
        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_img = MagicMock()
            mock_img.image.gcs_uri = "gs://app-bucket/upscaled_b64.png"
            mock_gen.return_value = (mock_img, None)
            res_b64 = await imagen_service.upscale_image_for_user(
                UpscaleImagenDto(user_image=valid_b64),
                user=sample_user,
            )
            assert res_b64.image.gcs_uri == "gs://app-bucket/upscaled_b64.png"

    @pytest.mark.anyio
    async def test_start_upload_upscale_job_rejects_deleted_and_invalid_ids(
        self,
        imagen_service,
        mock_source_asset_repo,
        mock_media_repo,
        sample_user,
    ):
        mock_executor = MagicMock()

        # 1. Non-positive source_asset_id / media_item_id_existing rejected with 400 (even with file_bytes)
        for kwargs in (
            {"media_item_id_existing": -1},
            {"media_item_id_existing": 0},
            {"source_asset_id": 101, "media_item_id_existing": -1},
            {"file_bytes": b"png", "media_item_id_existing": -1},
            {"file_bytes": b"png", "source_asset_id": 0},
        ):
            with pytest.raises(HTTPException) as exc_bad_id:
                await imagen_service.start_upload_upscale_job(
                    user=sample_user,
                    executor=mock_executor,
                    workspace_id=10,
                    mime_type="image/png",
                    **kwargs,
                )
            assert exc_bad_id.value.status_code == 400

        # 2. Soft-deleted SourceAsset rejected with 404
        mock_source_asset_repo.get_by_id.return_value = MagicMock(
            id=101,
            workspace_id=10,
            deleted_at=datetime.datetime.now(datetime.UTC),
            gcs_uri="gs://app-bucket/deleted.png",
        )
        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=set()),
            ),
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            pytest.raises(HTTPException) as exc_del_asset,
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                source_asset_id=101,
            )
        assert exc_del_asset.value.status_code == 404

        # 3. Soft-deleted MediaItem rejected with 404
        mock_media_repo.get_by_id.return_value = MagicMock(
            id=202,
            workspace_id=10,
            deleted_at=datetime.datetime.now(datetime.UTC),
            gcs_uris=["gs://app-bucket/deleted_media.png"],
        )
        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value=set()),
            ),
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            pytest.raises(HTTPException) as exc_del_media,
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                media_item_id_existing=202,
            )
        assert exc_del_media.value.status_code == 404

    @patch("src.images.imagen_service.generate_image_thumbnail_from_gcs")
    @patch("src.common.media_utils.generate_image_thumbnail_from_gcs")
    @patch("src.database.WorkerDatabase")
    def test_upload_upscale_worker_allows_authorized_cross_workspace_media(
        self,
        mock_worker_db_class,
        mock_thumb_mu,
        mock_thumb_is,
        sample_user,
    ):
        _ = (mock_thumb_mu, mock_thumb_is)
        mock_db_context = AsyncMock()
        mock_db_factory = MagicMock(return_value=mock_db_context)
        mock_worker_db_class.return_value.__aenter__.return_value = (
            mock_db_factory
        )

        with (
            patch(
                "src.images.imagen_service.MediaRepository",
            ) as mock_media_repo_class,
            patch(
                "src.images.imagen_service.SourceAssetRepository",
            ) as mock_source_asset_repo_class,
            patch(
                "src.images.imagen_service.ImagenService",
            ) as mock_imagen_service_class,
            patch(
                "src.images.imagen_service.GcsService",
            ),
            patch(
                "src.images.imagen_service.IamSignerCredentials",
            ),
            patch(
                "src.images.imagen_service.GeminiService",
            ),
            patch(
                "src.workspaces.workspace_auth_guard.WorkspaceAuth.authorize",
                new=AsyncMock(return_value=MagicMock(id=99)),
            ) as mock_ws_auth,
        ):
            mock_media_repo = AsyncMock()
            bucket = config_service.GENMEDIA_BUCKET
            mock_media_repo.get_by_id.return_value = MagicMock(
                id=403,
                workspace_id=99,
                deleted_at=None,
                gcs_uris=[f"gs://{bucket}/shared_media.png"],
                original_gcs_uris=[],
                titles=["Shared"],
                descriptions=["Shared desc"],
            )
            mock_media_repo_class.return_value = mock_media_repo
            mock_source_asset_repo_class.return_value = AsyncMock()
            mock_imagen_inst = AsyncMock()
            mock_imagen_inst.upscale_image.return_value = MagicMock(
                image=MagicMock(gcs_uri=f"gs://{bucket}/upscaled_shared.png")
            )
            mock_imagen_service_class.return_value = mock_imagen_inst

            _process_upload_upscale_in_background(
                media_item_id=707,
                workspace_id=10,
                user=sample_user,
                gcs_uri=None,
                file_bytes=None,
                filename=None,
                upscale_factor="x4",
                aspect_ratio=None,
                media_item_id_existing=403,
            )

        mock_ws_auth.assert_awaited_once_with(99, sample_user)
        mock_imagen_inst.upscale_image.assert_awaited_once()
        assert mock_media_repo.update.call_args.args[0] == 707
        update_payload = mock_media_repo.update.call_args.args[1]
        assert update_payload["status"] == JobStatusEnum.COMPLETED
        assert update_payload["gcs_uris"] == [
            f"gs://{bucket}/upscaled_shared.png"
        ]
        assert update_payload["source_media_items"][0]["media_item_id"] == 403

    @pytest.mark.anyio
    async def test_start_upload_upscale_job_resolves_jpeg_and_webp_mime_safely(
        self,
        imagen_service,
        mock_media_repo,
        mock_source_asset_repo,
        mock_gcs_service,
        sample_user,
    ):
        mock_media_repo.create.side_effect = _assign_placeholder_id
        mock_gcs_service.download_bytes_from_gcs.return_value = None
        mock_executor = MagicMock()

        # 1. JPEG source asset passes image/jpeg
        mock_source_asset_repo.get_by_id.return_value = MagicMock(
            id=101,
            workspace_id=10,
            deleted_at=None,
            mime_type=MimeTypeEnum.IMAGE_JPEG,
            gcs_uri="gs://test-bucket/photo.jpg",
        )
        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value={10}),
            ),
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(None, None, 1, None)
                ),
            ),
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/png",
                source_asset_id=101,
            )
        assert (
            mock_executor.submit.call_args.kwargs["mime_type"] == "image/jpeg"
        )

        # 2. Legacy WebP source asset falls back safely to image/png
        mock_executor.submit.reset_mock()
        mock_source_asset_repo.get_by_id.return_value = MagicMock(
            id=102,
            workspace_id=10,
            deleted_at=None,
            mime_type=MimeTypeEnum.IMAGE_WEBP,
            gcs_uri="gs://test-bucket/legacy.webp",
        )
        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value={10}),
            ),
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=GenerationContext(10, 10, None)),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(None, None, 1, None)
                ),
            ),
        ):
            await imagen_service.start_upload_upscale_job(
                user=sample_user,
                executor=mock_executor,
                workspace_id=10,
                mime_type="image/webp",
                source_asset_id=102,
            )
        assert mock_executor.submit.call_args.kwargs["mime_type"] == "image/png"

    def test_upload_upscale_worker_resolves_jpeg_and_webp_mime_safely(
        self, sample_user
    ):
        # Background worker forwards JPEG/PNG safely to UpscaleImagenDto
        with patch("src.database.WorkerDatabase") as mock_worker_db_class:
            mock_db_context = AsyncMock()
            mock_worker_db_class.return_value.__aenter__.return_value = (
                MagicMock(return_value=mock_db_context)
            )
            with (
                patch("src.images.imagen_service.MediaRepository") as mr_cls,
                patch(
                    "src.images.imagen_service.SourceAssetRepository"
                ) as sar_cls,
                patch("src.images.imagen_service.ImagenService") as is_cls,
                patch("src.images.imagen_service.GcsService"),
                patch("src.images.imagen_service.IamSignerCredentials"),
                patch("src.images.imagen_service.GeminiService"),
                patch(
                    "src.images.imagen_service.generate_image_thumbnail_from_gcs",
                    return_value="gs://bucket/thumb.webp",
                ),
            ):
                bucket = config_service.GENMEDIA_BUCKET
                mr_cls.return_value = AsyncMock()
                sar = AsyncMock()
                sar_cls.return_value = sar
                is_inst = AsyncMock()
                is_inst.upscale_image.return_value = MagicMock(
                    image=MagicMock(gcs_uri=f"gs://{bucket}/up.png")
                )
                is_cls.return_value = is_inst

                sar.get_by_id.return_value = MagicMock(
                    id=101,
                    workspace_id=10,
                    deleted_at=None,
                    scope="private",
                    mime_type=MimeTypeEnum.IMAGE_JPEG,
                    gcs_uri=f"gs://{bucket}/photo.jpg",
                    titles=["T"],
                    descriptions=["D"],
                    original_filename="photo.jpg",
                )
                _process_upload_upscale_in_background(
                    media_item_id=801,
                    workspace_id=10,
                    user=sample_user,
                    gcs_uri=None,
                    file_bytes=None,
                    filename=None,
                    upscale_factor="x2",
                    aspect_ratio=None,
                    source_asset_id=101,
                    mime_type="image/png",
                )
                assert (
                    is_inst.upscale_image.await_args.args[0].mime_type
                    == MimeTypeEnum.IMAGE_JPEG
                )

                is_inst.upscale_image.reset_mock()
                sar.get_by_id.return_value = MagicMock(
                    id=102,
                    workspace_id=10,
                    deleted_at=None,
                    scope="private",
                    mime_type=MimeTypeEnum.IMAGE_WEBP,
                    gcs_uri=f"gs://{bucket}/legacy.webp",
                    titles=["W"],
                    descriptions=["D"],
                    original_filename="legacy.webp",
                )
                _process_upload_upscale_in_background(
                    media_item_id=802,
                    workspace_id=10,
                    user=sample_user,
                    gcs_uri=None,
                    file_bytes=None,
                    filename=None,
                    upscale_factor="x2",
                    aspect_ratio=None,
                    source_asset_id=102,
                    mime_type="image/webp",
                )
                assert (
                    is_inst.upscale_image.await_args.args[0].mime_type
                    == MimeTypeEnum.IMAGE_PNG
                )

                # Legacy JPEG row stored as .png in GCS must resolve to IMAGE_PNG
                is_inst.upscale_image.reset_mock()
                sar.get_by_id.return_value = MagicMock(
                    id=103,
                    workspace_id=10,
                    deleted_at=None,
                    scope="private",
                    mime_type=MimeTypeEnum.IMAGE_JPEG,
                    gcs_uri=f"gs://{bucket}/source_assets/1/originals/abc.png",
                    titles=["Legacy"],
                    descriptions=["D"],
                    original_filename="abc.jpg",
                )
                _process_upload_upscale_in_background(
                    media_item_id=803,
                    workspace_id=10,
                    user=sample_user,
                    gcs_uri=None,
                    file_bytes=None,
                    filename=None,
                    upscale_factor="x2",
                    aspect_ratio=None,
                    source_asset_id=103,
                    mime_type="image/jpeg",
                )
                assert (
                    is_inst.upscale_image.await_args.args[0].mime_type
                    == MimeTypeEnum.IMAGE_PNG
                )

    @pytest.mark.anyio
    async def test_upscale_image_applies_exif6_upright_dimensions(
        self, imagen_service
    ):
        exif6_img = PILImage.new("RGB", (400, 300), color="red")
        exif = exif6_img.getexif()
        exif[0x0112] = 6
        in_buf = io.BytesIO()
        exif6_img.save(in_buf, format="JPEG", exif=exif.tobytes())
        input_bytes = in_buf.getvalue()

        gen_img = PILImage.new("RGB", (300, 300), color="green")
        gen_buf = io.BytesIO()
        gen_img.save(gen_buf, format="PNG")
        gen_bytes = gen_buf.getvalue()

        imagen_service.gcs_service.download_bytes_from_gcs = MagicMock(
            side_effect=[input_bytes, gen_bytes]
        )
        imagen_service.gcs_service.store_to_gcs = MagicMock(
            return_value="gs://test-bucket/upscaled_images/exif6_up.png"
        )

        request_dto = UpscaleImagenDto(
            user_image="gs://test-bucket/exif6.jpg",
            upscale_factor="x2",
            mime_type=MimeTypeEnum.IMAGE_JPEG,
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        )

        with (
            patch(
                "src.images.imagen_service.gemini_generate_image"
            ) as mock_gemini_gen,
            patch(
                "src.images.imagen_service.GenAIModelSetup.get_global_client"
            ),
        ):
            mock_gen = MagicMock()
            mock_gen.image.gcs_uri = "gs://test-bucket/gemini_images/raw.png"
            mock_gemini_gen.return_value = (mock_gen, None)
            result = await imagen_service.upscale_image(request_dto)

        assert result is not None
        stored_contents = (
            imagen_service.gcs_service.store_to_gcs.call_args.kwargs["contents"]
        )
        with PILImage.open(io.BytesIO(stored_contents)) as out:
            assert out.size == (600, 800)


class TestNanoBanana3DispatchAndErrors:
    @pytest.mark.anyio
    async def test_start_image_generation_job_routes_nb3_and_suppresses_batch_lineage(
        self,
        imagen_service,
        mock_media_repo,
        sample_user,
    ):
        from src.workspaces.generation_workspace import GenerationContext

        mock_media_repo.create.side_effect = _assign_placeholder_id
        mock_executor = MagicMock()
        ctx = GenerationContext(10, 10, None)

        with (
            patch(
                "src.images.imagen_service.ensure_can_reference_inputs",
                new=AsyncMock(return_value={10}),
            ),
            patch(
                "src.images.imagen_service.resolve_generation_context",
                new=AsyncMock(return_value=ctx),
            ),
            patch(
                "src.images.imagen_service.resolve_revision_lineage",
                new=AsyncMock(
                    return_value=RevisionLineage(None, None, 1, None)
                ),
            ) as mock_lineage,
        ):
            res = await imagen_service.start_image_generation_job(
                CreateImagenDto(
                    workspace_id=10,
                    prompt="Studio sneaker",
                    generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                    number_of_media=2,
                    parent_media_item_id=None,
                    background="TRANSPARENT",
                    thinking_level="HIGH",
                    image_search=True,
                    url_context=True,
                    ultra_high_reference_detail=True,
                ),
                sample_user,
                mock_executor,
            )

        assert res.batch_id is not None
        assert res.batch_items is not None
        assert len(res.batch_items) == 2
        assert res.has_alpha is True
        assert res.thinking_level == "HIGH"
        assert res.image_search is True
        assert res.url_context is True
        assert res.ultra_high_reference_detail is True
        mock_lineage.assert_awaited_once()
        assert mock_lineage.await_args.kwargs["explicit_parent_id"] is None
        assert mock_lineage.await_args.kwargs["source_media_items"] is None
        mock_executor.submit.assert_called_once()

    @pytest.mark.anyio
    async def test_upscale_image_for_user_formats_nb3_vertex_error_as_502(
        self, imagen_service, sample_user
    ):
        from src.images.nano_banana_3_adapter import (
            NanoBanana3ApiError,
            register_redact_token,
        )

        tok = ("ya" + "29.") + "nb3-upscale-secret-token-123"
        register_redact_token(tok)
        err_404 = NanoBanana3ApiError(
            404,
            "Publisher Model `projects/p/locations/global/publishers/google/models/gemini-nano-banana-3` "
            f"was not found (Bearer {tok})",
        )
        imagen_service.upscale_image = AsyncMock(side_effect=err_404)

        with pytest.raises(HTTPException) as exc:
            await imagen_service.upscale_image_for_user(
                UpscaleImagenDto.model_construct(
                    user_image="data:image/png;base64,AAAA",
                    upscale_factor="x2",
                    mime_type=MimeTypeEnum.IMAGE_PNG,
                    generation_model=GenerationModelEnum.GEMINI_NANO_BANANA_3,
                ),
                sample_user,
            )

        assert exc.value.status_code == 502
        assert (
            "Model 'gemini-nano-banana-3' is not available" in exc.value.detail
        )
        assert tok not in exc.value.detail
