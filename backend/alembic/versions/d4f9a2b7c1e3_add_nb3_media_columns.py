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
"""Add Nano Banana 3 columns to media_items and update unified_gallery_view.

Revision ID: d4f9a2b7c1e3
Revises: b3d9f7e2a1c6
Create Date: 2026-12-05 02:50:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "d4f9a2b7c1e3"
down_revision: str | None = "b3d9f7e2a1c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NB3_COLUMNS: tuple[tuple[str, sa.types.TypeEngine], ...] = (
    ("batch_id", sa.String()),
    ("background_mode", sa.String()),
    ("output_format", sa.String()),
    ("thinking_level", sa.String()),
    ("ultra_high_reference_detail", sa.Boolean()),
    ("image_search", sa.Boolean()),
    ("url_context", sa.Boolean()),
    ("has_alpha", sa.Boolean()),
)

_NB3_VIEW_FIELDS = """
                    'batch_id', mi.batch_id,
                    'has_alpha', mi.has_alpha,
                    'background_mode', mi.background_mode,
                    'output_format', mi.output_format,
                    'thinking_level', mi.thinking_level,
                    'image_search', mi.image_search,
                    'url_context', mi.url_context,
                    'ultra_high_reference_detail', mi.ultra_high_reference_detail,"""


def _view_sql(*, include_nb3: bool) -> str:
    # Matches c8f3a1b2d4e5 verbatim; projects the 8 public NB3 keys.
    nb3_fields = _NB3_VIEW_FIELDS if include_nb3 else ""
    return f"""
        CREATE VIEW unified_gallery_view AS
        WITH unified_base AS (
            SELECT
                mi.id,
                mi.workspace_id,
                mi.user_id,
                mi.folder_id,
                mi.created_at,
                'media_item'::text AS item_type,
                mi.status,
                mi.gcs_uris,
                mi.thumbnail_uris,
                mi.deleted_at,
                mi.titles,
                mi.descriptions,
                CASE
                    WHEN mi.deleted_at IS NULL AND mi.status = 'completed'
                    THEN NOT EXISTS (
                        SELECT 1
                        FROM media_items newer
                        WHERE newer.workspace_id = mi.workspace_id
                          AND COALESCE(newer.revision_root_id, newer.id) = COALESCE(mi.revision_root_id, mi.id)
                          AND newer.deleted_at IS NULL
                          AND newer.status = 'completed'
                          AND (
                              newer.revision_number > mi.revision_number
                              OR (
                                  newer.revision_number = mi.revision_number
                                  AND newer.id > mi.id
                              )
                          )
                    )
                    ELSE TRUE
                END AS is_latest_revision,
                mw.name AS workspace_name,
                mw.scope AS workspace_scope,
                mw.owner_id AS workspace_owner_id,
                jsonb_build_object(
                    'model', mi.model,
                    'prompt', mi.prompt,
                    'original_prompt', mi.original_prompt,
                    'negative_prompt', mi.negative_prompt,
                    'aspect_ratio', mi.aspect_ratio,
                    'mime_type', mi.mime_type,
                    'style', mi.style,
                    'lighting', mi.lighting,
                    'num_media', mi.num_media,
                    'generation_time', mi.generation_time,
                    'file_name', mi.comment,{nb3_fields}
                    'source_assets', mi.source_assets,
                    'source_media_items', mi.source_media_items,
                    'is_video', (mi.mime_type LIKE 'video%'),
                    'is_audio', (mi.mime_type LIKE 'audio%'),
                    'revision_root_id', COALESCE(mi.revision_root_id, mi.id),
                    'revision_parent_id', mi.revision_parent_id,
                    'revision_number', mi.revision_number,
                    'revision_count', (
                        SELECT COUNT(*)::int
                        FROM media_items sibling
                        WHERE sibling.workspace_id = mi.workspace_id
                          AND COALESCE(sibling.revision_root_id, sibling.id) = COALESCE(mi.revision_root_id, mi.id)
                          AND sibling.deleted_at IS NULL
                          AND sibling.status = 'completed'
                    ),
                    'promotions', CASE
                        WHEN mw.scope = 'personal' THEN COALESCE(
                            (
                                SELECT jsonb_agg(
                                    jsonb_build_object(
                                        'target_workspace_id', pmi.workspace_id,
                                        'target_workspace_name', tw.name,
                                        'target_item_id', pmi.id,
                                        'target_folder_id', pmi.folder_id,
                                        'promoted_revision_number', src_mi.revision_number
                                    )
                                    ORDER BY pmi.updated_at DESC, pmi.id DESC
                                )
                                FROM media_items pmi
                                JOIN workspaces tw ON tw.id = pmi.workspace_id
                                LEFT JOIN media_items src_mi ON src_mi.id = pmi.promoted_from_media_item_id
                                WHERE pmi.promoted_from_root_id = COALESCE(mi.revision_root_id, mi.id)
                                  AND pmi.deleted_at IS NULL
                            ),
                            '[]'::jsonb
                        )
                        ELSE '[]'::jsonb
                    END,
                    'tags', (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'id', t.id,
                                'name', t.name,
                                'color', t.color,
                                'workspace_id', t.workspace_id
                            )
                        )
                        FROM media_item_tags mit
                        JOIN tags t ON mit.tag_id = t.id
                        WHERE mit.media_item_id = mi.id
                    )
                ) AS metadata
            FROM media_items mi
            LEFT JOIN workspaces mw ON mw.id = mi.workspace_id
            UNION ALL
            SELECT
                sa.id,
                sa.workspace_id,
                sa.user_id,
                sa.folder_id,
                sa.created_at,
                'source_asset'::text AS item_type,
                'completed'::text AS status,
                CASE
                    WHEN (sa.gcs_uri IS NOT NULL) THEN ARRAY[sa.gcs_uri]
                    ELSE '{{}}'::text[]
                END AS gcs_uris,
                CASE
                    WHEN (sa.thumbnail_gcs_uri IS NOT NULL) THEN ARRAY[sa.thumbnail_gcs_uri]
                    ELSE '{{}}'::text[]
                END AS thumbnail_uris,
                sa.deleted_at,
                sa.titles,
                sa.descriptions,
                TRUE AS is_latest_revision,
                sw.name AS workspace_name,
                sw.scope AS workspace_scope,
                sw.owner_id AS workspace_owner_id,
                jsonb_build_object(
                    'file_name', sa.original_filename,
                    'original_filename', sa.original_filename,
                    'mime_type', sa.mime_type,
                    'aspect_ratio', sa.aspect_ratio,
                    'asset_type', sa.asset_type,
                    'external_url', sa.external_url,
                    'is_video', (
                        sa.mime_type LIKE 'video%'
                        OR sa.asset_type = 'youtube_video'
                        OR sa.external_url IS NOT NULL
                    ),
                    'is_audio', (sa.mime_type LIKE 'audio%'),
                    'promotions', CASE
                        WHEN sw.scope = 'personal' THEN COALESCE(
                            (
                                SELECT jsonb_agg(
                                    jsonb_build_object(
                                        'target_workspace_id', psa.workspace_id,
                                        'target_workspace_name', tw.name,
                                        'target_item_id', psa.id,
                                        'target_folder_id', psa.folder_id,
                                        'promoted_revision_number', NULL
                                    )
                                    ORDER BY psa.updated_at DESC, psa.id DESC
                                )
                                FROM source_assets psa
                                JOIN workspaces tw ON tw.id = psa.workspace_id
                                WHERE psa.promoted_from_source_asset_id = sa.id
                                  AND psa.deleted_at IS NULL
                            ),
                            '[]'::jsonb
                        )
                        ELSE '[]'::jsonb
                    END,
                    'tags', (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'id', t.id,
                                'name', t.name,
                                'color', t.color,
                                'workspace_id', t.workspace_id
                            )
                        )
                        FROM source_asset_tags sat
                        JOIN tags t ON sat.tag_id = t.id
                        WHERE sat.source_asset_id = sa.id
                    )
                ) AS metadata
            FROM source_assets sa
            LEFT JOIN workspaces sw ON sw.id = sa.workspace_id
        )
        SELECT
            ub.*,
            u.picture AS user_picture,
            u.email AS user_email
        FROM unified_base ub
        LEFT JOIN users u ON ub.user_id = u.id;
    """


def upgrade() -> None:
    for col_name, col_type in _NB3_COLUMNS:
        op.add_column(
            "media_items",
            sa.Column(col_name, col_type, nullable=True),
        )
    op.create_index(
        "ix_media_items_batch_id",
        "media_items",
        ["batch_id"],
        unique=False,
    )
    op.execute("DROP VIEW IF EXISTS unified_gallery_view;")
    op.execute(_view_sql(include_nb3=True))


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS unified_gallery_view;")
    op.execute(_view_sql(include_nb3=False))
    op.drop_index("ix_media_items_batch_id", table_name="media_items")
    for col_name, _ in reversed(_NB3_COLUMNS):
        op.drop_column("media_items", col_name)
