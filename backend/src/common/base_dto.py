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
"""Base Data Transfer Object classes."""


from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class MimeTypeEnum(str, Enum):
    """MIME type for the media."""

    IMAGE_JPEG = "image/jpeg"
    IMAGE_PNG = "image/png"
    IMAGE_WEBP = "image/webp"
    IMAGE_HEIC = "image/heic"
    IMAGE_HEIF = "image/heif"
    IMAGE_AVIF = "image/avif"
    VIDEO_MP4 = "video/mp4"
    AUDIO_WAV = "audio/wav"
    AUDIO_MPEG = "audio/mpeg"
    AUDIO_MP3 = "audio/mp3"
    AUDIO_OGG = "audio/ogg"
    AUDIO_WEBM = "audio/webm"


class WildcardMimeTypeEnum(str, Enum):
    """Wildcard MIME types for search filtering."""

    IMAGE_WILDCARD = "image/*"
    VIDEO_WILDCARD = "video/*"
    AUDIO_WILDCARD = "audio/*"


RETIRED_TEXT_MODEL_REPLACEMENTS: dict[str, str] = {
    "gemini-2.5-pro": "gemini-4-argon",
    "gemini-2.5-flash": "gemini-4-hydrogen",
}


def normalize_retired_text_model(model: str | Enum) -> str:
    """Maps retired Gemini 2.5 text model IDs to active Gemini 4 equivalents."""
    raw_value = model.value if isinstance(model, Enum) else str(model)
    return RETIRED_TEXT_MODEL_REPLACEMENTS.get(raw_value, raw_value)


NANO_BANANA_3_MODEL_ALIASES: tuple[str, ...] = ("gemini-nano-banana-3",)


