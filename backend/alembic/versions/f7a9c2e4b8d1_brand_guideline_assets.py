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

"""add brand_guideline_assets table for dedicated brand-owned visual assets

Revision ID: f7a9c2e4b8d1
Revises: e9a1c3f5b7d2
Create Date: 2026-12-08 09:40:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7a9c2e4b8d1"
down_revision: Union[str, Sequence[str], None] = "e9a1c3f5b7d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "brand_guideline_assets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guideline_id", sa.Integer(), nullable=False),
        sa.Column("gcs_uri", sa.String(), nullable=False),
        sa.Column("thumbnail_gcs_uri", sa.String(), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column(
            "is_primary_logo",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "is_pinned",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("notes", sa.String(length=250), nullable=True),
        sa.Column(
            "origin",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'upload'"),
        ),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["guideline_id"],
            ["brand_guidelines.id"],
            name="fk_brand_guideline_assets_guideline_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_brand_guideline_assets_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "role IN ('logo', 'product', 'style_reference')",
            name="ck_brand_guideline_assets_role",
        ),
        sa.CheckConstraint(
            "NOT is_primary_logo OR role = 'logo'",
            name="ck_brand_guideline_assets_primary_logo_role",
        ),
        sa.CheckConstraint(
            "origin IN ('upload', 'gallery_import', 'pdf_extracted')",
            name="ck_brand_guideline_assets_origin",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_brand_guideline_assets_guideline_order",
        "brand_guideline_assets",
        ["guideline_id", "display_order", "id"],
        unique=False,
    )
    op.create_index(
        "uq_brand_guideline_assets_primary_logo",
        "brand_guideline_assets",
        ["guideline_id"],
        unique=True,
        postgresql_where=sa.text("is_primary_logo IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_brand_guideline_assets_primary_logo",
        table_name="brand_guideline_assets",
    )
    op.drop_index(
        "ix_brand_guideline_assets_guideline_order",
        table_name="brand_guideline_assets",
    )
    op.drop_table("brand_guideline_assets")
