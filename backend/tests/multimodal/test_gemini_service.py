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
"""Tests for Gemini Service."""


from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from google.genai import errors

from src.audios.dto.create_audio_dto import CreateAudioDto
from src.common.base_dto import GenerationModelEnum
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.multimodal.gemini_service import (
    GeminiService,
    PromptTargetEnum,
    ResponseMimeTypeEnum,
)
from src.multimodal.rewriters import (
    ITERATE_AUDIO_TEXT_PROMPT_TEMPLATE,
    REWRITE_AUDIO_TEXT_PROMPT_TEMPLATE,
)


@pytest.fixture(name="gemini_service")
def fixture_gemini_service():
    with patch(
        "src.multimodal.gemini_service.GeminiModelSetup.init"
    ) as mock_init:
        mock_client = MagicMock()
        mock_init.return_value = mock_client
        service = GeminiService()
        service.client = mock_client
        return service


def test_generate_structured_prompt_json(gemini_service):
    mock_response = MagicMock()
    mock_response.text = '{"prompt": "enhanced prompt"}'
    # Return response when generate_content is called
    gemini_service.client.models.generate_content.return_value = mock_response

    res = gemini_service.generate_structured_prompt(
        original_prompt="test",
        target_type=PromptTargetEnum.IMAGE,
        prompt_template="enhance:",
    )

    assert res == '{"prompt": "enhanced prompt"}'
    gemini_service.client.models.generate_content.assert_called_once()


def test_generate_structured_prompt_text(gemini_service):
    mock_response = MagicMock()
    mock_response.text = "enhanced prompt"
    gemini_service.client.models.generate_content.return_value = mock_response

    res = gemini_service.generate_structured_prompt(
        original_prompt="test",
        target_type=PromptTargetEnum.IMAGE,
        prompt_template="enhance:",
        response_mime_type=ResponseMimeTypeEnum.TEXT,
    )

    assert res == "enhanced prompt"


def test_generate_random_or_rewrite_prompt(gemini_service):
    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = "random prompt"

        res = gemini_service.generate_random_or_rewrite_prompt(
            PromptTargetEnum.IMAGE
        )

        assert res == "random prompt"
        mock_gen.assert_called_once()


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_success(gemini_service):
    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image",
        workspace_id=1,
    )

    # generate_structured_prompt is SYNC in the code (def, not async def)
    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = '{"prompt": "enhanced"}'

        # enhance_prompt_from_dto IS async!
        res = await gemini_service.enhance_prompt_from_dto(
            dto, PromptTargetEnum.IMAGE
        )

        assert res == '{"prompt": "enhanced"}'


def test_generate_text_success(gemini_service):
    mock_response = MagicMock()
    mock_response.text = "Plain text answer"
    gemini_service.client.models.generate_content.return_value = mock_response

    res = gemini_service.generate_text("Hello")

    assert res == "Plain text answer"


def test_config_service_defaults_gemini_models_to_argon(monkeypatch):
    from src.config.config_service import ConfigService

    monkeypatch.delenv("GEMINI_MODEL_ID", raising=False)
    monkeypatch.delenv("GEMINI_AUDIO_ANALYSIS_MODEL_ID", raising=False)

    cfg = ConfigService(_env_file=None, PROJECT_ID="test-proj")

    assert cfg.GEMINI_MODEL_ID == "gemini-4-argon"
    assert cfg.GEMINI_AUDIO_ANALYSIS_MODEL_ID == "gemini-4-argon"


def test_config_service_respects_gemini_model_id_env_override(monkeypatch):
    from src.config.config_service import ConfigService

    monkeypatch.setenv("GEMINI_MODEL_ID", "gemini-3.8-flash")

    cfg = ConfigService(_env_file=None, PROJECT_ID="test-proj")

    assert cfg.GEMINI_MODEL_ID == "gemini-3.8-flash"


def test_gemini_service_default_rewriter_and_pdf_extraction_use_argon(
    gemini_service,
):
    mock_response = MagicMock()
    mock_response.text = (
        '{"color_palette": ["#000"], "tone_of_voice_summary": "cool",'
        ' "visual_style_summary": "sleek", "workspace_id": "123"}'
    )
    gemini_service.client.models.generate_content.return_value = mock_response

    assert gemini_service.rewriter_model == "gemini-4-argon"
    gemini_service.extract_brand_info_from_pdf("gs://bucket/file.pdf")

    call_kwargs = gemini_service.client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-4-argon"


@pytest.mark.parametrize(
    ("input_model", "expected_model"),
    [
        ("gemini-2.5-pro", "gemini-4-argon"),
        ("gemini-2.5-flash", "gemini-4-hydrogen"),
    ],
)
def test_generate_text_normalizes_retired_model_id_override(
    gemini_service, input_model, expected_model
):
    mock_response = MagicMock()
    mock_response.text = "Plain text answer"
    gemini_service.client.models.generate_content.return_value = mock_response

    res = gemini_service.generate_text("Hello", model_id=input_model)

    assert res == "Plain text answer"
    call_kwargs = gemini_service.client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == expected_model


def test_generate_text_without_model_id_honors_rewriter_model_override(
    gemini_service,
):
    mock_response = MagicMock()
    mock_response.text = "Plain text answer"
    gemini_service.client.models.generate_content.return_value = mock_response
    gemini_service.rewriter_model = "gemini-3.8-flash"

    res = gemini_service.generate_text("Hello")

    assert res == "Plain text answer"
    call_kwargs = gemini_service.client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3.8-flash"


@pytest.mark.parametrize(
    ("input_model", "expected_model"),
    [
        ("gemini-2.5-pro", "gemini-4-argon"),
        ("gemini-2.5-flash", "gemini-4-hydrogen"),
    ],
)
def test_generate_media_metadata_normalizes_retired_models(
    gemini_service, input_model, expected_model
):
    mock_response = MagicMock()
    mock_response.text = '{"items": [{"title": "Media Title", "description": "Media Description"}]}'
    gemini_service.client.models.generate_content.return_value = mock_response

    gemini_service.generate_media_metadata(
        prompt="Describe this asset",
        media_uris=None,
        model_name=input_model,
    )

    call_kwargs = gemini_service.client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == expected_model


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("input_model", "expected_model"),
    [
        ("gemini-2.5-pro", "gemini-4-argon"),
        ("gemini-2.5-flash", "gemini-4-hydrogen"),
    ],
)
async def test_generate_multimodal_normalizes_retired_models(
    gemini_service, input_model, expected_model
):
    import inspect
    from typing import Any

    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from src.users.user_model import UserModel

    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Summarize this.",
        model=input_model,
    )
    gemini_service.client.aio.models.generate_content = AsyncMock(
        return_value=MagicMock(text="Summary")
    )

    generate_fn: Any = gemini_service.generate_multimodal
    if "current_user" in inspect.signature(generate_fn).parameters:
        current_user = UserModel(id=1, email="user@test.com", name="User")
        res = await generate_fn(request, current_user=current_user)
    else:
        res = await generate_fn(request)

    assert res == "Summary"
    call_kwargs = (
        gemini_service.client.aio.models.generate_content.call_args.kwargs
    )
    assert call_kwargs["model"] == expected_model


def test_extract_brand_info_from_pdf_success(gemini_service):
    mock_response = MagicMock()
    mock_response.text = '{"color_palette": ["#000"], "tone_of_voice_summary": "cool", "visual_style_summary": "sleek", "workspace_id": "123"}'
    gemini_service.client.models.generate_content.return_value = mock_response

    # extract_brand_info_from_pdf is sync
    res = gemini_service.extract_brand_info_from_pdf("gs://bucket/file.pdf")

    assert res["color_palette"] == ["#000"]


def test_aggregate_brand_info_success(gemini_service):
    partial = [
        {
            "color_palette": ["#000"],
            "tone_of_voice_summary": "cool",
            "visual_style_summary": "sleek",
            "workspace_id": "123",
            "name": "Brand X",
        },
    ]

    mock_response = MagicMock()
    mock_response.text = '{"color_palette": ["#000"], "tone_of_voice_summary": "cool", "visual_style_summary": "sleek", "workspace_id": "123"}'
    gemini_service.client.models.generate_content.return_value = mock_response

    # aggregate_brand_info is sync
    res = gemini_service.aggregate_brand_info(partial)

    assert res is not None
    assert res.color_palette == ["#000000"]


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_with_brand_guidelines(gemini_service):
    from src.images.dto.create_imagen_dto import CreateImagenDto

    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image",
        workspace_id=1,
        use_brand_guidelines=True,
    )

    gemini_service.brand_guideline_repo = AsyncMock()
    mock_data = MagicMock()
    mock_guideline = MagicMock(
        color_palette=["#1A73E8"],
        brand_donts=["neon colors"],
        image_guidance=None,
        video_guidance=None,
        visual_style_summary="Visual summary",
        tone_of_voice_summary="Tone summary",
    )
    mock_data.data = [mock_guideline]
    gemini_service.brand_guideline_repo.query.return_value = mock_data

    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = '{"prompt": "enhanced"}'

        res = await gemini_service.enhance_prompt_from_dto(
            dto, PromptTargetEnum.IMAGE
        )
        assert res == '{"prompt": "enhanced"}'
        gemini_service.brand_guideline_repo.query.assert_called_once()
        original_prompt = mock_gen.call_args.kwargs["original_prompt"]
        assert (
            "Based on the following brand guidelines, enhance the user's prompt."
            in original_prompt
        )
        assert "**Brand Colors:** #1A73E8" in original_prompt
        assert "**Visual Style:** Visual summary" in original_prompt
        assert "**Avoid:** neon colors" in original_prompt
        assert "Tone summary" not in original_prompt