class GenerationModelEnum(str, Enum):
    """Enum representing the available generation models."""

    # Image-Specific Models
    GEMINI_3_5_FLASH = "gemini-3.5-flash"
    GEMINI_1_5_FLASH = "gemini-1.5-flash"
    GEMINI_2_5_FLASH_IMAGE_PREVIEW = "gemini-2.5-flash-image-preview"
    GEMINI_2_5_FLASH_IMAGE = "gemini-2.5-flash-image"
    GEMINI_3_PRO_IMAGE = "gemini-3-pro-image"
    GEMINI_3_1_FLASH_IMAGE = "gemini-3.1-flash-image"
    GEMINI_3_1_FLASH_LITE_IMAGE = "gemini-3.1-flash-lite-image"
    GEMINI_NANO_BANANA_3 = "gemini-nano-banana-3"
    GEMINI_3_FLASH_PREVIEW = "gemini-3-flash-preview"
    VTO = "virtual-try-on-001"

    # Text / LLM Models
    GEMINI_3_8_FLASH = "gemini-3.8-flash"
    GEMINI_3_7_FLASH = "gemini-3.7-flash"
    GEMINI_3_6_FLASH = "gemini-3.6-flash"
    GEMINI_3_5_FLASH_LITE = "gemini-3.5-flash-lite"
    GEMINI_3_1_PRO_PREVIEW = "gemini-3.1-pro-preview"
    GEMINI_3_1_FLASH_LITE = "gemini-3.1-flash-lite"
    GEMINI_4_ARGON = "gemini-4-argon"
    GEMINI_4_HYDROGEN = "gemini-4-hydrogen"

    # Video-Specific Models
    GEMINI_OMNI = "gemini-omni-generate-preview"
    GEMINI_OMNI_FLASH_PREVIEW = "gemini-omni-flash-preview"
    GEMINI_OMNI_1_1_FLASH_PREVIEW = "gemini-omni-1.1-flash-preview"
    GEMINI_OMNI_1_2_FLASH = "gemini-omni-1.2-flash"
    VEO_3_1_FAST_GENERATE_001 = "veo-3.1-fast-generate-001"
    VEO_3_1_LITE_GENERATE_001 = "veo-3.1-lite-generate-001"
    VEO_3_1_LITE_PREVIEW = "veo-3.1-lite-generate-preview"
    VEO_3_1_GENERATE_001 = "veo-3.1-generate-001"
    VEO_3_1_PREVIEW = "veo-3.1-generate-preview"
    VEO_3_FAST = "veo-3.0-fast-generate-001"
    VEO_3_QUALITY = "veo-3.0-generate-001"
    VEO_3_FAST_PREVIEW = "veo-3.0-fast-generate-preview"
    VEO_3_QUALITY_PREVIEW = "veo-3.0-generate-preview"
    # Audio-Specific Models
    LYRIA_002 = "lyria-002"
    LYRIA_3_CLIP_PREVIEW = "lyria-3-clip-preview"
    LYRIA_3_PRO_PREVIEW = "lyria-3-pro-preview"
    CHIRP_3 = "chirp_3"
    GEMINI_2_5_FLASH_TTS = "gemini-2.5-flash-tts"
    GEMINI_2_5_FLASH_LITE_PREVIEW_TTS = "gemini-2.5-flash-lite-preview-tts"
    GEMINI_2_5_PRO_TTS = "gemini-2.5-pro-tts"
    GEMINI_3_1_FLASH_TTS_PREVIEW = "gemini-3.1-flash-tts-preview"
    # Workbench Models
    WORKBENCH_RENDER = "workbench-render"

    # Deprecated models (For old generations only, do not use)
    GEMINI_2_5_PRO = "gemini-2.5-pro"
    GEMINI_2_5_FLASH = "gemini-2.5-flash"
    _DEPRECATED_VTO = "virtual-try-on-preview-08-04"
    GEMINI_3_PRO_PREVIEW = "gemini-3-pro-preview"
    GEMINI_3_1_FLASH_LITE_PREVIEW = "gemini-3.1-flash-lite-preview"
    GEMINI_3_PRO_IMAGE_PREVIEW = "gemini-3-pro-image-preview"
    GEMINI_3_1_FLASH_IMAGE_PREVIEW = "gemini-3.1-flash-image-preview"
    IMAGEN_4_001 = "imagen-4.0-generate-001"
    IMAGEN_4_ULTRA = "imagen-4.0-ultra-generate-001"
    IMAGEN_4_ULTRA_PREVIEW = "imagen-4.0-ultra-generate-preview-06-06"
    IMAGEN_4_FAST = "imagen-4.0-fast-generate-001"
    IMAGEN_4_FAST_PREVIEW = "imagen-4.0-fast-generate-preview-06-06"
    IMAGEN_3_001 = "imagen-3.0-generate-001"
    IMAGEN_3_FAST = "imagen-3.0-fast-generate-001"
    IMAGEN_3_002 = "imagen-3.0-generate-002"
    IMAGEGEN_006 = "imagegeneration@006"
    IMAGEGEN_005 = "imagegeneration@005"
    IMAGEGEN_002 = "imagegeneration@002"
    VEO_2_FAST = "veo-2.0-generate-001"
    VEO_2_QUALITY = "veo-2.0-fast-generate-001"
    VEO_2_GENERATE_EXP = "veo-2.0-generate-exp"

    @property
    def is_gemini_image_model(self) -> bool:
        """Returns True if the model is a Gemini image generation model."""
        return self in [
            GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
            GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_3_PRO_IMAGE,
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
            GenerationModelEnum.GEMINI_NANO_BANANA_3,
        ]

    @property
    def is_gemini_omni_model(self) -> bool:
        """Returns True if the model is a Gemini Omni video model.

        Omni models share Omni-only behaviour derived from this property:
        1K-only resolution and a 3s minimum clip duration.

        When adding a new Omni version, add it here AND to the explicit
        capability lists that are not derived from this property:
        max_reference_images, supports_omni_video_refs_and_extend (which
        drives max_reference_videos), supports_video_extension and
        max_video_duration.
        """
        return self in (
            GenerationModelEnum.GEMINI_OMNI,
            GenerationModelEnum.GEMINI_OMNI_FLASH_PREVIEW,
            GenerationModelEnum.GEMINI_OMNI_1_1_FLASH_PREVIEW,
            GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
        )

    @property
    def supported_video_resolutions(self) -> tuple[str, ...]:
        """Returns the video resolutions this model accepts, lowest first.

        Gemini Omni is 1K-only and Veo 3.1 Lite tops out at 2K; every other
        video model accepts up to 4K. Mirrors `supportedResolutions` in the
        frontend model-config.ts.
        """
        if self.is_gemini_omni_model:
            return ("1K",)
        if self in (
            GenerationModelEnum.VEO_3_1_LITE_GENERATE_001,
            GenerationModelEnum.VEO_3_1_LITE_PREVIEW,
        ):
            return ("1K", "2K")
        return ("1K", "2K", "4K")

    @property
    def supports_omni_video_refs_and_extend(self) -> bool:
        """Returns True if the Omni model supports up to 3 video references and Extend Video."""
        return self in (
            GenerationModelEnum.GEMINI_OMNI_1_1_FLASH_PREVIEW,
            GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
        )

    @property
    def max_reference_images(self) -> int:
        """Returns the maximum number of reference images supported for video generation."""
        if self == GenerationModelEnum.GEMINI_OMNI_1_2_FLASH:
            return 10
        if self == GenerationModelEnum.GEMINI_OMNI_1_1_FLASH_PREVIEW:
            return 5
        if self in (
            GenerationModelEnum.VEO_3_1_PREVIEW,
            GenerationModelEnum.VEO_3_1_GENERATE_001,
            GenerationModelEnum.VEO_3_1_LITE_GENERATE_001,
            GenerationModelEnum.VEO_3_1_LITE_PREVIEW,
            GenerationModelEnum.VEO_3_1_FAST_GENERATE_001,
            GenerationModelEnum.GEMINI_OMNI,
            GenerationModelEnum.GEMINI_OMNI_FLASH_PREVIEW,
        ):
            return 3
        return 0

    @property
    def max_reference_videos(self) -> int:
        """Returns the maximum number of reference videos supported for video generation."""
        return 3 if self.supports_omni_video_refs_and_extend else 0

    @property
    def supports_video_extension(self) -> bool:
        """Returns True if this model supports extending an existing source video.

        Explicit allowlist: only Gemini Omni 1.1/1.2 Flash and the Veo 3.1
        family support extension. Every other model (older Veo versions,
        retired Omni 1.0, image and audio models) returns False.
        """
        return self in (
            GenerationModelEnum.GEMINI_OMNI_1_2_FLASH,
            GenerationModelEnum.GEMINI_OMNI_1_1_FLASH_PREVIEW,
            GenerationModelEnum.VEO_3_1_GENERATE_001,
            GenerationModelEnum.VEO_3_1_PREVIEW,
            GenerationModelEnum.VEO_3_1_LITE_GENERATE_001,
            GenerationModelEnum.VEO_3_1_LITE_PREVIEW,
            GenerationModelEnum.VEO_3_1_FAST_GENERATE_001,
        )

    def max_video_duration(
        self,
        *,
        has_any_references: bool = False,
        has_source_video: bool = False,
        has_end_frame: bool = False,
    ) -> int:
        """Returns the maximum supported clip duration in seconds for this model and input mode."""
        if self == GenerationModelEnum.GEMINI_OMNI_1_2_FLASH:
            if has_any_references or has_source_video or has_end_frame:
                return 10
            return 15
        if self in (
            GenerationModelEnum.GEMINI_OMNI,
            GenerationModelEnum.GEMINI_OMNI_FLASH_PREVIEW,
            GenerationModelEnum.GEMINI_OMNI_1_1_FLASH_PREVIEW,
        ):
            return 10
        return 8

    @property
    def valid_aspect_ratios(self) -> list["AspectRatioEnum"]:
        """Returns the valid aspect ratios for the model."""
        if self in [
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
            GenerationModelEnum.GEMINI_NANO_BANANA_3,
        ]:
            return [
                AspectRatioEnum.RATIO_1_1,
                AspectRatioEnum.RATIO_3_4,
                AspectRatioEnum.RATIO_4_3,
                AspectRatioEnum.RATIO_2_3,
                AspectRatioEnum.RATIO_3_2,
                AspectRatioEnum.RATIO_4_5,
                AspectRatioEnum.RATIO_5_4,
                AspectRatioEnum.RATIO_9_16,
                AspectRatioEnum.RATIO_16_9,
                AspectRatioEnum.RATIO_21_9,
                AspectRatioEnum.RATIO_1_4,
                AspectRatioEnum.RATIO_4_1,
                AspectRatioEnum.RATIO_1_8,
                AspectRatioEnum.RATIO_8_1,
            ]
        if self.is_gemini_image_model:
            return [
                AspectRatioEnum.RATIO_1_1,
                AspectRatioEnum.RATIO_3_4,
                AspectRatioEnum.RATIO_4_3,
                AspectRatioEnum.RATIO_2_3,
                AspectRatioEnum.RATIO_3_2,
                AspectRatioEnum.RATIO_4_5,
                AspectRatioEnum.RATIO_5_4,
                AspectRatioEnum.RATIO_9_16,
                AspectRatioEnum.RATIO_16_9,
                AspectRatioEnum.RATIO_21_9,
            ]
        return [
            AspectRatioEnum.RATIO_1_1,
            AspectRatioEnum.RATIO_3_4,
            AspectRatioEnum.RATIO_4_3,
            AspectRatioEnum.RATIO_9_16,
            AspectRatioEnum.RATIO_16_9,
        ]

    @property
    def supported_resolutions(self) -> list[str]:
        """Returns the supported output resolution tiers for this model."""
        if self == GenerationModelEnum.GEMINI_NANO_BANANA_3:
            return ["1K", "2K", "4K", "8K"]
        if self == GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE:
            return ["1K"]
        if self.is_gemini_image_model:
            return ["1K", "2K", "4K"]
        return ["1K"]

    @property
    def max_total_inputs(self) -> int:
        """Returns the maximum number of total inputs allowed for the model."""
        if self in [
            GenerationModelEnum.GEMINI_3_PRO_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_3_PRO_IMAGE,
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE,
            GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
            GenerationModelEnum.GEMINI_NANO_BANANA_3,
        ]:
            return 14
        if self.is_gemini_image_model:
            return 2
        return 1


