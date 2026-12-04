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

import re
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    field_validator,
    model_validator,
)

from src.brand_guidelines.inheritance import (
    InheritanceMode,
    normalize_inheritance_modes,
)

HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
MAX_BRAND_DONTS = 30
MAX_BRAND_DONT_LENGTH = 120
MAX_MEDIUM_GUIDANCE_LENGTH = 2500


def _normalize_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.replace("\x00", "").strip()
    return stripped or None


def _normalize_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    cleaned = (t.replace("\x00", "").strip() for t in tags if t)
    return list(dict.fromkeys(t for t in cleaned if t))


def _normalize_brand_donts(items: list[str] | None) -> list[str]:
    """Strips whitespace/NUL bytes and deduplicates case-insensitively."""
    if not items:
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        cleaned = " ".join(raw.replace("\x00", "").split())
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            normalized.append(cleaned)
    return normalized


def _normalize_color_palette(colors: list[str] | None) -> list[str]:
    if not colors:
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in colors:
        cleaned = (raw or "").strip()
        if not cleaned:
            continue
        if not HEX_COLOR_RE.match(cleaned):
            raise ValueError(
                f"Invalid hex color '{raw}'. Expected #RGB or #RRGGBB."
            )
        if len(cleaned) == 4:
            cleaned = f"#{cleaned[1]*2}{cleaned[2]*2}{cleaned[3]*2}"
        upper = cleaned.upper()
        if upper not in seen:
            seen.add(upper)
            normalized.append(upper)
    return normalized


CONTENT_FIELDS = (
    "visual_style_summary",
    "tone_of_voice_summary",
    "image_guidance",
    "video_guidance",
    "audio_guidance",
    "copy_guidance",
)