@pytest.mark.anyio
async def test_apply_brand_guidelines_to_dto_direct_and_pure(gemini_service):
    from src.images.dto.create_imagen_dto import CreateImagenDto

    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image",
        workspace_id=10,
        context_workspace_id=20,
        use_brand_guidelines=True,
    )

    gemini_service.brand_guideline_repo = AsyncMock()
    mock_data = MagicMock()
    mock_guideline = MagicMock(
        color_palette=[],
        brand_donts=[],
        image_guidance=None,
        video_guidance=None,
        visual_style_summary="  Visual summary  ",
        tone_of_voice_summary="  Tone summary  ",
    )
    mock_data.data = [mock_guideline]
    gemini_service.brand_guideline_repo.query.return_value = mock_data

    res = await gemini_service.apply_brand_guidelines_to_dto(dto)

    assert dto.prompt == "test prompt"
    gemini_service.brand_guideline_repo.query.assert_awaited_once()
    assert (
        gemini_service.brand_guideline_repo.query.call_args.kwargs[
            "workspace_id"
        ]
        == 20
    )
    assert res == (
        "Follow these brand guidelines when generating:\n"
        "**Visual Style:** Visual summary\n"
        "\n---\n\n"
        "test prompt"
    )


@pytest.mark.anyio
async def test_apply_brand_guidelines_to_dto_missing_guideline_returns_unchanged(
    gemini_service,
):
    from src.images.dto.create_imagen_dto import CreateImagenDto

    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image",
        workspace_id=10,
        use_brand_guidelines=True,
    )

    gemini_service.brand_guideline_repo = AsyncMock()
    mock_data = MagicMock()
    mock_data.data = []
    gemini_service.brand_guideline_repo.query.return_value = mock_data

    res = await gemini_service.apply_brand_guidelines_to_dto(dto)

    assert res == "test prompt"
    assert "---" not in res
    gemini_service.brand_guideline_repo.query.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("visual", "tone"),
    [
        (None, None),
        ("", ""),
        ("   ", "\n\t "),
    ],
)
async def test_apply_brand_guidelines_to_dto_blank_summaries_skip_separator(
    gemini_service,
    visual,
    tone,
):
    from src.images.dto.create_imagen_dto import CreateImagenDto

    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image",
        workspace_id=10,
        use_brand_guidelines=True,
    )

    gemini_service.brand_guideline_repo = AsyncMock()
    mock_data = MagicMock()
    mock_guideline = MagicMock()
    mock_guideline.visual_style_summary = visual
    mock_guideline.tone_of_voice_summary = tone
    mock_data.data = [mock_guideline]
    gemini_service.brand_guideline_repo.query.return_value = mock_data

    res = await gemini_service.apply_brand_guidelines_to_dto(dto)

    assert res == "test prompt"
    assert "---" not in res


@pytest.mark.anyio
async def test_apply_brand_guidelines_to_dto_skips_gemini_i2i(gemini_service):
    from src.images.dto.create_imagen_dto import CreateImagenDto

    dto = CreateImagenDto(
        prompt="make the sky brighter",
        generation_model="gemini-3.1-flash-image-preview",
        workspace_id=10,
        use_brand_guidelines=True,
        source_asset_ids=[1],
    )

    gemini_service.brand_guideline_repo = AsyncMock()

    res = await gemini_service.apply_brand_guidelines_to_dto(dto)

    assert res == "make the sky brighter"
    gemini_service.brand_guideline_repo.query.assert_not_called()


@pytest.mark.anyio
async def test_apply_brand_guidelines_to_dto_skips_when_disabled(
    gemini_service,
):
    from src.images.dto.create_imagen_dto import CreateImagenDto

    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image",
        workspace_id=10,
        use_brand_guidelines=False,
    )

    gemini_service.brand_guideline_repo = AsyncMock()

    res = await gemini_service.apply_brand_guidelines_to_dto(dto)

    assert res == "test prompt"
    gemini_service.brand_guideline_repo.query.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("target_kind", ["image", "video"])
async def test_enhance_prompt_from_dto_uses_context_workspace_for_guidelines(
    target_kind,
    gemini_service,
):
    from src.images.dto.create_imagen_dto import CreateImagenDto
    from src.videos.dto.create_veo_dto import CreateVeoDto

    if target_kind == "image":
        dto = CreateImagenDto(
            prompt="test prompt",
            generation_model="gemini-3.1-flash-image",
            workspace_id=10,
            context_workspace_id=30,
            use_brand_guidelines=True,
        )
        target_type = PromptTargetEnum.IMAGE
    else:
        dto = CreateVeoDto(
            prompt="test video prompt",
            generation_model="veo-3.1-generate-001",
            workspace_id=10,
            context_workspace_id=30,
            use_brand_guidelines=True,
        )
        target_type = PromptTargetEnum.VIDEO

    gemini_service.brand_guideline_repo = AsyncMock()
    mock_guideline = MagicMock(
        visual_style_summary="Shared style",
        tone_of_voice_summary="Shared tone",
    )
    gemini_service.brand_guideline_repo.query.return_value = MagicMock(
        data=[mock_guideline]
    )

    with patch.object(
        gemini_service, "generate_structured_prompt", return_value="ok"
    ):
        res = await gemini_service.enhance_prompt_from_dto(dto, target_type)

    assert res == "ok"
    search_arg = gemini_service.brand_guideline_repo.query.call_args.args[0]
    kwargs = gemini_service.brand_guideline_repo.query.call_args.kwargs
    assert search_arg.workspace_id == 30
    assert kwargs["workspace_id"] == 30


@pytest.mark.anyio
async def test_apply_brand_guidelines_to_dto_uses_explicit_brand_guideline_id(
    gemini_service,
):
    from src.common.schema.media_item_model import JobStatusEnum
    from src.images.dto.create_imagen_dto import CreateImagenDto

    dto = CreateImagenDto(
        prompt="product shot",
        generation_model="gemini-3.1-flash-image",
        workspace_id=10,
        context_workspace_id=20,
        use_brand_guidelines=True,
        brand_guideline_id=42,
    )

    gemini_service.brand_guideline_repo = AsyncMock()
    gemini_service.brand_guideline_repo.get_by_id.return_value = MagicMock(
        id=42,
        workspace_id=20,
        status=JobStatusEnum.COMPLETED,
        color_palette=[],
        brand_donts=[],
        image_guidance=None,
        video_guidance=None,
        visual_style_summary="Holiday studio lighting",
        tone_of_voice_summary="Warm festive voice",
    )

    res = await gemini_service.apply_brand_guidelines_to_dto(dto)

    gemini_service.brand_guideline_repo.get_by_id.assert_awaited_once_with(42)
    gemini_service.brand_guideline_repo.query.assert_not_called()
    assert "**Visual Style:** Holiday studio lighting" in res
    assert "**Tone of Voice:**" not in res
    assert res.endswith("product shot")

    # Foreign workspace or non-completed kit is ignored safely.
    gemini_service.brand_guideline_repo.get_by_id.return_value = MagicMock(
        id=42,
        workspace_id=999,
        status=JobStatusEnum.COMPLETED,
        visual_style_summary="Foreign style",
        tone_of_voice_summary="Foreign tone",
    )
    assert (
        await gemini_service.apply_brand_guidelines_to_dto(dto)
        == "product shot"
    )

    gemini_service.brand_guideline_repo.get_by_id.return_value = MagicMock(
        id=42,
        workspace_id=20,
        status=JobStatusEnum.PROCESSING,
        visual_style_summary="In progress",
        tone_of_voice_summary="In progress",
    )
    assert (
        await gemini_service.apply_brand_guidelines_to_dto(dto)
        == "product shot"
    )


def test_generate_text_failure(gemini_service):
    gemini_service.client.models.generate_content.side_effect = Exception(
        "API Error"
    )
    with pytest.raises(Exception):
        gemini_service.generate_text("Hello")


def test_extract_brand_info_from_pdf_failure(gemini_service):
    # Setting side_effect triggers the Exception catch block
    gemini_service.client.models.generate_content.side_effect = Exception(
        "API Error"
    )
    res = gemini_service.extract_brand_info_from_pdf("gs://bucket/file.pdf")
    assert res == {}


def test_aggregate_brand_info_empty(gemini_service):
    res = gemini_service.aggregate_brand_info([])
    assert res is None


def test_aggregate_brand_info_multiple_items(gemini_service):
    partial = [
        {"colorPalette": ["#FF0000"], "toneOfVoiceSummary": "cool"},
        {"colorPalette": ["#00FF00"], "visualStyleSummary": "sleek"},
    ]
    mock_response = MagicMock()
    mock_response.text = '{"color_palette": ["#FF0000", "#00FF00"], "tone_of_voice_summary": "combined cool", "visual_style_summary": "combined sleek", "name": "Brand X"}'
    gemini_service.client.models.generate_content.return_value = mock_response

    res = gemini_service.aggregate_brand_info(partial)
    assert res is not None
    assert "#FF0000" in res.color_palette
    assert "#00FF00" in res.color_palette


