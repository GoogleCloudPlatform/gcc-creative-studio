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
"""Integration test for the workflow_runs.batch_id Alembic migration.

Runs revision ``e5a1c7d93b20`` against a THROWAWAY database on the configured
Postgres server (recreated before the module, dropped afterwards); the
application ``DB_NAME`` is never touched.

Scenario: upgrade to the previous head, seed a pre-existing run, upgrade,
write batch + single runs and run the batch aggregate SQL, downgrade,
upgrade again.
"""

import asyncio
import contextlib
from collections.abc import Iterator
from typing import Any

import asyncpg
import pytest

from src.config.config_service import config_service
from tests.postgres_harness import (
    connect_throwaway_db,
    drop_throwaway_db,
    in_worker_thread,
    recreate_throwaway_db,
    run_alembic_downgrade,
    run_alembic_upgrade,
)

REVISION = "e5a1c7d93b20"
DOWN_REVISION = "d4f9a2b7c1e3"
THROWAWAY_DB = "creative_studio_batch_id_mig_test"
INDEX = "ix_workflow_runs_workflow_id_batch_id"
WORKFLOW_ID = "wf-batch-mig"

DB_ERRORS = (
    OSError,
    TimeoutError,
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
)

_INSERT_RUN = (
    "INSERT INTO workflow_runs (id, workflow_id, user_id, workspace_id, "
    "status, workflow_snapshot{extra_cols}) VALUES ($1, $2, $3, 1, $4, "
    "'{{}}'::jsonb{extra_vals})"
)


async def _seed_legacy_run() -> None:
    conn = await connect_throwaway_db(THROWAWAY_DB)
    try:
        user_id = await conn.fetchval(
            "INSERT INTO users (email, roles, name, picture) "
            "VALUES ('mig-batch@example.com', ARRAY['user'], 'Mig', '') "
            "RETURNING id"
        )
        await conn.execute(
            "INSERT INTO workflows (id, name, user_id, steps) "
            "VALUES ($1, 'Batch mig', $2, '[]'::jsonb)",
            WORKFLOW_ID,
            user_id,
        )
        await conn.execute(
            _INSERT_RUN.format(extra_cols="", extra_vals=""),
            "legacy-run",
            WORKFLOW_ID,
            user_id,
            "completed",
        )
    finally:
        await conn.close()


async def _write_batch_rows() -> dict[str, Any]:
    conn = await connect_throwaway_db(THROWAWAY_DB)
    try:
        user_id = await conn.fetchval("SELECT id FROM users LIMIT 1")
        insert = _INSERT_RUN.format(extra_cols=", batch_id", extra_vals=", $5")
        await conn.executemany(
            insert,
            [
                ("b1-r1", WORKFLOW_ID, user_id, "completed", "batch-1"),
                ("b1-r2", WORKFLOW_ID, user_id, "queued", "batch-1"),
                ("b1-r3", WORKFLOW_ID, user_id, "completed", "batch-1"),
                ("single", WORKFLOW_ID, user_id, "running", None),
            ],
        )
        grouped = await conn.fetch(
            "SELECT batch_id, status, count(*) AS n FROM workflow_runs "
            "WHERE batch_id IS NOT NULL GROUP BY batch_id, status "
            "ORDER BY status"
        )
        singles = await conn.fetch(
            "SELECT id FROM workflow_runs WHERE batch_id IS NULL ORDER BY id"
        )
        return {
            "grouped": [tuple(row) for row in grouped],
            "singles": [row["id"] for row in singles],
        }
    finally:
        await conn.close()


async def _snapshot() -> dict[str, Any]:
    conn = await connect_throwaway_db(THROWAWAY_DB)
    try:
        columns = await conn.fetch(
            "SELECT column_name, data_type, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_name = 'workflow_runs' AND column_name = 'batch_id'"
        )
        indexes = await conn.fetch(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE tablename = 'workflow_runs'"
        )
        run_ids = await conn.fetch("SELECT id FROM workflow_runs ORDER BY id")
        return {
            "version": await conn.fetchval(
                "SELECT version_num FROM alembic_version"
            ),
            "batch_column": [tuple(row) for row in columns],
            "indexes": {row["indexname"]: row["indexdef"] for row in indexes},
            "run_ids": [row["id"] for row in run_ids],
        }
    finally:
        await conn.close()


def _run_scenario() -> dict[str, Any]:
    snapshots: dict[str, Any] = {}
    run_alembic_upgrade(THROWAWAY_DB, DOWN_REVISION)
    asyncio.run(_seed_legacy_run())

    run_alembic_upgrade(THROWAWAY_DB, REVISION)
    snapshots["upgraded"] = asyncio.run(_snapshot())
    snapshots["batch_rows"] = asyncio.run(_write_batch_rows())

    run_alembic_downgrade(THROWAWAY_DB, DOWN_REVISION)
    snapshots["downgraded"] = asyncio.run(_snapshot())

    run_alembic_upgrade(THROWAWAY_DB, REVISION)
    snapshots["reupgraded"] = asyncio.run(_snapshot())
    return snapshots


@pytest.fixture(name="snapshots", scope="module")
def fixture_snapshots() -> Iterator[dict[str, Any]]:
    """Runs upgrade -> downgrade -> upgrade once and cleans up the DB."""
    if config_service.DB_NAME == THROWAWAY_DB:
        pytest.skip(
            "DB_NAME is the throwaway database; refusing to recreate it."
        )
    in_worker_thread(asyncio.run, recreate_throwaway_db(THROWAWAY_DB))
    try:
        yield in_worker_thread(_run_scenario)
    finally:
        with contextlib.suppress(DB_ERRORS):
            in_worker_thread(asyncio.run, drop_throwaway_db(THROWAWAY_DB))


def test_upgrade_adds_nullable_batch_id_and_index(
    snapshots: dict[str, Any],
) -> None:
    upgraded = snapshots["upgraded"]
    assert upgraded["version"] == REVISION
    assert upgraded["batch_column"] == [
        ("batch_id", "character varying", "YES")
    ]
    assert "(workflow_id, batch_id)" in upgraded["indexes"][INDEX]
    # No backfill: the pre-existing run survives and stays a single run.
    assert upgraded["run_ids"] == ["legacy-run"]


def test_batch_rows_group_and_singles_stay_null(
    snapshots: dict[str, Any],
) -> None:
    rows = snapshots["batch_rows"]
    assert rows["grouped"] == [
        ("batch-1", "completed", 2),
        ("batch-1", "queued", 1),
    ]
    assert rows["singles"] == ["legacy-run", "single"]


def test_downgrade_drops_column_and_index_keeping_runs(
    snapshots: dict[str, Any],
) -> None:
    downgraded = snapshots["downgraded"]
    assert downgraded["version"] == DOWN_REVISION
    assert downgraded["batch_column"] == []
    assert INDEX not in downgraded["indexes"]
    assert len(downgraded["run_ids"]) == 5


def test_reupgrade_after_downgrade_is_repeatable(
    snapshots: dict[str, Any],
) -> None:
    reupgraded = snapshots["reupgraded"]
    assert reupgraded["version"] == REVISION
    assert reupgraded["batch_column"] == [
        ("batch_id", "character varying", "YES")
    ]
    assert INDEX in reupgraded["indexes"]
