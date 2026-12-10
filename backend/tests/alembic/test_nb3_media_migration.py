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
"""Integration test for NB3 media_items columns & unified_gallery_view parity."""

import asyncio
from collections.abc import Iterator
import json
import logging
from typing import Any

import asyncpg
import pytest

from tests.postgres_harness import (
    connect_throwaway_db,
    drop_throwaway_db,
    in_worker_thread,
    recreate_throwaway_db,
    run_alembic_downgrade,
    run_alembic_upgrade,
)

logger = logging.getLogger(__name__)

REVISION = "d4f9a2b7c1e3"
DOWN_REVISION = "b3d9f7e2a1c6"
THROWAWAY_DB = "creative_studio_nb3_migration_test"
DB_ERRORS = (
    OSError,
    TimeoutError,
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
)
NB3_COLUMNS = {
    "batch_id",
    "background_mode",
    "output_format",
    "thinking_level",
    "ultra_high_reference_detail",
    "image_search",
    "url_context",
    "has_alpha",
}
EXCLUDED_COLUMNS = {
    "custom_width",
    "custom_height",
    "svg_gcs_uri",
    "original_svg_gcs_uri",
    "layer_metadata",
    "turn_context",
}


async def _columns(conn: asyncpg.Connection, table: str) -> set[str]:
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1",
        table,
    )
    return {row["column_name"] for row in rows}


async def _seed_and_verify_upgraded() -> dict[str, Any]:
    conn = await connect_throwaway_db(THROWAWAY_DB)
    try:
        version = await conn.fetchval("SELECT version_num FROM alembic_version")
        cols = await _columns(conn, "media_items")
        indexes = {
            r["indexname"]
            for r in await conn.fetch(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = 'public' AND tablename = 'media_items'"
            )
        }
        uid = await conn.fetchval(
            "INSERT INTO users (email, roles, name, picture) "
            "VALUES ('nb3@example.com', ARRAY['user'], 'NB3', '') "
            "ON CONFLICT (email) DO UPDATE SET name = 'NB3' RETURNING id"
        )
        ws_id = await conn.fetchval(
            "SELECT id FROM workspaces WHERE owner_id = $1 AND scope = 'personal'",
            uid,
        )
        if ws_id is None:
            ws_id = await conn.fetchval(
                "INSERT INTO workspaces (name, owner_id, scope) "
                "VALUES ('NB3 Personal', $1, 'personal') RETURNING id",
                uid,
            )
        folder_id = await conn.fetchval(
            "SELECT id FROM folders "
            "WHERE workspace_id = $1 AND name = 'NB3 Folder'",
            ws_id,
        )
        if folder_id is None:
            folder_id = await conn.fetchval(
                "INSERT INTO folders "
                "(workspace_id, user_id, user_email, name) "
                "VALUES ($1, $2, 'nb3@example.com', 'NB3 Folder') RETURNING id",
                ws_id,
                uid,
            )
        media_id = await conn.fetchval(
            "INSERT INTO media_items ("
            "  workspace_id, user_id, folder_id, user_email, mime_type, model, "
            "  prompt, comment, aspect_ratio, status, gcs_uris, thumbnail_uris, "
            "  batch_id, background_mode, output_format, thinking_level, "
            "  ultra_high_reference_detail, image_search, url_context, has_alpha"
            ") VALUES ("
            "  $1, $2, $3, 'nb3@example.com', 'image/png', "
            "  'gemini-nano-banana-3', 'Studio glass', 'glass.png', '16:9', "
            "  'completed', ARRAY['gs://b/out.png'], ARRAY['gs://b/thumb.webp'], "
            "  'batch-1', 'TRANSPARENT', 'image/png', 'HIGH', "
            "  true, true, false, true"
            ") RETURNING id",
            ws_id,
            uid,
            folder_id,
        )
        proc_id = await conn.fetchval(
            "INSERT INTO media_items ("
            "  workspace_id, user_id, user_email, mime_type, model, prompt, "
            "  aspect_ratio, status, gcs_uris, thumbnail_uris"
            ") VALUES ("
            "  $1, $2, 'nb3@example.com', 'video/mp4', 'veo-3.1', "
            "  'Processing clip', '16:9', 'processing', '{}'::text[], '{}'::text[]"
            ") RETURNING id",
            ws_id,
            uid,
        )
        sa_id = await conn.fetchval(
            "INSERT INTO source_assets ("
            "  workspace_id, user_id, folder_id, scope, gcs_uri, "
            "  original_filename, mime_type, aspect_ratio, file_hash, "
            "  asset_type, external_url"
            ") VALUES ("
            "  $1, $2, $3, 'private', NULL, 'yt.mp4', 'video/mp4', '16:9', "
            "  NULL, 'youtube_video', 'https://youtube.com/watch?v=dQw4w9WgXcQ'"
            ") RETURNING id",
            ws_id,
            uid,
            folder_id,
        )
        media_row = await conn.fetchrow(
            "SELECT is_latest_revision, metadata FROM unified_gallery_view "
            "WHERE item_type = 'media_item' AND id = $1",
            media_id,
        )
        proc_row = await conn.fetchrow(
            "SELECT is_latest_revision, metadata FROM unified_gallery_view "
            "WHERE item_type = 'media_item' AND id = $1",
            proc_id,
        )
        sa_row = await conn.fetchrow(
            "SELECT folder_id, gcs_uris, is_latest_revision, metadata "
            "FROM unified_gallery_view "
            "WHERE item_type = 'source_asset' AND id = $1",
            sa_id,
        )
        return {
            "version": version,
            "columns": cols,
            "indexes": indexes,
            "media_id": media_id,
            "folder_id": folder_id,
            "sa_id": sa_id,
            "media_latest": media_row["is_latest_revision"],
            "media_metadata": json.loads(media_row["metadata"]),
            "proc_latest": proc_row["is_latest_revision"],
            "proc_metadata": json.loads(proc_row["metadata"]),
            "sa_folder_id": sa_row["folder_id"],
            "sa_gcs_uris": list(sa_row["gcs_uris"]),
            "sa_latest": sa_row["is_latest_revision"],
            "sa_metadata": json.loads(sa_row["metadata"]),
        }
    finally:
        await conn.close()