@pytest.mark.anyio
async def test_generate_multimodal_success(gemini_service):
    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from src.source_assets.schema.source_asset_model import AssetScopeEnum
    from src.users.user_model import UserModel
    from src.workspaces.schema.workspace_model import (
        Workspace,
        WorkspaceScopeEnum,
    )

    current_user = UserModel(id=1, email="user@test.com", name="User")
    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Describe the image.",
        media_item_ids=[1],
        source_asset_ids=[2],
        model="gemini-3.5-flash",
    )

    media_rows = MagicMock()
    media_rows.all.return_value = [(1,)]
    ws_scope = MagicMock()
    ws_scope.scalar_one_or_none.return_value = WorkspaceScopeEnum.PERSONAL.value
    ws_doc = MagicMock()
    ws_doc.scalar_one_or_none.return_value = Workspace(
        id=1,
        name="My Workspace",
        owner_id=1,
        scope=WorkspaceScopeEnum.PERSONAL.value,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    asset_rows = MagicMock()
    asset_rows.all.return_value = [(99, AssetScopeEnum.SYSTEM)]

    gemini_service.media_item_repo = AsyncMock()
    gemini_service.media_item_repo.db.execute = AsyncMock(
        side_effect=[media_rows, ws_scope, ws_doc, asset_rows]
    )
    mock_media = MagicMock()
    mock_media.workspace_id = 1
    mock_media.gcs_uris = ["gs://bucket/media.png"]
    del mock_media.gcs_uri
    mock_media.mime_type = "image/png"
    gemini_service.media_item_repo.get_by_id.return_value = mock_media

    gemini_service.source_asset_repo = AsyncMock()
    mock_asset = MagicMock()
    mock_asset.workspace_id = 99
    mock_asset.gcs_uri = "gs://bucket/asset.png"
    mock_asset.mime_type = "image/png"
    gemini_service.source_asset_repo.get_by_id.return_value = mock_asset

    gemini_service.client.aio.models.generate_content = AsyncMock()
    mock_response = MagicMock()
    mock_response.text = "This is a great image."
    gemini_service.client.aio.models.generate_content.return_value = (
        mock_response
    )

    res = await gemini_service.generate_multimodal(
        request, current_user=current_user
    )

    assert res == "This is a great image."
    gemini_service.media_item_repo.get_by_id.assert_called_once_with(1)
    gemini_service.source_asset_repo.get_by_id.assert_called_once_with(2)
    gemini_service.client.aio.models.generate_content.assert_called_once()


@pytest.mark.anyio
async def test_generate_multimodal_failure(gemini_service):
    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from src.users.user_model import UserModel

    current_user = UserModel(id=1, email="user@test.com", name="User")
    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Describe the image.",
        model="gemini-3.5-flash",
    )

    gemini_service.client.aio.models.generate_content = AsyncMock()
    gemini_service.client.aio.models.generate_content.side_effect = Exception(
        "API Error"
    )

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await gemini_service.generate_multimodal(
            request, current_user=current_user
        )
    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "Failed to generate multimodal content."


@pytest.mark.anyio
async def test_generate_multimodal_allows_cross_workspace_shared_and_system_inputs(
    gemini_service,
):
    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from src.source_assets.schema.source_asset_model import AssetScopeEnum
    from src.users.user_model import UserModel
    from src.workspaces.schema.workspace_model import (
        Workspace,
        WorkspaceScopeEnum,
    )

    current_user = UserModel(id=1, email="user@test.com", name="User")
    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Combine team media and system asset.",
        media_item_ids=[10],
        source_asset_ids=[20],
        model="gemini-3.5-flash",
    )

    media_rows = MagicMock()
    media_rows.all.return_value = [(2,)]
    ws_scope = MagicMock()
    ws_scope.scalar_one_or_none.return_value = WorkspaceScopeEnum.PUBLIC.value
    ws_doc = MagicMock()
    ws_doc.scalar_one_or_none.return_value = Workspace(
        id=2,
        name="Public Team",
        owner_id=50,
        scope=WorkspaceScopeEnum.PUBLIC.value,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    asset_rows = MagicMock()
    asset_rows.all.return_value = [(99, AssetScopeEnum.SYSTEM)]

    gemini_service.media_item_repo = AsyncMock()
    gemini_service.media_item_repo.db.execute = AsyncMock(
        side_effect=[media_rows, ws_scope, ws_doc, asset_rows]
    )
    mock_media = MagicMock()
    mock_media.workspace_id = 2
    mock_media.gcs_uris = ["gs://bucket/team_media.png"]
    mock_media.mime_type = "image/png"
    gemini_service.media_item_repo.get_by_id.return_value = mock_media

    gemini_service.source_asset_repo = AsyncMock()
    mock_asset = MagicMock()
    mock_asset.workspace_id = 99
    mock_asset.gcs_uri = "gs://bucket/system_asset.png"
    mock_asset.mime_type = "image/png"
    gemini_service.source_asset_repo.get_by_id.return_value = mock_asset

    gemini_service.client.aio.models.generate_content = AsyncMock()
    mock_response = MagicMock()
    mock_response.text = "Cross-workspace success."
    gemini_service.client.aio.models.generate_content.return_value = (
        mock_response
    )

    res = await gemini_service.generate_multimodal(
        request, current_user=current_user
    )
    assert res == "Cross-workspace success."
    gemini_service.client.aio.models.generate_content.assert_called_once()


@pytest.mark.anyio
async def test_generate_multimodal_blocks_global_admin_foreign_personal_media_item(
    gemini_service,
):
    from fastapi import HTTPException

    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from src.users.user_model import UserModel, UserRoleEnum
    from src.workspaces.schema.workspace_model import (
        Workspace,
        WorkspaceScopeEnum,
    )

    global_admin = UserModel(
        id=1,
        email="admin@test.com",
        name="Global Admin",
        roles=[UserRoleEnum.ADMIN],
    )
    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Describe private image.",
        media_item_ids=[1],
        model="gemini-3.5-flash",
    )

    media_rows = MagicMock()
    media_rows.all.return_value = [(777,)]
    ws_scope = MagicMock()
    ws_scope.scalar_one_or_none.return_value = WorkspaceScopeEnum.PERSONAL.value
    ws_doc = MagicMock()
    ws_doc.scalar_one_or_none.return_value = Workspace(
        id=777,
        name="Colleague Personal",
        owner_id=99,
        scope=WorkspaceScopeEnum.PERSONAL.value,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    gemini_service.media_item_repo = AsyncMock()
    gemini_service.media_item_repo.db.execute = AsyncMock(
        side_effect=[media_rows, ws_scope, ws_doc]
    )
    gemini_service.client.aio.models.generate_content = AsyncMock()

    with pytest.raises(HTTPException) as exc_info:
        await gemini_service.generate_multimodal(
            request, current_user=global_admin
        )
    assert exc_info.value.status_code == 403
    gemini_service.client.aio.models.generate_content.assert_not_called()


@pytest.mark.anyio
async def test_generate_multimodal_blocks_foreign_personal_source_asset(
    gemini_service,
):
    from fastapi import HTTPException

    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from src.source_assets.schema.source_asset_model import AssetScopeEnum
    from src.users.user_model import UserModel, UserRoleEnum
    from src.workspaces.schema.workspace_model import (
        Workspace,
        WorkspaceScopeEnum,
    )

    global_admin = UserModel(
        id=1,
        email="admin@test.com",
        name="Global Admin",
        roles=[UserRoleEnum.ADMIN],
    )
    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Describe private asset.",
        source_asset_ids=[2],
        model="gemini-3.5-flash",
    )

    asset_rows = MagicMock()
    asset_rows.all.return_value = [(777, AssetScopeEnum.PRIVATE)]
    ws_scope = MagicMock()
    ws_scope.scalar_one_or_none.return_value = WorkspaceScopeEnum.PERSONAL.value
    ws_doc = MagicMock()
    ws_doc.scalar_one_or_none.return_value = Workspace(
        id=777,
        name="Colleague Personal",
        owner_id=99,
        scope=WorkspaceScopeEnum.PERSONAL.value,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    gemini_service.source_asset_repo = AsyncMock()
    gemini_service.source_asset_repo.db.execute = AsyncMock(
        side_effect=[asset_rows, ws_scope, ws_doc]
    )
    gemini_service.client.aio.models.generate_content = AsyncMock()

    with pytest.raises(HTTPException) as exc_info:
        await gemini_service.generate_multimodal(
            request, current_user=global_admin
        )
    assert exc_info.value.status_code == 403
    gemini_service.client.aio.models.generate_content.assert_not_called()


@pytest.mark.anyio
async def test_generate_multimodal_with_config(gemini_service):
    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from src.users.user_model import UserModel

    current_user = UserModel(id=1, email="user@test.com", name="User")
    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Describe the image.",
        model="gemini-3.5-flash",
        config={
            "temperature": 0.7,
            "max_output_tokens": 150,
            "system_instruction": "Be concise",
        },
    )

    gemini_service.client.aio.models.generate_content = AsyncMock()
    mock_response = MagicMock()
    mock_response.text = "Configured response"
    gemini_service.client.aio.models.generate_content.return_value = (
        mock_response
    )

    res = await gemini_service.generate_multimodal(
        request, current_user=current_user
    )

    assert res == "Configured response"
    gemini_service.client.aio.models.generate_content.assert_called_once()
    called_args, called_kwargs = (
        gemini_service.client.aio.models.generate_content.call_args
    )
    assert "config" in called_kwargs
    config_obj = called_kwargs["config"]
    assert config_obj.temperature == 0.7
    assert config_obj.max_output_tokens == 150
    assert config_obj.system_instruction == "Be concise"


# --- Additional adversarial and edge case tests ---