def is_nano_banana_3_model(
    model: str | GenerationModelEnum | None,
) -> bool:
    """Returns True when model refers to Gemini Nano Banana 3."""
    if model is None:
        return False
    raw = model.value if isinstance(model, Enum) else str(model)
    return raw.strip().lower() in NANO_BANANA_3_MODEL_ALIASES


def resolve_nano_banana_3_vertex_model(
    configured_id: str | None = None,
) -> str:
    """Returns the Vertex publisher model ID for Nano Banana 3."""
    cleaned = (configured_id or "").strip()
    return cleaned or "gemini-nano-banana-3"


class AspectRatioEnum(str, Enum):
    """Enum representing the supported aspect ratios."""

    # Common Ratios
    RATIO_9_16 = "9:16"
    RATIO_16_9 = "16:9"

    # Image-Specific Ratios
    RATIO_1_1 = "1:1"
    RATIO_3_4 = "3:4"
    RATIO_4_3 = "4:3"
    RATIO_2_3 = "2:3"
    RATIO_3_2 = "3:2"
    RATIO_4_5 = "4:5"
    RATIO_5_4 = "5:4"
    RATIO_21_9 = "21:9"
    RATIO_1_4 = "1:4"
    RATIO_4_1 = "4:1"
    RATIO_1_8 = "1:8"
    RATIO_8_1 = "8:1"
    AUTO = "auto"
    OTHER = "other"


