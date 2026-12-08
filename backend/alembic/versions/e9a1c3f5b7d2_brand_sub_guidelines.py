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

"""add sub-guideline parent_guideline_id and inheritance_modes to brand_guidelines

Revision ID: e9a1c3f5b7d2
Revises: d4e7f1a2b3c5
Create Date: 2026-12-03 14:40:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e9a1c3f5b7d2"
down_revision: Union[str, Sequence[str], None] = "d4e7f1a2b3c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "brand_guidelines",
        sa.Column("parent_guideline_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_brand_guidelines_parent_guideline_id",
        "brand_guidelines",
        "brand_guidelines",
        ["parent_guideline_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_brand_guidelines_parent_guideline_id",
        "brand_guidelines",
        ["parent_guideline_id"],
        unique=False,
    )
    op.create_check_constraint(
        "ck_brand_guidelines_no_self_parent",
        "brand_guidelines",
        "parent_guideline_id IS NULL OR parent_guideline_id <> id",
    )
    op.add_column(
        "brand_guidelines",
        sa.Column(
            "inheritance_modes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("brand_guidelines", "inheritance_modes")
    op.drop_constraint(
        "ck_brand_guidelines_no_self_parent",
        "brand_guidelines",
        type_="check",
    )
    op.drop_index(
        "ix_brand_guidelines_parent_guideline_id",
        table_name="brand_guidelines",
    )
    op.drop_constraint(
        "fk_brand_guidelines_parent_guideline_id",
        "brand_guidelines",
        type_="foreignkey",
    )
    op.drop_column("brand_guidelines", "parent_guideline_id")
