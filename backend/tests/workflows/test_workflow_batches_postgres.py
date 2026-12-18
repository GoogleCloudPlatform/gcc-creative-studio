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
"""Real-Postgres tests for batch grouping in WorkflowRunRepository."""

import asyncio
import contextlib
import datetime
from collections.abc import Iterator

import asyncpg
import pytest
from sqlalchemy import text

from src.workflows.repository.workflow_run_repository import (
    WorkflowRunRepository,
)
from tests.postgres_harness import (
    drop_throwaway_db,
    in_worker_thread,
    make_nullpool_session_factory,
    recreate_throwaway_db,
    run_alembic_upgrade,
)

THROWAWAY_DB = "creative_studio_wf_batches_test"
WF = "wf-batches"
DB_ERRORS = (
    OSError,
    TimeoutError,
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
)
T0 = datetime.datetime(2026, 12, 1, 10, tzinfo=datetime.UTC)


@pytest.fixture(name="pg_db", scope="module")
def fixture_pg_db() -> Iterator[None]:
    """Creates and migrates an ephemeral Postgres DB."""
    in_worker_thread(asyncio.run, recreate_throwaway_db(THROWAWAY_DB))
    try:
        run_alembic_upgrade(THROWAWAY_DB, "head")
        yield
    finally:
        with contextlib.suppress(DB_ERRORS):
            in_worker_thread(asyncio.run, drop_throwaway_db(THROWAWAY_DB))


# (run id, owner key, workspace, status, batch, minutes after T0)
RUNS = [
    ("old-b1", "me", 1, "completed", "b-old", 0),
    ("old-b2", "me", 1, "needs_attention", "b-old", 1),
    ("new-b1", "me", 1, "queued", "b-new", 10),
    ("new-b2-ws2", "me", 2, "running", "b-new", 10),
    ("single", "me", 1, "completed", None, 5),
    ("other-user", "them", 1, "completed", "b-theirs", 20),
]


async def _seed(session) -> dict[str, int]:
    users = {}
    for key in ("me", "them"):
        users[key] = (
            await session.execute(
                text(
                    "INSERT INTO users (email, roles, name, picture) "
                    "VALUES (:e, ARRAY['user'], :e, '') RETURNING id"
                ),
                {"e": f"{key}@example.com"},
            )
        ).scalar_one()
    await session.execute(
        text(
            "INSERT INTO workflows (id, name, user_id, steps) "
            "VALUES (:id, 'wf', :u, '[]'::jsonb)"
        ),
        {"id": WF, "u": users["me"]},
    )
    for run_id, owner, ws, status, batch, minutes in RUNS:
        at = T0 + datetime.timedelta(minutes=minutes)
        await session.execute(
            text(
                "INSERT INTO workflow_runs (id, workflow_id, user_id, "
                "workspace_id, status, workflow_snapshot, started_at, "
                "queued_at, batch_id) VALUES (:id, :wf, :u, :ws, :st, "
                "'{}'::jsonb, :at, :at, :b)"
            ),
            {
                "id": run_id,
                "wf": WF,
                "u": users[owner],
                "ws": ws,
                "st": status,
                "at": at,
                "b": batch,
            },
        )
    await session.commit()
    return users


@pytest.mark.anyio
async def test_postgres_batches_scoping_paging_and_run_filters(pg_db):
    _ = pg_db

    async def _run() -> None:
        engine, session_factory = make_nullpool_session_factory(THROWAWAY_DB)
        try:
            async with session_factory() as session:
                users = await _seed(session)
                repo = WorkflowRunRepository(session)
                me = users["me"]

                batches, total = await repo.list_batches(
                    WF, user_id=me, workspace_id=1
                )
                # Other user's batch excluded; newest batch first.
                assert total == 2
                assert [b.batch_id for b in batches] == ["b-new", "b-old"]
                # Workspace 2's run of b-new is not counted in workspace 1.
                assert batches[0].status_counts == {"queued": 1}
                assert batches[1].status_counts == {
                    "completed": 1,
                    "needs_attention": 1,
                }
                assert batches[1].submitted_at == T0

                page1, _ = await repo.list_batches(
                    WF, user_id=me, workspace_id=1, limit=1
                )
                page2, _ = await repo.list_batches(
                    WF, user_id=me, workspace_id=1, limit=1, offset=1
                )
                assert [b.batch_id for b in page1 + page2] == [
                    "b-new",
                    "b-old",
                ]

                ws2, ws2_total = await repo.list_batches(
                    WF, user_id=me, workspace_id=2
                )
                assert ws2_total == 1
                assert ws2[0].status_counts == {"running": 1}

                theirs, theirs_total = await repo.list_batches(
                    WF, user_id=me, workspace_id=1, batch_id="b-theirs"
                )
                assert (theirs, theirs_total) == ([], 0)

                singles, singles_total = await repo.list_by_workflow(
                    WF, user_id=me, workspace_id=1, single_only=True
                )
                assert singles_total == 1
                assert [r.id for r in singles] == ["single"]

                in_batch, in_batch_total = await repo.list_by_workflow(
                    WF, user_id=me, workspace_id=1, batch_id="b-old"
                )
                assert in_batch_total == 2
                assert {r.id for r in in_batch} == {"old-b1", "old-b2"}
                assert all(r.batch_id == "b-old" for r in in_batch)

                everything, all_total = await repo.list_by_workflow(
                    WF, user_id=me, workspace_id=1
                )
                assert all_total == 4
                assert len(everything) == 4
        finally:
            await engine.dispose()

    in_worker_thread(asyncio.run, _run())