class StyleEnum(str, Enum):
    """Enum representing the supported image styles."""

    MODERN = "Modern"
    REALISTIC = "Realistic"
    VINTAGE = "Vintage"
    MONOCHROME = "Monochrome"
    FANTASY = "Fantasy"
    SKETCH = "Sketch"
    PHOTOREALISTIC = "Photorealistic"
    CINEMATIC = "Cinematic"


class ColorAndToneEnum(str, Enum):
    """Enum for color and tone styles."""

    BLACK_AND_WHITE = "Black & White"
    GOLDEN = "Golden"
    MONOCHROMATIC = "Monochromatic"
    MUTED = "Muted"
    PASTEL = "Pastel"
    TONED = "Toned"
    VIBRANT = "Vibrant"
    WARM = "Warm"
    COOL = "Cool"
    MONOCHROME = "Monochrome"


class LightingEnum(str, Enum):
    """Enum for lighting styles."""

    BACKLIGHTING = "Backlighting"
    DRAMATIC_LIGHT = "Dramatic Light"
    GOLDEN_HOUR = "Golden Hour"
    EXPOSURE = "Exposure"
    LOW_LIGHTING = "Low Lighting"
    MULTIEXPOSURE = "Multiexposure"
    STUDIO_LIGHT = "Studio Light"
    CINEMATIC = "Cinematic"
    STUDIO = "Studio"
    NATURAL = "Natural"
    DRAMATIC = "Dramatic"
    AMBIENT = "Ambient"


class CompositionEnum(str, Enum):
    """Enum for image composition styles."""

    CLOSEUP = "Closeup"
    KNOLLING = "Knolling"
    LANDSCAPE_PHOTOGRAPHY = "Landscape photography"
    THROUGH_WINDOW = "Photographed through window"
    SHALLOW_DEPTH_OF_FIELD = "Shallow depth of field"
    SHOT_FROM_ABOVE = "Shot from above"
    SHOT_FROM_BELOW = "Shot from below"
    SURFACE_DETAIL = "Surface detail"
    WIDE_ANGLE = "Wide angle"


class ReferenceImageTypeEnum(str, Enum):
    ASSET = "ASSET"
    STYLE = "STYLE"


class BaseDto(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        extra="forbid",
        populate_by_name=True,
        from_attributes=True,
    )


class AssetReferenceDto(BaseDto):
    id: int = Field(description="The ID of the asset.")
    type: Literal["source_asset", "media_item"] = Field(
        description="The type of asset: 'source_asset' or 'media_item'."
    )
    index: int | None = Field(
        default=0,
        ge=0,
        description="The index of the media in the media item (if applicable).",
    )
