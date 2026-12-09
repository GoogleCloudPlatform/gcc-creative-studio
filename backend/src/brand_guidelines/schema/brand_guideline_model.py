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

import datetime
from enum import Enum

from pydantic import Field
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.common.base_repository import BaseDocument
from src.common.schema.media_item_model import JobStatusEnum
from src.database import Base


class BrandAssetRoleEnum(str, Enum):
    """Category role of a dedicated visual asset attached to a Brand Guideline."""

    LOGO = "logo"
    PRODUCT = "product"
    STYLE_REFERENCE = "style_reference"


class BrandAssetOriginEnum(str, Enum):
    """How a brand visual asset was added to the kit."""

    UPLOAD = "upload"
    GALLERY_IMPORT = "gallery_import"
    PDF_EXTRACTED = "pdf_extracted"


class BrandGuidelineAsset(Base):
    """SQLAlchemy model for the 'brand_guideline_assets' table."""

    __tablename__ = "brand_guideline_assets"
    __table_args__ = (
        Index(
            "ix_brand_guideline_assets_guideline_order",
            "guideline_id",
            "display_order",
            "id",
        ),
        Index(
            "uq_brand_guideline_assets_primary_logo",
            "guideline_id",
            unique=True,
            postgresql_where=text("is_primary_logo IS TRUE"),
        ),
        CheckConstraint(
            "role IN ('logo', 'product', 'style_reference')",
            name="ck_brand_guideline_assets_role",
        ),
        CheckConstraint(
            "NOT is_primary_logo OR role = 'logo'",
            name="ck_brand_guideline_assets_primary_logo_role",
        ),
        CheckConstraint(
            "origin IN ('upload', 'gallery_import', 'pdf_extracted')",
            name="ck_brand_guideline_assets_origin",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    guideline_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "brand_guidelines.id",
            name="fk_brand_guideline_assets_guideline_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    gcs_uri: Mapped[str] = mapped_column(String, nullable=False)
    thumbnail_gcs_uri: Mapped[str | None] = mapped_column(String, nullable=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_primary_logo: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    is_pinned: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    display_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    notes: Mapped[str | None] = mapped_column(String(250), nullable=True)
    origin: Mapped[str] = mapped_column(
        String(32),
        default=BrandAssetOriginEnum.UPLOAD.value,
        server_default=text("'upload'"),
        nullable=False,
    )
    created_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "users.id",
            name="fk_brand_guideline_assets_created_by",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        insert_default=func.now(),
        server_default=func.now(),
        nullable=False,
    )


class BrandGuidelineAssetModel(BaseDocument):
    """Pydantic domain model for a dedicated brand visual asset."""

    id: int | None = None
    guideline_id: int
    gcs_uri: str
    thumbnail_gcs_uri: str | None = None
    original_filename: str
    mime_type: str
    role: BrandAssetRoleEnum = BrandAssetRoleEnum.STYLE_REFERENCE
    is_primary_logo: bool = False
    is_pinned: bool = False
    display_order: int = 0
    notes: str | None = None
    origin: BrandAssetOriginEnum = BrandAssetOriginEnum.UPLOAD
    created_by: int | None = None
    created_at: datetime.datetime | None = None


class BrandGuideline(Base):
    """SQLAlchemy model for the 'brand_guidelines' table."""

    __tablename__ = "brand_guidelines"
    __table_args__ = (
        Index(
            "ix_brand_guidelines_workspace_default_created",
            "workspace_id",
            "is_default",
            "created_at",
        ),
        Index(
            "uq_brand_guidelines_workspace_default",
            "workspace_id",
            unique=True,
            postgresql_where=text(
                "is_default IS TRUE AND workspace_id IS NOT NULL"
            ),
        ),
        Index(
            "ix_brand_guidelines_parent_guideline_id",
            "parent_guideline_id",
        ),
        CheckConstraint(
            "parent_guideline_id IS NULL OR parent_guideline_id <> id",
            name="ck_brand_guidelines_no_self_parent",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(String),
        default=list,
        server_default=text("'{}'::varchar[]"),
        nullable=False,
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    created_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[JobStatusEnum] = mapped_column(
        String,
        default=JobStatusEnum.PROCESSING.value,
    )
    error_message: Mapped[str | None] = mapped_column(String, nullable=True)

    # workspace_id is Optional because it can be global (None)
    workspace_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id"),
        nullable=True,
    )
    parent_guideline_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "brand_guidelines.id",
            name="fk_brand_guidelines_parent_guideline_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    inheritance_modes: Mapped[dict[str, str]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )

    source_pdf_gcs_uris: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list
    )
    color_palette: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list
    )

    logo_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_assets.id"),
        nullable=True,
    )
    guideline_text: Mapped[str | None] = mapped_column(String, nullable=True)

    tone_of_voice_summary: Mapped[str | None] = mapped_column(
        String, nullable=True
    )
    visual_style_summary: Mapped[str | None] = mapped_column(
        String, nullable=True
    )
    brand_donts: Mapped[list[str]] = mapped_column(
        ARRAY(String),
        default=list,
        server_default=text("'{}'::varchar[]"),
        nullable=False,
    )
    image_guidance: Mapped[str | None] = mapped_column(String, nullable=True)
    video_guidance: Mapped[str | None] = mapped_column(String, nullable=True)
    audio_guidance: Mapped[str | None] = mapped_column(String, nullable=True)
    copy_guidance: Mapped[str | None] = mapped_column(String, nullable=True)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        insert_default=func.now(),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        insert_default=func.now(),
        onupdate=func.now(),
        server_default=func.now(),
    )


