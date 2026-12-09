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

from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import Query
from pydantic import Field, PositiveInt, field_validator, model_validator

from src.brand_guidelines.dto.brand_guideline_asset_dto import (
    validate_brand_reference_fields,
)
from src.common.media_utils import extract_youtube_video_id

from src.common.base_dto import (
    AspectRatioEnum,
    AssetReferenceDto,
    BaseDto,
    ColorAndToneEnum,
    CompositionEnum,
    GenerationModelEnum,
    LightingEnum,
    StyleEnum,
)
from src.common.schema.media_item_model import SourceMediaItemLink


class CreateImagenDto(BaseDto):
    """The refactored request model. Defaults are defined here to make the API
    contract explicit and self-documenting.
    """

    prompt: Annotated[str, Query(max_length=10000)] = Field(
        description="Prompt term to be passed to the model",
    )
    workspace_id: int = Field(
        ge=1,
        description="The ID of the workspace for this generation.",
    )
    context_workspace_id: PositiveInt | None = Field(
        default=None,
        description=(
            "Optional shared workspace ID providing context such as brand "
            "guidelines while outputting to the user's personal workspace."
        ),
    )

    metadata_generation_model: GenerationModelEnum | str | None = Field(
        default=GenerationModelEnum.GEMINI_3_5_FLASH,
        description="The Gemini model to use for synchronous metadata generation.",
    )
    titles: list[str] | None = Field(
        default=None,
        description="Optional titles for the generated images.",
    )
    descriptions: list[str] | None = Field(
        default=None,
        description="Optional descriptions for the generated images.",
    )

    generation_model: GenerationModelEnum = Field(
        default=GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
        description="Model used for image generation.",
    )
    aspect_ratio: AspectRatioEnum = Field(
        default=AspectRatioEnum.RATIO_1_1,
        description="Aspect ratio of the image.",
    )
    number_of_media: int = Field(
        default=1,
        ge=1,
        le=4,
        description="Number of images to generate (between 1 and 4).",
    )
    style: StyleEnum | None = Field(
        default=None, description="Style of the image."
    )
    negative_prompt: str = Field(
        default="",
        description="Negative prompt for the image.",
    )
    color_and_tone: ColorAndToneEnum | None = Field(
        default=None,
        description="The desired color and tone style for the image.",
    )
    lighting: LightingEnum | None = Field(
        default=None,
        description="The desired lighting style for the image.",
    )
    composition: CompositionEnum | None = Field(
        default=None,
        description="The desired lighting style for the image.",
    )
    add_watermark: bool = Field(
        default=False,
        description="Whether to add a watermark to the generated image.",
    )
    upscale_factor: Literal["", "x2", "x3", "x4"] = Field(
        default="",
        description="""Factor of the upscale, either x2, x3 or x4. If empty it will not upscale""",
    )
    source_asset_ids: Annotated[list[int], Field(max_length=14)] | None = Field(
        default=None,
        description="A list of source asset IDs to be used as input for image-to-image generation.",
    )
    source_media_items: (
        Annotated[list[SourceMediaItemLink], Field(max_length=14)] | None
    ) = Field(
        default=None,
        description="A list of previously generated media items (from the gallery) to be used as inputs for the new generation.",
    )
    use_brand_guidelines: bool = Field(
        default=False,
        description="Whether to prepend brand guidelines to the prompt.",
    )
    brand_guideline_id: PositiveInt | None = Field(
        default=None,
        description="Optional ID of a specific brand guideline in the active shared workspace catalogue.",
    )
    apply_brand_style_on_edit: bool = Field(
        default=False,
        description="Opt-in flag to apply brand lighting/backdrop styling during Gemini image-to-image edits while preserving the subject.",
    )
    include_brand_reference_assets: bool = Field(
        default=False,
        description="Opt-in flag to inject attached visual brand assets into unused model reference slots.",
    )
    brand_asset_ids: (
        Annotated[list[PositiveInt], Field(max_length=24)] | None
    ) = Field(
        default=None,
        description="Optional explicit subset of brand visual asset IDs to attach when include_brand_reference_assets=True.",
    )
    enhance_prompt: bool = Field(
        default=False,
        description="Whether to enhance the prompt using Gemini.",
    )
    google_search: bool = Field(
        default=False,
        description="Whether to use Google Search for image generation.",
    )
    resolution: Literal["1K", "2K", "4K"] = Field(
        default="1K",
        description="Resolution of the generated image.",
    )
    file_name: str | None = Field(
        default=None,
        description="Optional name for the generated media.",
    )
    reference_video: AssetReferenceDto | None = Field(
        default=None,
        description="Optional video asset reference for Video to Image generation.",
    )
    external_url: str | None = Field(
        default=None,
        description="Optional external URL (e.g. YouTube video URL) for Video to Image generation.",
    )
    folder_id: PositiveInt | None = Field(
        default=None,
        description="Optional gallery folder (same workspace) to save the generated media into. Defaults to the root folder.",
    )
    parent_media_item_id: PositiveInt | None = Field(
        default=None,
        description="Optional parent media item ID to link this generation into its revision stack.",
    )

    @field_validator("external_url")
    @classmethod
    def validate_youtube_url(cls, value: str | None) -> str | None:
        if not value:
            return value
        try:
            parsed = urlparse(value.strip())
        except Exception:
            raise ValueError("Invalid YouTube URL provided.")
        valid_hosts = {
            "youtube.com",
            "www.youtube.com",
            "m.youtube.com",
            "youtu.be",
            "youtube-nocookie.com",
            "www.youtube-nocookie.com",
        }
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.hostname.lower() not in valid_hosts
        ):
            raise ValueError("Invalid YouTube URL provided.")

        if not extract_youtube_video_id(value):
            raise ValueError(
                "YouTube URL does not contain a valid 11-character video ID."
            )
        return value.strip()

    @field_validator("prompt")
    @classmethod
    def prompt_must_not_be_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Prompt cannot be empty or whitespace only")
        return value

    @field_validator("generation_model")
    @classmethod
    def validate_imagen_generation_model(
        cls,
        value: GenerationModelEnum,
    ) -> GenerationModelEnum:
        """Ensures that only supported generation models for imagen are used."""
        valid_generation_models = [
            GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
            GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_3_PRO_IMAGE,
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
        ]
        if value not in valid_generation_models:
            raise ValueError("Invalid generation model for imagen.")
        return value

    @model_validator(mode="after")
    def validate_inputs(self) -> "CreateImagenDto":
        """Validates the total number of inputs and model compatibility.
        - The total number of inputs (source_asset_ids + source_media_items) cannot exceed 14 for Gemini 3 Pro.
        - For non-Gemini models, only one input is allowed, and the model must support editing.
        - Aspect ratio validation based on model.
        """
        self.brand_asset_ids = validate_brand_reference_fields(
            use_brand_guidelines=self.use_brand_guidelines,
            brand_guideline_id=self.brand_guideline_id,
            include_brand_reference_assets=self.include_brand_reference_assets,
            brand_asset_ids=self.brand_asset_ids,
            apply_brand_style_on_edit=self.apply_brand_style_on_edit,
            guidelines_field_name="use_brand_guidelines",
        )
        source_assets_count = (
            len(self.source_asset_ids) if self.source_asset_ids else 0
        )
        generated_inputs_count = (
            len(self.source_media_items) if self.source_media_items else 0
        )
        video_refs_count = (1 if self.reference_video else 0) + (
            1 if self.external_url else 0
        )
        total_inputs = (
            source_assets_count + generated_inputs_count + video_refs_count
        )
        model = self.generation_model

        # Aspect Ratio Validation
        if self.aspect_ratio == AspectRatioEnum.AUTO:
            if not model.is_gemini_image_model:
                raise ValueError(
                    f"Auto aspect ratio is not supported for model {model.value}.",
                )
            if total_inputs == 0:
                raise ValueError(
                    "Auto aspect ratio is only supported when input/reference images are provided (Ingredients to Image mode).",
                )
        elif self.aspect_ratio not in model.valid_aspect_ratios:
            raise ValueError(
                f"Aspect ratio {self.aspect_ratio} is not supported for model {model.value}.",
            )

        if self.reference_video and self.external_url:
            raise ValueError(
                "Cannot provide both a reference video file and an external URL simultaneously."
            )

        if video_refs_count > 0 and not model.is_gemini_image_model:
            raise ValueError(
                f"Model '{model.value}' does not support video references."
            )

        # Resolution Validation (applies to both Text-to-Image and I2I)
        if model == GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE:
            if self.resolution != "1K":
                raise ValueError(
                    f"Model '{model.value}' only supports 1K resolution."
                )

        if total_inputs == 0 and not self.brand_asset_ids:
            return self  # No inputs, nothing to validate here.

        # Input Count Validation
        max_inputs = model.max_total_inputs
        explicit_brand_count = len(self.brand_asset_ids or [])
        if total_inputs + explicit_brand_count > max_inputs:
            raise ValueError(
                f"A maximum of {max_inputs} total inputs are allowed for model {model.value}.",
            )

        # Editing validation
        if not model.is_gemini_image_model:
            raise ValueError(
                f"Model '{model.value}' does not support image editing."
            )

        return self