from src.multimodal.rewriters import (
    RANDOM_IMAGE_PROMPT_TEMPLATE,
    RANDOM_VIDEO_PROMPT_TEMPLATE,
    REWRITE_IMAGE_TEXT_PROMPT_TEMPLATE,
    REWRITE_VIDEO_TEXT_PROMPT_TEMPLATE,
)


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_invalid_target_type(gemini_service):
    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image-preview",
        workspace_id=1,
    )
    with pytest.raises(ValueError) as exc_info:
        await gemini_service.enhance_prompt_from_dto(dto, "INVALID_TARGET")
    assert "Invalid target_type" in str(exc_info.value)


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_gemini_i2i(gemini_service):
    dto = CreateImagenDto(
        prompt="change shirt to blue",
        generation_model="gemini-3.1-flash-image-preview",
        workspace_id=1,
        source_asset_ids=[123],
    )
    res = await gemini_service.enhance_prompt_from_dto(
        dto, PromptTargetEnum.IMAGE
    )
    assert "**Objective:** Perform a targeted edit" in res
    assert "change shirt to blue" in res


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_gemini_i2i_preserves_product_typography(
    gemini_service,
):
    from src.multimodal.gemini_service import (
        GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE,
    )

    dto = CreateImagenDto(
        prompt="Place this skincare bottle on a sunlit marble vanity",
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        workspace_id=1,
        source_asset_ids=[456],
    )
    res = await gemini_service.enhance_prompt_from_dto(
        dto, PromptTargetEnum.IMAGE
    )
    assert GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE in res
    assert "embedded text, product labels, logos" in res
    assert "product packaging, logos, and label text verbatim" in res
    assert "Place this skincare bottle on a sunlit marble vanity" in res
    gemini_service.client.models.generate_content.assert_not_called()


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_no_brand_guidelines(gemini_service):
    dto = CreateImagenDto(
        prompt="test prompt",
        generation_model="gemini-3.1-flash-image-preview",
        workspace_id=1,
        use_brand_guidelines=True,
    )
    gemini_service.brand_guideline_repo = AsyncMock()
    mock_response = MagicMock()
    mock_response.data = []
    gemini_service.brand_guideline_repo.query.return_value = mock_response

    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = (
            '{"prompt": "enhanced without brand guidelines"}'
        )
        res = await gemini_service.enhance_prompt_from_dto(
            dto, PromptTargetEnum.IMAGE
        )
        assert res == '{"prompt": "enhanced without brand guidelines"}'
        assert dto.prompt == "test prompt"


def test_get_response_schema_video(gemini_service):
    schema = gemini_service._get_response_schema(PromptTargetEnum.VIDEO)
    assert schema is not None


def test_get_response_schema_invalid_target(gemini_service):
    with pytest.raises(ValueError) as exc_info:
        gemini_service._get_response_schema("INVALID_TARGET")
    assert "No response schema defined for target" in str(exc_info.value)


def test_generate_structured_prompt_invalid_mime_type(gemini_service):
    res = gemini_service.generate_structured_prompt(
        original_prompt="test",
        target_type=PromptTargetEnum.IMAGE,
        prompt_template="enhance:",
        response_mime_type=MagicMock(value="invalid/mime"),
    )
    assert res == ""


def test_generate_structured_prompt_failure(gemini_service):
    gemini_service.client.models.generate_content.side_effect = Exception(
        "API error"
    )
    with pytest.raises(Exception) as exc_info:
        gemini_service.generate_structured_prompt(
            original_prompt="test",
            target_type=PromptTargetEnum.IMAGE,
            prompt_template="enhance:",
        )
    assert "API error" in str(exc_info.value)


def test_generate_random_or_rewrite_prompt_with_original_prompt_image(
    gemini_service,
):
    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = "rewritten image prompt"
        res = gemini_service.generate_random_or_rewrite_prompt(
            PromptTargetEnum.IMAGE, original_prompt="rewrite this image prompt"
        )
        assert res == "rewritten image prompt"
        mock_gen.assert_called_once_with(
            original_prompt="rewrite this image prompt",
            target_type=PromptTargetEnum.IMAGE,
            prompt_template=REWRITE_IMAGE_TEXT_PROMPT_TEMPLATE,
            response_mime_type=ResponseMimeTypeEnum.TEXT,
        )


def test_generate_random_or_rewrite_prompt_with_original_prompt_video(
    gemini_service,
):
    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = "rewritten video prompt"
        res = gemini_service.generate_random_or_rewrite_prompt(
            PromptTargetEnum.VIDEO, original_prompt="rewrite this video prompt"
        )
        assert res == "rewritten video prompt"
        mock_gen.assert_called_once_with(
            original_prompt="rewrite this video prompt",
            target_type=PromptTargetEnum.VIDEO,
            prompt_template=REWRITE_VIDEO_TEXT_PROMPT_TEMPLATE,
            response_mime_type=ResponseMimeTypeEnum.TEXT,
        )


def test_generate_random_or_rewrite_prompt_failure(gemini_service):
    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.side_effect = Exception("Rewriter error")
        with pytest.raises(Exception) as exc_info:
            gemini_service.generate_random_or_rewrite_prompt(
                PromptTargetEnum.IMAGE
            )
        assert "Rewriter error" in str(exc_info.value)


def test_generate_title_and_summary_success(gemini_service):
    mock_response = MagicMock()
    mock_response.text = (
        '{"title": "Conversation Title", "summary": "Conversation Summary"}'
    )
    gemini_service.client.models.generate_content.return_value = mock_response

    res = gemini_service.generate_title_and_summary(
        "Hello conversation starter"
    )
    assert res == {
        "title": "Conversation Title",
        "summary": "Conversation Summary",
    }
    gemini_service.client.models.generate_content.assert_called_once()


def test_generate_title_and_summary_failure(gemini_service):
    gemini_service.client.models.generate_content.side_effect = Exception(
        "Gemini failure"
    )
    with pytest.raises(Exception) as exc_info:
        gemini_service.generate_title_and_summary("Hello conversation starter")
    assert "Gemini failure" in str(exc_info.value)


def test_generate_media_metadata_success_no_uri(gemini_service):
    mock_response = MagicMock()
    mock_response.text = '{"items": [{"title": "Media Title", "description": "Media Description"}]}'
    gemini_service.client.models.generate_content.return_value = mock_response

    res = gemini_service.generate_media_metadata(
        prompt="Describe this asset",
        media_uris=None,
        model_name="gemini-3.5-flash",
    )
    assert res == {
        "titles": ["Media Title"],
        "descriptions": ["Media Description"],
    }
    gemini_service.client.models.generate_content.assert_called_once()
    called_kwargs = gemini_service.client.models.generate_content.call_args[1]
    assert called_kwargs["contents"] == [
        "Describe this asset\nGenerate a title and description for EACH of the 0 media items provided, in exact sequential order."
    ]


def test_generate_media_metadata_success_with_uri(gemini_service):
    mock_response = MagicMock()
    mock_response.text = '{"items": [{"title": "Media Title with URI", "description": "Media Description with URI"}]}'
    gemini_service.client.models.generate_content.return_value = mock_response

    with patch(
        "src.multimodal.gemini_service.types.Part.from_uri"
    ) as mock_from_uri:
        mock_part = MagicMock()
        mock_from_uri.return_value = mock_part

        res = gemini_service.generate_media_metadata(
            prompt="Describe this asset",
            media_uris="gs://bucket/image.png",
            model_name="gemini-3.5-flash",
        )
        assert res == {
            "titles": ["Media Title with URI"],
            "descriptions": ["Media Description with URI"],
        }
        mock_from_uri.assert_called_once_with(
            file_uri="gs://bucket/image.png", mime_type="image/png"
        )
        called_kwargs = gemini_service.client.models.generate_content.call_args[
            1
        ]
        assert called_kwargs["contents"] == [
            mock_part,
            "Describe this asset\nGenerate a title and description for EACH of the 1 media items provided, in exact sequential order.",
        ]


def test_generate_media_metadata_uri_exception(gemini_service):
    mock_response = MagicMock()
    mock_response.text = '{"items": [{"title": "Media Title Fallback", "description": "Media Description Fallback"}]}'
    gemini_service.client.models.generate_content.return_value = mock_response

    with patch(
        "src.multimodal.gemini_service.types.Part.from_uri"
    ) as mock_from_uri:
        mock_from_uri.side_effect = Exception("Invalid GCS path")

        res = gemini_service.generate_media_metadata(
            prompt="Describe this asset",
            media_uris="invalid_uri",
            model_name="gemini-3.5-flash",
        )
        assert res == {
            "titles": ["Media Title Fallback"],
            "descriptions": ["Media Description Fallback"],
        }
        mock_from_uri.assert_called_once_with(
            file_uri="invalid_uri", mime_type="image/png"
        )
        called_kwargs = gemini_service.client.models.generate_content.call_args[
            1
        ]
        assert called_kwargs["contents"] == [
            "Describe this asset\nGenerate a title and description for EACH of the 1 media items provided, in exact sequential order."
        ]


def test_generate_media_metadata_gemini_failure(gemini_service):
    gemini_service.client.models.generate_content.side_effect = Exception(
        "API error"
    )
    with pytest.raises(Exception) as exc_info:
        gemini_service.generate_media_metadata(
            prompt="Describe this asset",
            media_uris=None,
            model_name="gemini-3.5-flash",
        )
    assert "API error" in str(exc_info.value)


