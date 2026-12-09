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
"""Request DTOs for dedicated Brand Guideline visual assets."""

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    field_validator,
    model_validator,
)

from src.brand_guidelines.schema.brand_guideline_model import BrandAssetRoleEnum

MAX_BRAND_ASSETS_PER_KIT = 100
MAX_PINNED_BRAND_ASSETS = 5
MAX_BRAND_ASSET_NOTES_LENGTH = 250
MAX_ASSET_PDF_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB


def _clean_asset_notes(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.replace("\x00", "").strip()
    return cleaned or None


def validate_brand_reference_fields(
    *,
    use_brand_guidelines: bool,
    brand_guideline_id: int | None,
    include_brand_reference_assets: bool,
    brand_asset_ids: list[int] | None,
    apply_brand_style_on_edit: bool = False,
    guidelines_field_name: str = "use_brand_guidelines",
) -> list[int] | None:
    """Validates cross-field brand guideline and visual asset flags and dedupes IDs.

    Preserves an explicit empty list ``[]`` ("attach zero brand assets")
    distinct from ``None`` ("Auto").
    """
    if brand_guideline_id is not None and not use_brand_guidelines:
        raise ValueError(
            f"brand_guideline_id requires {guidelines_field_name}=True."
        )
    if apply_brand_style_on_edit and not use_brand_guidelines:
        raise ValueError(
            f"apply_brand_style_on_edit requires {guidelines_field_name}=True."
        )
    if include_brand_reference_assets and not use_brand_guidelines:
        raise ValueError(
            f"include_brand_reference_assets requires {guidelines_field_name}=True."
        )
    deduped_ids = (
        list(dict.fromkeys(brand_asset_ids))
        if brand_asset_ids is not None
        else None
    )
    if deduped_ids is not None and not include_brand_reference_assets:
        raise ValueError(
            "brand_asset_ids requires include_brand_reference_assets=True."
        )
    return deduped_ids


class ImportBrandAssetDto(BaseModel):
    """Imports an existing Gallery SourceAsset or MediaItem image into a Brand Kit."""

    model_config = ConfigDict(extra="forbid")

    source_type: Literal["source_asset", "media_item"] = Field(
        description="Whether the gallery item is a SourceAsset or a generated MediaItem.",
    )
    source_id: PositiveInt = Field(
        description="ID of the SourceAsset or MediaItem to copy into the brand kit.",
    )
    media_index: int = Field(
        default=0,
        ge=0,
        description="Index within MediaItem.gcs_uris (ignored for source_asset).",
    )
    role: BrandAssetRoleEnum = Field(
        default=BrandAssetRoleEnum.STYLE_REFERENCE,
        description="Visual asset category: logo, product, or style_reference.",
    )
    is_primary_logo: bool = Field(
        default=False,
        description="Marks this asset as the kit's Primary Logo (auto-sets role='logo').",
    )
    is_pinned: bool = Field(
        default=False,
        description="Pins this asset to Auto-selection priority.",
    )
    notes: str | None = Field(
        default=None,
        max_length=MAX_BRAND_ASSET_NOTES_LENGTH,
        description="Optional short usage note (up to 250 characters).",
    )

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        return _clean_asset_notes(value)

    @model_validator(mode="after")
    def enforce_primary_logo_role(self) -> "ImportBrandAssetDto":
        if self.is_primary_logo:
            self.role = BrandAssetRoleEnum.LOGO
            self.is_pinned = False
        return self


class UpdateBrandAssetDto(BaseModel):
    """Updates role, primary logo flag, ordering, or notes on a brand visual asset."""

    model_config = ConfigDict(extra="forbid")

    role: BrandAssetRoleEnum | None = Field(
        default=None,
        description="Updated role (changing away from 'logo' clears is_primary_logo).",
    )
    is_primary_logo: bool | None = Field(
        default=None,
        description="Set true to promote as Primary Logo (auto-sets role='logo' and clears any prior primary).",
    )
    is_pinned: bool | None = Field(
        default=None,
        description="Set true to pin this asset to Auto-selection priority.",
    )
    display_order: int | None = Field(
        default=None,
        ge=0,
        le=1000,
        description="Sort position within the brand kit.",
    )
    notes: str | None = Field(
        default=None,
        max_length=MAX_BRAND_ASSET_NOTES_LENGTH,
        description="Updated usage note (null or empty clears).",
    )

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        return _clean_asset_notes(value)

    @model_validator(mode="after")
    def validate_update_payload(self) -> "UpdateBrandAssetDto":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        if (
            self.is_primary_logo is True
            and self.role is not None
            and self.role != BrandAssetRoleEnum.LOGO
        ):
            raise ValueError(
                "Only assets with role 'logo' can be marked as the primary logo."
            )
        return self


class BulkUpdateBrandAssetsDto(BaseModel):
    """Bulk updates role or Auto-priority pin across multiple brand assets."""

    model_config = ConfigDict(extra="forbid")

    asset_ids: list[PositiveInt] = Field(
        min_length=1,
        max_length=MAX_BRAND_ASSETS_PER_KIT,
        description="IDs of assets belonging to this brand kit to update.",
    )
    role: BrandAssetRoleEnum | None = Field(
        default=None,
        description="New role applied to all selected assets (clears is_primary_logo if not 'logo').",
    )
    is_pinned: bool | None = Field(
        default=None,
        description="Pin or unpin all selected assets for Auto-selection priority.",
    )

    @model_validator(mode="after")
    def validate_bulk_update(self) -> "BulkUpdateBrandAssetsDto":
        if self.role is None and self.is_pinned is None:
            raise ValueError("Provide 'role' and/or 'is_pinned' to update.")
        self.asset_ids = list(dict.fromkeys(self.asset_ids))
        return self


class BulkDeleteBrandAssetsDto(BaseModel):
    """Bulk deletes multiple brand assets from a brand kit."""

    model_config = ConfigDict(extra="forbid")

    asset_ids: list[PositiveInt] = Field(
        min_length=1,
        max_length=MAX_BRAND_ASSETS_PER_KIT,
        description="IDs of assets belonging to this brand kit to delete.",
    )

    @model_validator(mode="after")
    def dedupe_ids(self) -> "BulkDeleteBrandAssetsDto":
        self.asset_ids = list(dict.fromkeys(self.asset_ids))
        return self


class ExtractPdfAssetsUploadUrlDto(BaseModel):
    """Request body for generating a signed GCS PUT URL for asset-only PDF extraction."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(
        min_length=1,
        max_length=255,
        description="Original PDF filename.",
    )
    content_type: str = Field(
        default="application/pdf",
        description="MIME type (must be application/pdf).",
    )
    size: int = Field(
        gt=0,
        le=MAX_ASSET_PDF_UPLOAD_BYTES,
        description="File size in bytes (max 50 MB).",
    )

    @field_validator("content_type")
    @classmethod
    def validate_pdf_mime(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if normalized not in ("application/pdf", "application/x-pdf"):
            raise ValueError("Only PDF files (application/pdf) are supported.")
        return "application/pdf"


class ExtractBrandAssetsFromPdfDto(BaseModel):
    """Triggers visual-asset-only extraction from a temporary PDF uploaded to GCS."""

    model_config = ConfigDict(extra="forbid")

    gcs_uri: str = Field(
        min_length=10,
        max_length=2048,
        description="Temporary gs:// URI returned by /assets/extract-pdf/upload-url.",
    )
    original_filename: str | None = Field(
        default=None,
        max_length=255,
        description="Optional original PDF filename for logging.",
    )
