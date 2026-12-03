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

"""add structured brand prompt engine columns to brand_guidelines

Revision ID: d4e7f1a2b3c5
Revises: f2c8d4e6a1b9
Create Date: 2026-12-01 17:45:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d4e7f1a2b3c5"
down_revision: Union[str, Sequence[str], None] = "f2c8d4e6a1b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "brand_guidelines",
        sa.Column(
            "brand_donts",
            postgresql.ARRAY(sa.String()),
            nullable=False,
            server_default=sa.text("'{}'::varchar[]"),
        ),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column("image_guidance", sa.String(), nullable=True),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column("video_guidance", sa.String(), nullable=True),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column("audio_guidance", sa.String(), nullable=True),
    )
    op.add_column(
        "brand_guidelines",
        sa.Column("copy_guidance", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("brand_guidelines", "copy_guidance")
    op.drop_column("brand_guidelines", "audio_guidance")
    op.drop_column("brand_guidelines", "video_guidance")
    op.drop_column("brand_guidelines", "image_guidance")
    op.drop_column("brand_guidelines", "brand_donts")
