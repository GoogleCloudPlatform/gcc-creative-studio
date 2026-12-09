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


from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from src.brand_guidelines.inheritance import FieldSource
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandAssetOriginEnum,
    BrandAssetRoleEnum,
    BrandGuidelineModel,
)


class BrandGuidelineAssetResponseDto(BaseModel):
    """Presigned response DTO for a dedicated brand visual asset."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
    )

    id: int
    guideline_id: int
    original_filename: str
    mime_type: str
    role: BrandAssetRoleEnum
    is_primary_logo: bool = False
    is_pinned: bool = False
    display_order: int = 0
    notes: str | None = None
    origin: BrandAssetOriginEnum = BrandAssetOriginEnum.UPLOAD
    presigned_url: str = ""
    presigned_thumbnail_url: str | None = None
    inherited_from_parent: bool = False


class BrandGuidelineAssetListResponseDto(BaseModel):
    """Paginated, filterable response for GET /api/brand-guidelines/{id}/assets."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
    )

    data: list[BrandGuidelineAssetResponseDto] = Field(default_factory=list)
    total: int = 0
    counts_by_role: dict[str, int] = Field(default_factory=dict)
    limit: int = 40
    offset: int = 0


class ExtractBrandAssetsFromPdfResponseDto(BaseModel):
    """Response DTO for POST /api/brand-guidelines/{id}/assets/extract-pdf."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
    )

    added_assets: list[BrandGuidelineAssetResponseDto] = Field(
        default_factory=list
    )
    extracted_count: int = 0
    skipped_due_to_limit: int = 0


class EffectiveBrandGuidelineDto(BaseModel):
    """Merged parent + child brand rules and per-field provenance preview."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
    )

    color_palette: list[str] = Field(default_factory=list)
    visual_style_summary: str | None = None
    tone_of_voice_summary: str | None = None
    brand_donts: list[str] = Field(default_factory=list)
    image_guidance: str | None = None
    video_guidance: str | None = None
    audio_guidance: str | None = None
    copy_guidance: str | None = None
    visual_assets: list[BrandGuidelineAssetResponseDto] = Field(
        default_factory=list
    )
    visual_asset_count: int = 0
    primary_logo: BrandGuidelineAssetResponseDto | None = None
    field_sources: dict[str, FieldSource] = Field(default_factory=dict)


class BrandGuidelineResponseDto(BrandGuidelineModel):
    """Response DTO for a brand guideline, including presigned URLs and inheritance preview."""

    presigned_source_pdf_urls: list[str] = Field(
        default_factory=list,
        description="Presigned URLs for the source PDF chunks.",
    )
    visual_assets: list[BrandGuidelineAssetResponseDto] = Field(
        default_factory=list,
        description="Dedicated visual assets directly attached to this brand kit.",
    )
    visual_asset_count: int = Field(
        default=0,
        description="Total number of dedicated visual assets directly attached to this brand kit.",
    )
    primary_logo: BrandGuidelineAssetResponseDto | None = Field(
        default=None,
        description="Shortcut to this kit's starred primary logo asset, if set.",
    )
    parent_guideline_name: str | None = Field(
        default=None,
        description="Display name of the parent kit when this guideline is a sub-guideline.",
    )
    child_count: int = Field(
        default=0,
        description="Number of sub-guidelines currently inheriting from this kit.",
    )
    effective: EffectiveBrandGuidelineDto | None = Field(
        default=None,
        description="Resolved effective rules and per-field provenance for sub-guidelines.",
    )
