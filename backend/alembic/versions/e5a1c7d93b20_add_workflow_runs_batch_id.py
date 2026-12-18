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
"""Add batch_id to workflow_runs.

Nullable, no backfill: runs created before this revision (and every single
run) keep NULL and are listed as single runs.

Revision ID: e5a1c7d93b20
Revises: d4f9a2b7c1e3
Create Date: 2026-12-17 21:20:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "e5a1c7d93b20"
down_revision: str | None = "d4f9a2b7c1e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ix_workflow_runs_workflow_id_batch_id"


def upgrade() -> None:
    op.add_column(
        "workflow_runs", sa.Column("batch_id", sa.String(), nullable=True)
    )
    op.create_index(
        _INDEX, "workflow_runs", ["workflow_id", "batch_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="workflow_runs")
    op.drop_column("workflow_runs", "batch_id")
