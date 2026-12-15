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

import re
from typing import Literal

from pydantic import Field, field_validator

from src.common.base_dto import (
    NANO_BANANA_3_MODEL_ALIASES,
    BaseDto,
    GenerationModelEnum,
    MimeTypeEnum,
)
from src.common.storage_service import validate_app_gcs_uri


class UpscaleImagenDto(BaseDto):
    """The refactored request model. Defaults are defined here to make the API
    contract explicit and self-documenting.
    """

    generation_model: GenerationModelEnum = Field(
        default=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
        description="Model used for image generation.",
    )
    user_image: str = Field(
        description="Base 64 encoded image or gcs uri of the image to scale.",
    )
    upscale_factor: Literal["x2", "x3", "x4"] = Field(
        default="x2",
        description="""Factor of the upscale, either "x2", "x3" or "x4".""",
    )
    include_rai_reason: bool = Field(
        default=True,
        description="""Whether to include the Responsible AI filter reason if the image
      is filtered out of the response.""",
    )
    mime_type: MimeTypeEnum = Field(
        default=MimeTypeEnum.IMAGE_PNG,
        description="""type of the image to upscale either "image/jpeg" or "image/png".""",
    )
    enhance_input_image: bool = Field(
        default=False,
        description="""Whether to add an image enhancing step before upscaling.
      It is expected to suppress the noise and JPEG compression artifacts
      from the input image.""",
    )
    image_preservation_factor: float | None = Field(
        default=None,
        description="""With a higher image preservation factor, the original image
      pixels are more respected. With a lower image preservation factor, the
      output image will have be more different from the input image, but
      with finer details and less noise.""",
    )

    @field_validator("generation_model", mode="before")
    @classmethod
    def normalize_generation_model(cls, value: object) -> object:
        if (
            isinstance(value, str)
            and value.strip().lower() in NANO_BANANA_3_MODEL_ALIASES
        ):
            return GenerationModelEnum.GEMINI_NANO_BANANA_3
        return value

    @field_validator("generation_model")
    def validate_imagen_generation_model(
        cls,
        value: GenerationModelEnum,
    ) -> GenerationModelEnum:
        """Ensures that only supported generation models for upscaling are used."""
        valid_models = [
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            GenerationModelEnum.GEMINI_NANO_BANANA_3,
        ]
        if value not in valid_models:
            raise ValueError("Invalid generation model for upscaling.")
        return value

    @field_validator("mime_type")
    def validate_imagen_mime_type(cls, value: MimeTypeEnum) -> MimeTypeEnum:
        """Ensures that only supported generation models for imagen are used."""
        valid_mime_types = [
            MimeTypeEnum.IMAGE_PNG,
            MimeTypeEnum.IMAGE_JPEG,
        ]
        if value not in valid_mime_types:
            raise ValueError("Invalid mime type for imagen.")
        return value

    @field_validator("user_image")
    @classmethod
    def validate_user_image(cls, value: str) -> str:
        """Preserves base64/data URIs while validating gs:// URIs at boundary."""
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Image input is required.")
        stripped = value.strip()
        lower = stripped.lower()
        if lower.startswith("gs://"):
            if not value.startswith("gs://") or value != stripped:
                raise ValueError("Invalid or disallowed GCS URI.")
            return validate_app_gcs_uri(value)
        if lower.startswith("data:"):
            return stripped
        if lower.startswith(("http://", "https://")):
            raise ValueError(
                "HTTP/HTTPS image URIs are not supported for upscaling."
            )
        if "://" in stripped or re.match(
            r"^[a-zA-Z][a-zA-Z0-9+.-]*:", stripped
        ):
            raise ValueError(
                "Only gs:// GCS URIs or base64 image payloads are supported."
            )
        return stripped

    @field_validator("image_preservation_factor")
    def validate_imagen_preservation_factor(
        cls,
        value: float | None,
    ) -> float | None:
        """Ensures that image_preservation_factor is between 0.0 and 1.0."""
        if value is not None and not (0.0 <= value <= 1.0):
            raise ValueError(
                "image_preservation_factor must be between 0.0 and 1.0."
            )
        return value