class CreateManualBrandGuidelineDto(BaseModel):
    """Request body to create a brand guideline manually without a PDF."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: PositiveInt | None = Field(
        default=None,
        description="The shared workspace ID to associate the guideline with (null for global, admin-only).",
    )
    name: str = Field(
        min_length=3,
        max_length=100,
        description="The display name for the new brand guideline.",
    )
    description: str | None = Field(
        default=None,
        max_length=500,
        description="Optional short description for the catalogue card.",
    )
    category: str | None = Field(
        default=None,
        max_length=64,
        description="Optional category label (e.g. Core Brand, Campaign, Sub-Brand).",
    )
    tags: list[Annotated[str, Field(max_length=50)]] = Field(
        default_factory=list,
        max_length=20,
        description="Optional list of searchable tags for the guideline.",
    )
    color_palette: list[str] = Field(
        default_factory=list,
        max_length=32,
        description="Optional list of hex color codes (e.g. '#1A73E8').",
    )
    tone_of_voice_summary: str | None = Field(
        default=None,
        max_length=20000,
        description="Summary of the brand's tone of voice (Markdown supported).",
    )
    visual_style_summary: str | None = Field(
        default=None,
        max_length=100000,
        description="Summary of the brand's visual identity (Markdown supported).",
    )
    brand_donts: list[
        Annotated[str, Field(max_length=MAX_BRAND_DONT_LENGTH)]
    ] = Field(
        default_factory=list,
        max_length=MAX_BRAND_DONTS,
        description="Explicit negative guardrails (forbidden styles, colors, or clichés).",
    )
    image_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Concise prompt-ready guidance for still imagery.",
    )
    video_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Concise prompt-ready guidance for video generation.",
    )
    audio_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Concise sonic identity guidance for audio generation.",
    )
    copy_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Concise copywriting rules for text generation.",
    )
    is_default: bool | None = Field(
        default=None,
        description="Whether to mark this guideline as the workspace default.",
    )
    parent_guideline_id: PositiveInt | None = Field(
        default=None,
        description="Optional parent root brand guideline ID in the same shared workspace.",
    )
    inheritance_modes: dict[str, InheritanceMode] = Field(
        default_factory=dict,
        description="Optional per-field inheritance modes ('inherit' | 'extend' | 'override').",
    )

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        stripped = v.replace("\x00", "").strip()
        if len(stripped) < 3:
            raise ValueError("Name must be at least 3 characters long.")
        return stripped

    @field_validator(
        "description",
        "category",
        "tone_of_voice_summary",
        "visual_style_summary",
        "image_guidance",
        "video_guidance",
        "audio_guidance",
        "copy_guidance",
    )
    @classmethod
    def _strip_optional_strings(cls, v: str | None) -> str | None:
        return _normalize_optional_text(v)

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, v: list[str]) -> list[str]:
        return _normalize_tags(v)

    @field_validator("brand_donts")
    @classmethod
    def _clean_brand_donts(cls, v: list[str]) -> list[str]:
        return _normalize_brand_donts(v)

    @field_validator("color_palette")
    @classmethod
    def _validate_palette(cls, v: list[str]) -> list[str]:
        return _normalize_color_palette(v)

    @field_validator("inheritance_modes", mode="before")
    @classmethod
    def _validate_inheritance_modes(
        cls, v: dict[str, str] | None
    ) -> dict[str, str]:
        return normalize_inheritance_modes(v)

    @model_validator(mode="after")
    def _require_content(self) -> "CreateManualBrandGuidelineDto":
        if self.inheritance_modes and self.parent_guideline_id is None:
            raise ValueError("inheritance_modes requires parent_guideline_id.")
        if self.parent_guideline_id is None and not any(
            getattr(self, field) for field in CONTENT_FIELDS
        ):
            raise ValueError(
                "Provide at least one style, voice, or per-medium guidance summary."
            )
        return self


class UpdateBrandGuidelineDto(BaseModel):
    """Request body for inline editing of an existing completed brand guideline."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(
        default=None,
        min_length=3,
        max_length=100,
        description="Updated display name for the brand guideline.",
    )
    description: str | None = Field(
        default=None,
        max_length=500,
        description="Updated short description (null or blank to clear).",
    )
    category: str | None = Field(
        default=None,
        max_length=64,
        description="Updated category label (null or blank to clear).",
    )
    tags: list[Annotated[str, Field(max_length=50)]] | None = Field(
        default=None,
        max_length=20,
        description="Updated list of searchable tags.",
    )
    color_palette: list[str] | None = Field(
        default=None,
        max_length=32,
        description="Updated list of hex color codes (e.g. '#1A73E8').",
    )
    tone_of_voice_summary: str | None = Field(
        default=None,
        max_length=20000,
        description="Updated tone of voice summary (null or blank to clear).",
    )
    visual_style_summary: str | None = Field(
        default=None,
        max_length=100000,
        description="Updated visual style summary (null or blank to clear).",
    )
    brand_donts: (
        list[Annotated[str, Field(max_length=MAX_BRAND_DONT_LENGTH)]] | None
    ) = Field(
        default=None,
        max_length=MAX_BRAND_DONTS,
        description="Updated list of negative guardrails.",
    )
    image_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Updated still image guidance (null or blank to clear).",
    )
    video_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Updated video guidance (null or blank to clear).",
    )
    audio_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Updated audio guidance (null or blank to clear).",
    )
    copy_guidance: str | None = Field(
        default=None,
        max_length=MAX_MEDIUM_GUIDANCE_LENGTH,
        description="Updated copywriting guidance (null or blank to clear).",
    )
    inheritance_modes: dict[str, InheritanceMode] | None = Field(
        default=None,
        description="Updated per-field inheritance modes for a sub-guideline.",
    )

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.replace("\x00", "").strip()
        if len(stripped) < 3:
            raise ValueError("Name must be at least 3 characters long.")
        return stripped

    @field_validator(
        "description",
        "category",
        "tone_of_voice_summary",
        "visual_style_summary",
        "image_guidance",
        "video_guidance",
        "audio_guidance",
        "copy_guidance",
    )
    @classmethod
    def _strip_optional_strings(cls, v: str | None) -> str | None:
        return _normalize_optional_text(v)

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return _normalize_tags(v)

    @field_validator("brand_donts")
    @classmethod
    def _clean_brand_donts(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return _normalize_brand_donts(v)

    @field_validator("color_palette")
    @classmethod
    def _validate_palette(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return _normalize_color_palette(v)

    @field_validator("inheritance_modes", mode="before")
    @classmethod
    def _validate_inheritance_modes(
        cls, v: dict[str, str] | None
    ) -> dict[str, str] | None:
        if v is None:
            return None
        return normalize_inheritance_modes(v)

    @model_validator(mode="after")
    def _validate_patch_fields(self) -> "UpdateBrandGuidelineDto":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided to update.")
        for non_nullable in (
            "name",
            "tags",
            "color_palette",
            "brand_donts",
            "inheritance_modes",
        ):
            if (
                non_nullable in self.model_fields_set
                and getattr(self, non_nullable) is None
            ):
                raise ValueError(f"{non_nullable} cannot be null.")
        return self