async def _verify_downgraded(media_id: int, sa_id: int) -> dict[str, Any]:
    conn = await connect_throwaway_db(THROWAWAY_DB)
    try:
        m_row = await conn.fetchrow(
            "SELECT metadata FROM unified_gallery_view "
            "WHERE item_type = 'media_item' AND id = $1",
            media_id,
        )
        s_row = await conn.fetchrow(
            "SELECT folder_id, gcs_uris, metadata FROM unified_gallery_view "
            "WHERE item_type = 'source_asset' AND id = $1",
            sa_id,
        )
        return {
            "version": await conn.fetchval(
                "SELECT version_num FROM alembic_version"
            ),
            "columns": await _columns(conn, "media_items"),
            "indexes": {
                r["indexname"]
                for r in await conn.fetch(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename = 'media_items'"
                )
            },
            "media_metadata": json.loads(m_row["metadata"]) if m_row else {},
            "sa_folder_id": s_row["folder_id"] if s_row else None,
            "sa_gcs_uris": list(s_row["gcs_uris"]) if s_row else None,
            "sa_metadata": json.loads(s_row["metadata"]) if s_row else {},
        }
    finally:
        await conn.close()


def _run_scenario() -> dict[str, Any]:
    def upgrade(revision: str) -> None:
        run_alembic_upgrade(THROWAWAY_DB, revision)

    def downgrade(revision: str) -> None:
        run_alembic_downgrade(THROWAWAY_DB, revision)

    upgrade(DOWN_REVISION)
    upgrade(REVISION)
    upgraded = asyncio.run(_seed_and_verify_upgraded())
    downgrade(DOWN_REVISION)
    downgraded = asyncio.run(
        _verify_downgraded(upgraded["media_id"], upgraded["sa_id"])
    )
    upgrade(REVISION)
    reupgraded = asyncio.run(_seed_and_verify_upgraded())
    return {
        "upgraded": upgraded,
        "downgraded": downgraded,
        "reupgraded": reupgraded,
    }


@pytest.fixture(scope="module")
def nb3_migration_snapshots() -> Iterator[dict[str, Any]]:
    in_worker_thread(lambda: asyncio.run(recreate_throwaway_db(THROWAWAY_DB)))
    try:
        yield in_worker_thread(_run_scenario)
    finally:
        try:
            in_worker_thread(
                lambda: asyncio.run(drop_throwaway_db(THROWAWAY_DB))
            )
        except DB_ERRORS:
            logger.warning("Failed to drop throwaway DB %s", THROWAWAY_DB)


def test_nb3_media_migration_upgrade_downgrade_reupgrade(
    nb3_migration_snapshots: dict[str, Any],
) -> None:
    up = nb3_migration_snapshots["upgraded"]
    down = nb3_migration_snapshots["downgraded"]
    reup = nb3_migration_snapshots["reupgraded"]

    assert up["version"] == REVISION
    assert NB3_COLUMNS <= up["columns"]
    assert EXCLUDED_COLUMNS.isdisjoint(up["columns"])
    assert "ix_media_items_batch_id" in up["indexes"]

    meta = up["media_metadata"]
    assert up["media_latest"] is True
    assert meta["revision_root_id"] == up["media_id"]
    assert meta["revision_count"] == 1
    assert meta["promotions"] == []
    assert meta["file_name"] == "glass.png"
    assert meta["is_video"] is False
    assert meta["is_audio"] is False
    assert meta["batch_id"] == "batch-1"
    assert meta["background_mode"] == "TRANSPARENT"
    assert meta["output_format"] == "image/png"
    assert meta["thinking_level"] == "HIGH"
    assert meta["ultra_high_reference_detail"] is True
    assert meta["image_search"] is True
    assert meta["url_context"] is False
    assert meta["has_alpha"] is True
    for excluded_col in (
        *sorted(EXCLUDED_COLUMNS),
        "raw_data",
        "grounding_metadata",
        "audio_analysis",
    ):
        assert excluded_col not in meta

    assert up["proc_latest"] is True
    assert up["proc_metadata"]["is_video"] is True
    assert up["proc_metadata"]["is_audio"] is False

    assert up["sa_folder_id"] == up["folder_id"]
    assert up["sa_gcs_uris"] == []
    assert up["sa_latest"] is True
    assert up["sa_metadata"]["promotions"] == []
    assert up["sa_metadata"]["is_video"] is True
    assert (
        up["sa_metadata"]["external_url"]
        == "https://youtube.com/watch?v=dQw4w9WgXcQ"
    )

    assert down["version"] == DOWN_REVISION
    assert NB3_COLUMNS.isdisjoint(down["columns"])
    assert "ix_media_items_batch_id" not in down["indexes"]
    assert "batch_id" not in down["media_metadata"]
    assert "background_mode" not in down["media_metadata"]
    assert down["media_metadata"]["revision_root_id"] == up["media_id"]
    assert down["media_metadata"]["promotions"] == []
    assert down["sa_folder_id"] == up["folder_id"]
    assert down["sa_gcs_uris"] == []
    assert down["sa_metadata"]["promotions"] == []

    assert reup["version"] == REVISION
    assert NB3_COLUMNS <= reup["columns"]