class BrandGuidelineModel(BaseDocument):
    """COLLECTION: brand_guidelines
    Stores structured brand kits, either linked to a workspace or as a global default.
    Data is populated by an admin OR via AI-powered extraction from an uploaded PDF.
    """

    id: int | None = None

    name: str
    description: str | None = None
    category: str | None = None
    tags: list[str] = Field(default_factory=list)
    is_default: bool = False
    created_by: int | None = None
    status: JobStatusEnum = JobStatusEnum.PROCESSING
    error_message: str | None = None

    workspace_id: int | None = Field(
        default=None,
        description="If set, this guideline is linked to a single workspace. If null, it's global.",
    )
    parent_guideline_id: int | None = Field(
        default=None,
        description="Optional parent root brand guideline ID for live sub-guideline inheritance.",
    )
    inheritance_modes: dict[str, str] = Field(
        default_factory=dict,
        description="Per-field inheritance modes ('inherit' | 'extend' | 'override') for sub-guidelines.",
    )

    # --- Source File (The user's input) ---
    source_pdf_gcs_uris: list[str] = Field(
        default_factory=list,
        description="The GCS paths to the original PDF or its generated chunks.",
    )

    # --- AI-Extracted & Manually-Entered Fields ---
    color_palette: list[str] = Field(
        default_factory=list,
        description="List of hex color codes (e.g., '#FFFFFF') extracted from the PDF or entered manually.",
    )

    # TODO: We should be able to add the logo and then how it looks
    # logo_description: Optional[str]
    logo_asset_id: int | None = Field(
        default=None,
        description="The ID of a document in the 'user_assets' collection to be used as the logo.",
    )

    guideline_text: str | None = Field(
        default=None,
        description="This is the full raw text extracted from the PDF, for reference.",
    )

    # --- THESE ARE THE NEW, "SMART" FIELDS ---
    tone_of_voice_summary: str | None = Field(
        default=None,
        description="An AI-generated summary of brand voice, used to prefix text-generation prompts.",
    )

    visual_style_summary: str | None = Field(
        default=None,
        description="An AI-generated summary of visual style, used to prefix image-generation prompts.",
    )
    brand_donts: list[str] = Field(
        default_factory=list,
        description="Explicit negative guardrails: forbidden styles, off-brand colors, clichés, or banned terms.",
    )
    image_guidance: str | None = Field(
        default=None,
        description="Concise prompt-ready guidance for still image generation.",
    )
    video_guidance: str | None = Field(
        default=None,
        description="Concise prompt-ready guidance for video generation.",
    )
    audio_guidance: str | None = Field(
        default=None,
        description="Concise sonic identity guidance for audio generation.",
    )
    copy_guidance: str | None = Field(
        default=None,
        description="Concise copywriting rules for text generation.",
    )