def test_aggregate_brand_info_gemini_failure(gemini_service):
    partial = [
        {
            "colorPalette": ["#000"],
            "toneOfVoiceSummary": "cool",
            "name": "Brand X",
        },
        {
            "colorPalette": ["#FFF"],
            "visualStyleSummary": "sleek",
            "name": "Brand Y",
        },
    ]
    gemini_service.client.models.generate_content.side_effect = Exception(
        "Consolidation failed"
    )

    res = gemini_service.aggregate_brand_info(partial)
    assert res is None


@pytest.mark.anyio
async def test_generate_multimodal_http_exception_propagation(gemini_service):
    from src.multimodal.dto.multimodal_generation_request_dto import (
        MultimodalGenerationRequestDto,
    )
    from fastapi import HTTPException
    from src.users.user_model import UserModel

    current_user = UserModel(id=1, email="user@test.com", name="User")
    request = MultimodalGenerationRequestDto(
        workspace_id=1,
        prompt="Describe the image.",
        model="gemini-3.5-flash",
    )

    gemini_service.client.aio.models.generate_content = AsyncMock()
    gemini_service.client.aio.models.generate_content.side_effect = (
        HTTPException(status_code=400, detail="Propagated bad request")
    )

    with pytest.raises(HTTPException) as exc_info:
        await gemini_service.generate_multimodal(
            request, current_user=current_user
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Propagated bad request"


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_video_omni_flash_portrait(
    gemini_service,
):
    from src.videos.dto.create_veo_dto import CreateVeoDto
    from src.common.base_dto import GenerationModelEnum, AspectRatioEnum

    dto = CreateVeoDto(
        prompt="A fashionable model in the city",
        generation_model=GenerationModelEnum.GEMINI_OMNI_FLASH_PREVIEW,
        aspect_ratio=AspectRatioEnum.RATIO_9_16,
        resolution="1K",
        workspace_id=1,
    )

    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = '{"metadata": {"target_model": "gemini-omni-flash-preview"}, "visual_style": {"resolution_and_format": "720p, 9:16 portrait vertical format"}}'

        res = await gemini_service.enhance_prompt_from_dto(
            dto, PromptTargetEnum.VIDEO
        )
        assert res is not None
        mock_gen.assert_called_once()
        call_args = mock_gen.call_args[1]
        assert (
            "9:16 (Portrait / Vertical format)" in call_args["original_prompt"]
        )
        assert "gemini-omni-flash-preview" in call_args["original_prompt"]


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_video_omni_flash_landscape(
    gemini_service,
):
    from src.videos.dto.create_veo_dto import CreateVeoDto
    from src.common.base_dto import GenerationModelEnum, AspectRatioEnum

    dto = CreateVeoDto(
        prompt="A car driving along the coast",
        generation_model=GenerationModelEnum.GEMINI_OMNI_FLASH_PREVIEW,
        aspect_ratio=AspectRatioEnum.RATIO_16_9,
        resolution="1K",
        workspace_id=1,
    )

    with patch.object(gemini_service, "generate_structured_prompt") as mock_gen:
        mock_gen.return_value = '{"metadata": {"target_model": "gemini-omni-flash-preview"}, "visual_style": {"resolution_and_format": "720p, 16:9 widescreen"}}'

        res = await gemini_service.enhance_prompt_from_dto(
            dto, PromptTargetEnum.VIDEO
        )
        assert res is not None
        mock_gen.assert_called_once()
        call_args = mock_gen.call_args[1]
        assert (
            "16:9 (Landscape / Widescreen format)"
            in call_args["original_prompt"]
        )
        assert "gemini-omni-flash-preview" in call_args["original_prompt"]


# --- L1 retry predicate ----------------------------------


def _genai_error(code: int, message: str, status: str) -> errors.APIError:
    error_class = errors.ClientError if code < 500 else errors.ServerError
    return error_class(
        code, {"error": {"code": code, "message": message, "status": status}}
    )


def _call_generate_text(service: GeminiService) -> str:
    return service.generate_text("Hello")


def _call_generate_structured_prompt(service: GeminiService) -> str:
    return service.generate_structured_prompt(
        original_prompt="test",
        target_type=PromptTargetEnum.IMAGE,
        prompt_template="enhance:",
        response_mime_type=ResponseMimeTypeEnum.TEXT,
    )


L1_METHODS = [
    pytest.param("generate_text", _call_generate_text, id="generate_text"),
    pytest.param(
        "generate_structured_prompt",
        _call_generate_structured_prompt,
        id="generate_structured_prompt",
    ),
]
RETRIED_ERRORS = [
    pytest.param(
        _genai_error(429, "Resource exhausted", "RESOURCE_EXHAUSTED"), id="429"
    ),
    pytest.param(
        _genai_error(
            503, "The service is currently unavailable.", "UNAVAILABLE"
        ),
        id="503",
    ),
    pytest.param(httpx.ConnectError("connection refused"), id="network"),
]
NOT_RETRIED_ERRORS = [
    pytest.param(
        _genai_error(
            400,
            "The prompt was blocked due to safety reasons",
            "INVALID_ARGUMENT",
        ),
        id="safety-block",
    ),
    pytest.param(
        _genai_error(400, "Invalid argument", "INVALID_ARGUMENT"), id="400"
    ),
    pytest.param(_genai_error(500, "Internal error", "INTERNAL"), id="500"),
]


@pytest.mark.parametrize("error", RETRIED_ERRORS)
@pytest.mark.parametrize(("method_name", "invoke"), L1_METHODS)
def test_l1_retries_quota_unavailable_and_network_errors(
    gemini_service, method_name, invoke, error
):
    generate_content = gemini_service.client.models.generate_content
    generate_content.side_effect = [error, MagicMock(text="ok")]

    with patch.object(
        getattr(GeminiService, method_name).retry, "sleep"
    ) as sleep:
        assert invoke(gemini_service) == "ok"

    assert generate_content.call_count == 2
    sleep.assert_called_once()


@pytest.mark.parametrize("error", NOT_RETRIED_ERRORS)
@pytest.mark.parametrize(("method_name", "invoke"), L1_METHODS)
def test_l1_does_not_retry_safety_blocks_or_other_errors(
    gemini_service, method_name, invoke, error
):
    generate_content = gemini_service.client.models.generate_content
    generate_content.side_effect = error

    with patch.object(
        getattr(GeminiService, method_name).retry, "sleep"
    ) as sleep:
        with pytest.raises(type(error)):
            invoke(gemini_service)

    assert generate_content.call_count == 1
    sleep.assert_not_called()


@pytest.mark.parametrize(("method_name", "invoke"), L1_METHODS)
def test_l1_gives_up_after_three_attempts(gemini_service, method_name, invoke):
    generate_content = gemini_service.client.models.generate_content
    generate_content.side_effect = _genai_error(
        429, "Resource exhausted", "RESOURCE_EXHAUSTED"
    )

    with patch.object(
        getattr(GeminiService, method_name).retry, "sleep"
    ) as sleep:
        with pytest.raises(errors.ClientError):
            invoke(gemini_service)

    assert generate_content.call_count == 3
    assert sleep.call_count == 2


def test_generate_random_and_rewrite_audio_prompt(gemini_service):
    mock_resp = MagicMock(
        text="Warm lo-fi hip-hop beat at 82 BPM with Rhodes piano."
    )
    gemini_service.client.models.generate_content.return_value = mock_resp

    assert (
        gemini_service.generate_random_or_rewrite_prompt(PromptTargetEnum.AUDIO)
        == mock_resp.text
    )
    assert (
        gemini_service.generate_random_or_rewrite_prompt(
            PromptTargetEnum.AUDIO, original_prompt="lofi"
        )
        == mock_resp.text
    )
    assert gemini_service.client.models.generate_content.call_count == 2


def test_audio_target_uses_audio_rewriter_model(gemini_service):
    gemini_service.rewriter_model = "default-model"
    gemini_service.audio_rewriter_model = "audio-model"
    gemini_service.client.models.generate_content.return_value = MagicMock(
        text="ok"
    )

    gemini_service.generate_random_or_rewrite_prompt(PromptTargetEnum.AUDIO)
    assert (
        gemini_service.client.models.generate_content.call_args.kwargs["model"]
        == "audio-model"
    )

    gemini_service.generate_random_or_rewrite_prompt(PromptTargetEnum.IMAGE)
    assert (
        gemini_service.client.models.generate_content.call_args.kwargs["model"]
        == "default-model"
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    (
        "dto_kwargs",
        "use_part",
        "ref_ctx",
        "expected_substrings",
        "forbidden_substrings",
    ),
    [
        (
            {
                "prompt": "jazz",
                "model": GenerationModelEnum.LYRIA_3_CLIP_PREVIEW,
                "enhance_prompt": True,
            },
            False,
            None,
            ["jazz"],
            [],
        ),
        (
            {
                "prompt": "Sing about neon city rain",
                "negative_prompt": "harsh distortion",
                "model": GenerationModelEnum.LYRIA_3_PRO_PREVIEW,
                "enhance_prompt": True,
            },
            True,
            None,
            ["Elements to avoid: harsh distortion"],
            [],
        ),
        (
            {
                "prompt": (
                    "Build into an anthemic chorus with electric guitar"
                    " harmonies"
                ),
                "negative_prompt": "muddy bass",
                "model": GenerationModelEnum.LYRIA_3_PRO_PREVIEW,
                "enhance_prompt": False,
            },
            True,
            {
                "uri": "gs://bucket/prior.mp3",
                "mime_type": "audio/mpeg",
                "prior_prompt": "Warm indie rock verse at 112 BPM",
                "structure": {"bpm": 112, "key": "G major"},
                "lyrics": "[Verse 1]\nChasing horizons at dawn",
            },
            [
                ITERATE_AUDIO_TEXT_PROMPT_TEMPLATE.strip(),
                "Warm indie rock verse at 112 BPM",
                '"bpm": 112',
                "[Verse 1]\nChasing horizons at dawn",
                "Build into an anthemic chorus with electric guitar harmonies",
                "Elements to avoid: muddy bass",
                "Target model format: Lyria 3 Pro",
                "[m:ss - m:ss]",
            ],
            ["Lyria 2 (instrumental only"],
        ),
        (
            {
                "prompt": "Add warm cello counterpoint",
                "model": GenerationModelEnum.LYRIA_002,
            },
            True,
            {
                "uri": "gs://bucket/prior.wav",
                "mime_type": "audio/wav",
                "raw_text": "Gentle acoustic motif in D major",
            },
            [
                "Target model constraint: Lyria 2 (instrumental only",
                "do NOT include vocals, a Lyrics: block",
                "Reference track notes:\nGentle acoustic motif in D major",
            ],
            [],
        ),
        (
            {
                "prompt": "Add muted trumpet solo over the Rhodes",
                "model": GenerationModelEnum.LYRIA_3_CLIP_PREVIEW,
            },
            True,
            {
                "uri": "gs://bucket/step2.mp3",
                "mime_type": "audio/mpeg",
                "prior_prompt": "120 BPM Bb Major drumless Rhodes jazz solo",
                "iteration_steps": [
                    "Jazz solo on keys",
                    "Remove all the drums",
                ],
                "musical_profile": {
                    "bpm": 120,
                    "key_signature": "Bb Major",
                    "time_signature": "4/4",
                    "instrumentation": ["Fender Rhodes", "upright bass"],
                },
            },
            [
                "Target model format: Lyria 3 Clip (~30-second clip — anchor "
                "the [m:ss - m:ss] section timeline within 0:00 to 0:30).",
                "Cumulative iteration history",
                "1. Jazz solo on keys",
                "2. Remove all the drums",
                "Reference track acoustic / musical profile",
                '"bpm": 120',
                '"key_signature": "Bb Major"',
                "Add muted trumpet solo over the Rhodes",
            ],
            [],
        ),
    ],
)
async def test_enhance_prompt_from_audio_dto_variants(
    gemini_service,
    dto_kwargs,
    use_part,
    ref_ctx,
    expected_substrings,
    forbidden_substrings,
):
    assert (
        "unless the user explicitly asks for vocals"
        not in REWRITE_AUDIO_TEXT_PROMPT_TEMPLATE
    )
    assert "Lyrics:" in ITERATE_AUDIO_TEXT_PROMPT_TEMPLATE
    assert "Female Alto" in ITERATE_AUDIO_TEXT_PROMPT_TEMPLATE

    dto = CreateAudioDto(workspace_id=1, **dto_kwargs)
    part = MagicMock(name="media_part")
    mock_resp = MagicMock(text="Enhanced audio prompt.")
    gemini_service.client.models.generate_content.return_value = mock_resp

    res = await gemini_service.enhance_prompt_from_dto(
        dto,
        PromptTargetEnum.AUDIO,
        extra_parts=[part] if use_part else None,
        reference_audio_context=ref_ctx,
    )

    assert res == mock_resp.text
    contents = gemini_service.client.models.generate_content.call_args.kwargs[
        "contents"
    ]
    if use_part:
        assert contents[0] is part
        prompt_body = contents[1]
    else:
        prompt_body = contents
    for expected in expected_substrings:
        assert expected in prompt_body
    for forbidden in forbidden_substrings:
        assert forbidden not in prompt_body


def test_generate_media_metadata_with_audio_profile_compacts_and_infers_audio_mimes(
    gemini_service,
):
    gemini_service.client.models.generate_content.return_value = MagicMock(
        text=(
            '{"items": ['
            '{"title": "Take 1", "description": "Warm jazz keys", "musicalProfile": '
            '{"bpm": 124, "keySignature": "F# minor", "timeSignature": "4/4", '
            '"instrumentation": ["Rhodes", "  ", "upright bass"], "vocalProfile": "  "}},'
            '{"title": "Take 2", "description": "Ambient pad", "musicalProfile": "invalid"}'
            "]}"
        )
    )

    with patch(
        "src.multimodal.gemini_service.types.Part.from_uri",
        side_effect=[MagicMock(), MagicMock(), MagicMock()],
    ) as mock_from_uri:
        res = gemini_service.generate_media_metadata(
            prompt="Jazz keys",
            media_uris=[
                "gs://bucket/take1.wav",
                "gs://bucket/take2.ogg",
                "gs://bucket/take3.webm",
            ],
            model_name="gemini-3.5-flash",
            include_audio_profile=True,
        )

    assert [c.kwargs for c in mock_from_uri.call_args_list] == [
        {"file_uri": "gs://bucket/take1.wav", "mime_type": "audio/wav"},
        {"file_uri": "gs://bucket/take2.ogg", "mime_type": "audio/ogg"},
        {"file_uri": "gs://bucket/take3.webm", "mime_type": "audio/webm"},
    ]
    assert res == {
        "titles": ["Take 1", "Take 2"],
        "descriptions": ["Warm jazz keys", "Ambient pad"],
        "musical_profiles": [
            {
                "bpm": 124,
                "key_signature": "F# minor",
                "time_signature": "4/4",
                "instrumentation": ["Rhodes", "upright bass"],
            },
            None,
        ],
    }


@pytest.mark.anyio
async def test_apply_brand_guidelines_structured_image_and_imagen_negative_merge(
    gemini_service,
):
    from src.brand_guidelines.schema.brand_guideline_model import (
        BrandGuidelineModel,
    )
    from src.images.dto.create_imagen_dto import CreateImagenDto

    kit = BrandGuidelineModel(
        id=1,
        name="Structured Kit",
        workspace_id=5,
        color_palette=[
            "#1a73e8",
            "#fff",
            "not-a-color",
            "#1A73E8",
            "#112233",
            "#223344",
            "#334455",
            "#445566",
            "#556677",
            "#667788",
            "#778899",
            "#8899AA",
            "#99AABB",
        ],
        brand_donts=["Neon Colors", "blurry", "cluttered background"],
        image_guidance="Crisp minimalist studio photography with soft key light.",
        video_guidance="Smooth slow gimbal push-in.",
        visual_style_summary="Legacy long visual summary that should be skipped",
        tone_of_voice_summary="Legacy tone summary",
    )
    gemini_service.brand_guideline_repo = AsyncMock()
    gemini_service.brand_guideline_repo.query.return_value = MagicMock(
        data=[kit]
    )

    # Non-Gemini image model (via model_construct) uses negative_prompt without **Avoid:**.
    imagen_dto = CreateImagenDto.model_construct(
        prompt="Ceramic coffee mug on oak table",
        generation_model=GenerationModelEnum.IMAGEN_4_001,
        workspace_id=5,
        context_workspace_id=None,
        use_brand_guidelines=True,
        brand_guideline_id=None,
        apply_brand_style_on_edit=False,
        negative_prompt="blurry, text overlay",
        source_asset_ids=None,
        source_media_items=None,
        reference_video=None,
        external_url=None,
    )
    ctx = await gemini_service.apply_brand_guidelines(
        imagen_dto, target_type=PromptTargetEnum.IMAGE
    )
    assert (
        "**Brand Colors:** #1A73E8, #FFFFFF, #112233, #223344, #334455, "
        "#445566, #556677, #667788, #778899, #8899AA" in ctx.prompt
    )
    assert "#99AABB" not in ctx.prompt
    assert (
        "**Image Style:** Crisp minimalist studio photography with soft key light."
        in ctx.prompt
    )
    assert "Legacy long visual summary" not in ctx.prompt
    # Non-Gemini model uses negative_prompt instead of positive **Avoid:** block.
    assert "**Avoid:**" not in ctx.prompt
    assert ctx.negative_prompt == (
        "blurry, text overlay, Neon Colors, cluttered background"
    )

    # Gemini image model receives **Avoid:** in positive prompt as well.
    gemini_dto = CreateImagenDto(
        prompt="Ceramic coffee mug on oak table",
        generation_model="gemini-3.1-flash-image",
        workspace_id=5,
        use_brand_guidelines=True,
    )
    gemini_ctx = await gemini_service.apply_brand_guidelines(
        gemini_dto, target_type=PromptTargetEnum.IMAGE
    )
    assert (
        "**Avoid:** Neon Colors, blurry, cluttered background"
        in gemini_ctx.prompt
    )


@pytest.mark.anyio
async def test_apply_brand_guidelines_video_veo_and_omni_and_legacy_fallback(
    gemini_service,
):
    from src.brand_guidelines.schema.brand_guideline_model import (
        BrandGuidelineModel,
    )
    from src.videos.dto.create_veo_dto import CreateVeoDto

    # 1. Structured kit with video_guidance on Veo vs Gemini Omni
    structured = BrandGuidelineModel(
        id=2,
        name="Video Kit",
        workspace_id=5,
        color_palette=["#0044CC"],
        brand_donts=["shaky handheld", "stock watermark"],
        video_guidance="Slow 24fps dolly motion with warm film grain.",
        visual_style_summary="Legacy visual",
        tone_of_voice_summary="Legacy tone",
    )
    gemini_service.brand_guideline_repo = AsyncMock()
    gemini_service.brand_guideline_repo.query.return_value = MagicMock(
        data=[structured]
    )

    veo_dto = CreateVeoDto(
        prompt="Sunrise over mountain cabin",
        generation_model="veo-3.1-generate-001",
        workspace_id=5,
        use_brand_guidelines=True,
        negative_prompt="grainy",
    )
    veo_ctx = await gemini_service.apply_brand_guidelines(
        veo_dto, target_type=PromptTargetEnum.VIDEO
    )
    assert "**Brand Colors:** #0044CC" in veo_ctx.prompt
    assert (
        "**Video Style:** Slow 24fps dolly motion with warm film grain."
        in veo_ctx.prompt
    )
    assert "**Avoid:**" not in veo_ctx.prompt
    assert veo_ctx.negative_prompt == "grainy, shaky handheld, stock watermark"

    omni_dto = CreateVeoDto(
        prompt="Sunrise over mountain cabin",
        generation_model="gemini-omni-1.2-flash",
        workspace_id=5,
        use_brand_guidelines=True,
    )
    omni_ctx = await gemini_service.apply_brand_guidelines(
        omni_dto, target_type=PromptTargetEnum.VIDEO
    )
    assert "**Avoid:** shaky handheld, stock watermark" in omni_ctx.prompt

    # 2. Legacy kit (no per-medium guidance): VIDEO uses visual + tone,
    # IMAGE uses trimmed visual only (or tone only when visual is empty).
    long_visual = (
        "Clean natural lighting with warm oak textures. " * 60
    ).strip()
    legacy = BrandGuidelineModel(
        id=3,
        name="Legacy Kit",
        workspace_id=5,
        visual_style_summary=long_visual,
        tone_of_voice_summary="Confident modern editorial tone.",
    )
    gemini_service.brand_guideline_repo.query.return_value = MagicMock(
        data=[legacy]
    )

    veo_legacy_ctx = await gemini_service.apply_brand_guidelines(
        veo_dto, target_type=PromptTargetEnum.VIDEO
    )
    assert "**Visual Style:**" in veo_legacy_ctx.prompt
    assert (
        "**Tone of Voice:** Confident modern editorial tone."
        in veo_legacy_ctx.prompt
    )
    assert len(veo_legacy_ctx.prompt) < 1800

    # Tone-only legacy kit on IMAGE falls back to tone_of_voice_summary.
    from src.images.dto.create_imagen_dto import CreateImagenDto

    tone_only = BrandGuidelineModel(
        id=4,
        name="Tone Only Kit",
        workspace_id=5,
        visual_style_summary=None,
        tone_of_voice_summary="Playful vibrant energy.",
    )
    gemini_service.brand_guideline_repo.query.return_value = MagicMock(
        data=[tone_only]
    )
    img_dto = CreateImagenDto(
        prompt="Sneaker close-up",
        generation_model="gemini-3.1-flash-image",
        workspace_id=5,
        use_brand_guidelines=True,
    )
    tone_ctx = await gemini_service.apply_brand_guidelines(
        img_dto, target_type=PromptTargetEnum.IMAGE
    )
    assert "**Tone of Voice:** Playful vibrant energy." in tone_ctx.prompt


@pytest.mark.anyio
async def test_gemini_i2i_brand_guidelines_default_skip_and_opt_in_edit_framing(
    gemini_service,
):
    from src.brand_guidelines.schema.brand_guideline_model import (
        BrandGuidelineModel,
    )
    from src.images.dto.create_imagen_dto import CreateImagenDto

    kit = BrandGuidelineModel(
        id=5,
        name="Editorial Kit",
        workspace_id=7,
        color_palette=["#0F4C81"],
        brand_donts=["harsh flash"],
        image_guidance="Soft editorial daylight and matte neutral backdrops.",
    )
    gemini_service.brand_guideline_repo = AsyncMock()
    gemini_service.brand_guideline_repo.query.return_value = MagicMock(
        data=[kit]
    )

    # Default (apply_brand_style_on_edit=False): Gemini i2i skips brand injection
    skip_dto = CreateImagenDto(
        prompt="Change the jacket to navy blue",
        generation_model="gemini-3.1-flash-image",
        workspace_id=7,
        use_brand_guidelines=True,
        source_asset_ids=[101],
        apply_brand_style_on_edit=False,
    )
    skip_ctx = await gemini_service.apply_brand_guidelines(
        skip_dto, target_type=PromptTargetEnum.IMAGE
    )
    assert skip_ctx.prompt == "Change the jacket to navy blue"
    gemini_service.brand_guideline_repo.query.assert_not_called()

    # Opt-in (apply_brand_style_on_edit=True): direct prompt gets edit-safe framing
    optin_dto = CreateImagenDto(
        prompt="Place the bottle on a marble countertop",
        generation_model="gemini-3.1-flash-image",
        workspace_id=7,
        use_brand_guidelines=True,
        source_asset_ids=[101],
        apply_brand_style_on_edit=True,
    )
    optin_ctx = await gemini_service.apply_brand_guidelines(
        optin_dto, target_type=PromptTargetEnum.IMAGE
    )
    assert "Preserve the exact subject and identity" in optin_ctx.prompt
    assert "**Brand Colors:** #0F4C81" in optin_ctx.prompt
    assert (
        "**Image Style:** Soft editorial daylight and matte neutral backdrops."
        in optin_ctx.prompt
    )
    assert "**Avoid:** harsh flash" in optin_ctx.prompt
    assert optin_ctx.prompt.endswith("Place the bottle on a marble countertop")

    # Opt-in with enhance_prompt_from_dto bypasses JSON scene rewriter and
    # returns the edit-safe brand-framed prompt directly.
    with patch.object(
        gemini_service,
        "generate_structured_prompt",
        return_value='{"prompt": "rewritten"}',
    ) as mock_gen:
        rewritten = await gemini_service.enhance_prompt_from_dto(
            optin_dto, PromptTargetEnum.IMAGE
        )
    mock_gen.assert_not_called()
    assert "Preserve the exact subject and identity" in rewritten
    assert "**Brand Colors:** #0F4C81" in rewritten
    assert "**Avoid:** harsh flash" in rewritten
    assert rewritten.endswith("Place the bottle on a marble countertop")

    # When opt-in edit lookup yields nothing usable (missing kit OR a kit with
    # only non-image directives like audio_guidance), enhance_prompt_from_dto
    # falls through to the standard targeted-edit safety framing rather than
    # sending the user's edit prompt bare.
    for repo_items in (
        [],
        [
            BrandGuidelineModel(
                id=8,
                name="Audio Only Kit",
                workspace_id=7,
                color_palette=[],
                brand_donts=[],
                audio_guidance="Warm acoustic guitar at 105 BPM.",
            )
        ],
    ):
        gemini_service.brand_guideline_repo.query.return_value = MagicMock(
            data=repo_items
        )
        fallback_dto = CreateImagenDto(
            prompt="Place the bottle on a marble countertop",
            generation_model="gemini-3.1-flash-image",
            workspace_id=7,
            use_brand_guidelines=True,
            source_asset_ids=[101],
            apply_brand_style_on_edit=True,
        )
        with patch.object(
            gemini_service,
            "generate_structured_prompt",
        ) as mock_gen_fallback:
            fallback_res = await gemini_service.enhance_prompt_from_dto(
                fallback_dto, PromptTargetEnum.IMAGE
            )
        mock_gen_fallback.assert_not_called()
        assert (
            "**Objective:** Perform a targeted edit on the source image"
            in fallback_res
        )
        assert (
            "**User's Request:** Place the bottle on a marble countertop"
            in fallback_res
        )


@pytest.mark.anyio
async def test_enhance_prompt_from_dto_merges_brand_donts_into_negative_prompt(
    gemini_service,
):
    from src.brand_guidelines.schema.brand_guideline_model import (
        BrandGuidelineModel,
    )
    from src.images.dto.create_imagen_dto import CreateImagenDto

    kit = BrandGuidelineModel(
        id=6,
        name="Guardrail Kit",
        workspace_id=7,
        brand_donts=["low resolution", "cartoonish"],
        image_guidance="Photorealistic studio product photography.",
    )
    gemini_service.brand_guideline_repo = AsyncMock()
    gemini_service.brand_guideline_repo.query.return_value = MagicMock(
        data=[kit]
    )

    dto = CreateImagenDto(
        prompt="Watch on velvet cushion",
        generation_model="gemini-3.1-flash-image",
        workspace_id=7,
        use_brand_guidelines=True,
        negative_prompt="watermark",
    )
    with patch.object(
        gemini_service,
        "generate_structured_prompt",
        return_value='{"prompt": "enhanced watch"}',
    ) as mock_gen:
        await gemini_service.enhance_prompt_from_dto(
            dto, PromptTargetEnum.IMAGE
        )

    assert dto.negative_prompt == "watermark, low resolution, cartoonish"
    assert "**Avoid:** low resolution, cartoonish" in (
        mock_gen.call_args.kwargs["original_prompt"]
    )


def test_merge_negative_prompt_caps_length_preserving_user_terms():
    from src.multimodal.gemini_service import _merge_negative_prompt

    user_neg = "custom blur, distorted hands"
    long_donts = [f"forbidden aesthetic rule number {i:03d}" for i in range(60)]
    merged = _merge_negative_prompt(user_neg, long_donts)
    assert merged.startswith("custom blur, distorted hands")
    assert len(merged) <= 1000


def test_extract_and_aggregate_brand_info_structured_payload(gemini_service):
    from src.multimodal.gemini_service import ExtractedBrandPayload

    mock_extract_resp = MagicMock()
    mock_extract_resp.text = (
        '{"colorPalette": ["#abc", "#ABCDEF", "bad"], '
        '"brandDonts": ["Neon", "neon", "  clutter  "], '
        '"toneOfVoiceSummary": "Bold and warm.", '
        '"visualStyleSummary": "Minimalist natural light.", '
        '"imageGuidance": "Editorial studio stills.", '
        '"videoGuidance": "Smooth 24fps dolly.", '
        '"audioGuidance": "Warm acoustic bed.", '
        '"copyGuidance": "Short active verbs."}'
    )
    gemini_service.client.models.generate_content.return_value = (
        mock_extract_resp
    )

    extracted = gemini_service.extract_brand_info_from_pdf("gs://bucket/b.pdf")
    config = gemini_service.client.models.generate_content.call_args.kwargs[
        "config"
    ]
    assert config.response_schema is ExtractedBrandPayload
    assert extracted["colorPalette"] == ["#abc", "#ABCDEF", "bad"]

    # Single-chunk aggregate normalizes colors and deduplicates brand_donts
    single = gemini_service.aggregate_brand_info([extracted])
    assert single is not None
    assert single.color_palette == ["#AABBCC", "#ABCDEF"]
    assert single.brand_donts == ["Neon", "clutter"]
    assert single.image_guidance == "Editorial studio stills."
    assert single.video_guidance == "Smooth 24fps dolly."
    assert single.audio_guidance == "Warm acoustic bed."
    assert single.copy_guidance == "Short active verbs."

    # Multi-chunk aggregate calls Gemini with ExtractedBrandPayload, normalizes,
    # and filters out hallucinated colors not present in the source chunks.
    chunk_a = {**extracted, "colorPalette": ["#00f"]}
    chunk_b = {**extracted, "colorPalette": ["#123456"]}
    mock_agg_resp = MagicMock()
    mock_agg_resp.text = (
        '{"colorPalette": ["#00f", "#0000FF", "#123456", "#DEADBE"], '
        '"brandDonts": ["Flashy neon", "flashy neon", "Stock icons"], '
        '"toneOfVoiceSummary": "Merged tone.", '
        '"visualStyleSummary": "Merged visual.", '
        '"imageGuidance": "Merged image guidance.", '
        '"videoGuidance": "Merged video guidance.", '
        '"audioGuidance": "Merged audio guidance.", '
        '"copyGuidance": "Merged copy guidance."}'
    )
    gemini_service.client.models.generate_content.return_value = mock_agg_resp

    merged = gemini_service.aggregate_brand_info([chunk_a, chunk_b])
    assert merged is not None
    assert merged.color_palette == ["#0000FF", "#123456"]
    assert merged.brand_donts == ["Flashy neon", "Stock icons"]
    assert merged.image_guidance == "Merged image guidance."
    assert merged.video_guidance == "Merged video guidance."
    assert merged.audio_guidance == "Merged audio guidance."
    assert merged.copy_guidance == "Merged copy guidance."


def test_build_copy_system_instruction_and_tts_direction():
    """Copy and TTS helpers prefer per-medium guidance, fall back to tone, and include donts."""
    from src.brand_guidelines.schema.brand_guideline_model import (
        BrandGuidelineModel,
    )
    from src.common.schema.media_item_model import JobStatusEnum

    full_kit = BrandGuidelineModel(
        id=1,
        workspace_id=10,
        name="Acme",
        status=JobStatusEnum.COMPLETED,
        color_palette=["#112233"],
        copy_guidance="Write crisp active-voice headlines under 12 words.",
        audio_guidance="Warm acoustic bed at 104 BPM; friendly Alto narrator.",
        tone_of_voice_summary="Legacy tone summary.",
        brand_donts=["slang", "harsh distortion"],
    )
    copy_sys = GeminiService.build_copy_system_instruction(full_kit)
    assert copy_sys is not None
    assert "**Copy Guidelines:** Write crisp active-voice headlines" in copy_sys
    assert "Legacy tone summary." not in copy_sys
    assert "**Avoid:** slang, harsh distortion" in copy_sys
    assert "#112233" not in copy_sys

    tts_dir = GeminiService.build_tts_brand_direction(full_kit)
    assert tts_dir is not None
    assert "Sonic & Vocal Style: Warm acoustic bed" in tts_dir
    assert "Avoid: slang, harsh distortion" in tts_dir
    assert "#112233" not in tts_dir

    fallback_kit = BrandGuidelineModel(
        id=2,
        workspace_id=10,
        name="Legacy",
        status=JobStatusEnum.COMPLETED,
        tone_of_voice_summary="Calm, trustworthy Nordic minimalism.",
        brand_donts=[],
    )
    copy_fallback = GeminiService.build_copy_system_instruction(fallback_kit)
    assert copy_fallback is not None
    assert (
        "**Tone of Voice:** Calm, trustworthy Nordic minimalism."
        in copy_fallback
    )
    tts_fallback = GeminiService.build_tts_brand_direction(fallback_kit)
    assert tts_fallback is not None
    assert "Tone of Voice: Calm, trustworthy Nordic minimalism." in tts_fallback

    empty_kit = BrandGuidelineModel(
        id=3,
        workspace_id=10,
        name="Visual Only",
        status=JobStatusEnum.COMPLETED,
        visual_style_summary="Bright daylight studio.",
        color_palette=["#0058A3"],
    )
    assert GeminiService.build_copy_system_instruction(empty_kit) is None
    assert GeminiService.build_tts_brand_direction(empty_kit) is None


@pytest.mark.anyio
async def test_audio_brand_guidelines_apply_and_rewrite_without_hex_colors(
    gemini_service,
):
    """Audio brand context uses audio_guidance/tone + negative merge, omits hex colors, and works on rewrite/iterate."""
    from src.brand_guidelines.schema.brand_guideline_model import (
        BrandGuidelineModel,
    )
    from src.common.schema.media_item_model import JobStatusEnum

    kit = BrandGuidelineModel(
        id=55,
        workspace_id=30,
        name="Sonic Brand",
        status=JobStatusEnum.COMPLETED,
        color_palette=["#0058A3", "#FFDA1A"],
        audio_guidance="Uplifting indie folk guitar at 112 BPM with warm analog mix.",
        brand_donts=["heavy metal", "dubstep wobble"],
    )
    gemini_service.brand_guideline_repo = MagicMock()
    gemini_service.brand_guideline_repo.get_by_id = AsyncMock(return_value=kit)

    dto = CreateAudioDto(
        workspace_id=11,
        context_workspace_id=30,
        model=GenerationModelEnum.LYRIA_3_CLIP_PREVIEW,
        prompt="Morning kitchen montage underscore",
        negative_prompt="vocals",
        use_brand_guidelines=True,
        brand_guideline_id=55,
    )

    direct_ctx = await gemini_service.apply_brand_guidelines(
        dto, target_type=PromptTargetEnum.AUDIO, for_rewrite=False
    )
    assert (
        "**Audio & Sonic Style:** Uplifting indie folk guitar"
        in direct_ctx.prompt
    )
    assert "Morning kitchen montage underscore" in direct_ctx.prompt
    assert "#0058A3" not in direct_ctx.prompt
    assert "**Brand Colors:**" not in direct_ctx.prompt
    assert direct_ctx.negative_prompt == "vocals, heavy metal, dubstep wobble"

    tts_dir = await gemini_service.resolve_tts_brand_direction(dto)
    assert tts_dir is not None
    assert "Uplifting indie folk guitar" in tts_dir

    # Enhance (rewrite) injects brand sonic guidance + avoid list without mutating dto.prompt
    gemini_service.generate_structured_prompt = MagicMock(
        return_value="Rewritten branded audio brief"
    )
    rewritten = await gemini_service.enhance_prompt_from_dto(
        dto, target_type=PromptTargetEnum.AUDIO
    )
    assert rewritten == "Rewritten branded audio brief"
    sent_prompt = gemini_service.generate_structured_prompt.call_args.kwargs[
        "original_prompt"
    ]
    assert "**Audio & Sonic Style:** Uplifting indie folk guitar" in sent_prompt
    assert "**Avoid:** heavy metal, dubstep wobble" in sent_prompt
    assert (
        "Elements to avoid: vocals, heavy metal, dubstep wobble" in sent_prompt
    )
    assert dto.prompt == "Morning kitchen montage underscore"
    assert dto.negative_prompt == "vocals"

    # Iterative audio enhancement also prepends brand guidance and merges negatives
    gemini_service.generate_structured_prompt.reset_mock()
    iterated = await gemini_service.enhance_prompt_from_dto(
        dto,
        target_type=PromptTargetEnum.AUDIO,
        reference_audio_context={
            "uri": "gs://b/ref.mp3",
            "mime_type": "audio/mpeg",
            "prior_prompt": "Original warm acoustic groove",
        },
    )
    assert iterated == "Rewritten branded audio brief"
    iter_sent = gemini_service.generate_structured_prompt.call_args.kwargs[
        "original_prompt"
    ]
    assert "**Audio & Sonic Style:** Uplifting indie folk guitar" in iter_sent
    assert "Elements to avoid: vocals, heavy metal, dubstep wobble" in iter_sent
    assert "User's iterative progression" in iter_sent
