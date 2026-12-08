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

"""expand brand guidelines into shared workspace catalogue

Revision ID: f2c8d4e6a1b9
Revises: b3d9f7e2a1c6
Create Date: 2026-11-30 13:20:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f2c8d4e6a1b9"
down_revision: Union[str, Sequence[str], None] = "b3d9f7e2a1c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "brand_guidelines",
        sa.Column("description", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column("category", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column(
            "tags",
            postgresql.ARRAY(sa.String()),
            nullable=False,
            server_default=sa.text("'{}'::varchar[]"),
        ),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column(
            "is_default",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    # Mark the most recent completed (or newest) existing guideline per
    # workspace as the workspace default to preserve single-kit behavior.
    op.execute(
        sa.text(
            """
            UPDATE brand_guidelines bg
            SET is_default = TRUE
            FROM (
                SELECT DISTINCT ON (workspace_id) id
                FROM brand_guidelines
                WHERE workspace_id IS NOT NULL
                ORDER BY workspace_id,
                         (status = 'completed') DESC,
                         created_at DESC,
                         id DESC
            ) latest
            WHERE bg.id = latest.id
            """
        )
    )

    op.create_index(
        "ix_brand_guidelines_workspace_default_created",
        "brand_guidelines",
        ["workspace_id", "is_default", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_brand_guidelines_workspace_default",
        "brand_guidelines",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text(
            "is_default IS TRUE AND workspace_id IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_brand_guidelines_workspace_default",
        table_name="brand_guidelines",
    )
    op.drop_index(
        "ix_brand_guidelines_workspace_default_created",
        table_name="brand_guidelines",
    )
    op.drop_column("brand_guidelines", "created_by")
    op.drop_column("brand_guidelines", "is_default")
    op.drop_column("brand_guidelines", "tags")
    op.drop_column("brand_guidelines", "category")
    op.drop_column("brand_guidelines", "description")
