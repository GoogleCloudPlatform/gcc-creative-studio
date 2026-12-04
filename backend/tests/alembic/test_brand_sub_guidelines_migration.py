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
"""Integration tests for the Brand Sub-Guidelines migration."""

import asyncio
from collections.abc import Iterator

import asyncpg
import pytest

from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandGuidelineModel,
)
from src.common.schema.media_item_model import JobStatusEnum
from tests.postgres_harness import (
    connect_throwaway_db,
    drop_throwaway_db,
    in_worker_thread,
    make_nullpool_session_factory,
    recreate_throwaway_db,
    run_alembic_downgrade,
    run_alembic_upgrade,
)

REVISION = "e9a1c3f5b7d2"
DOWN_REVISION = "d4e7f1a2b3c5"
THROWAWAY_DB = "creative_studio_brand_sub_guidelines_migration_test"

NEW_COLUMNS = {
    "parent_guideline_id",
    "inheritance_modes",
}


@pytest.fixture(name="throwaway_db")
def fixture_throwaway_db() -> Iterator[str]:
    in_worker_thread(lambda: asyncio.run(recreate_throwaway_db(THROWAWAY_DB)))
    try:
        yield THROWAWAY_DB
    finally:
        in_worker_thread(lambda: asyncio.run(drop_throwaway_db(THROWAWAY_DB)))


def test_brand_sub_guidelines_upgrade_and_downgrade(throwaway_db: str) -> None:
    def _run_scenario() -> None:
        run_alembic_upgrade(throwaway_db, DOWN_REVISION)

        async def _seed_pre_migration() -> tuple[int, int]:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                owner_id = await conn.fetchval(
                    "INSERT INTO users (email, roles, name, picture) "
                    "VALUES ('sub-owner@example.com', ARRAY['user'], 'Owner', '') "
                    "RETURNING id"
                )
                ws_id = await conn.fetchval(
                    "INSERT INTO workspaces (name, owner_id, scope) "
                    "VALUES ('Sub Brand Team', $1, 'private') RETURNING id",
                    owner_id,
                )
                kit_id = await conn.fetchval(
                    "INSERT INTO brand_guidelines "
                    "(name, status, workspace_id, is_default, source_pdf_gcs_uris, color_palette, visual_style_summary) "
                    "VALUES ('Core Brand', 'completed', $1, TRUE, ARRAY['gs://b/core.pdf'], ARRAY['#112233'], 'Minimalist studio') "
                    "RETURNING id",
                    ws_id,
                )
                return int(ws_id), int(kit_id)
            finally:
                await conn.close()

        ws_id, parent_id = asyncio.run(_seed_pre_migration())
        run_alembic_upgrade(throwaway_db, REVISION)

        async def _verify_upgraded_schema() -> None:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                cols = {
                    row["column_name"]
                    for row in await conn.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'brand_guidelines'"
                    )
                }
                assert NEW_COLUMNS.issubset(cols)

                row = await conn.fetchrow(
                    "SELECT parent_guideline_id, inheritance_modes "
                    "FROM brand_guidelines WHERE id = $1",
                    parent_id,
                )
                assert row is not None
                assert row["parent_guideline_id"] is None
                assert row["inheritance_modes"] == "{}"
            finally:
                await conn.close()

        async def _verify_repository() -> None:
            engine, session_factory = make_nullpool_session_factory(
                throwaway_db
            )
            try:
                async with session_factory() as db:
                    repo = BrandGuidelineRepository(db)
                    child = await repo.create(
                        BrandGuidelineModel(
                            name="Holiday Sub-Kit",
                            workspace_id=ws_id,
                            status=JobStatusEnum.COMPLETED,
                            parent_guideline_id=parent_id,
                            inheritance_modes={"color_palette": "extend"},
                            color_palette=["#CC0000"],
                        )
                    )
                    assert child.id is not None
                    assert child.parent_guideline_id == parent_id
                    assert child.inheritance_modes == {
                        "color_palette": "extend"
                    }
                    assert await repo.count_children(parent_id) == 1
                    assert await repo.count_children_by_parent_ids(
                        [parent_id]
                    ) == {parent_id: 1}

                    # RESTRICT FK blocks direct delete while child exists, and CHECK blocks self-parenting
                    conn = await connect_throwaway_db(throwaway_db)
                    try:
                        with pytest.raises(asyncpg.ForeignKeyViolationError):
                            await conn.execute(
                                "DELETE FROM brand_guidelines WHERE id = $1",
                                parent_id,
                            )
                        with pytest.raises(asyncpg.CheckViolationError):
                            await conn.execute(
                                "UPDATE brand_guidelines SET parent_guideline_id = id WHERE id = $1",
                                parent_id,
                            )
                    finally:
                        await conn.close()

                    # Repoint children to replacement parent, then delete old parent cleanly
                    replacement = await repo.create(
                        BrandGuidelineModel(
                            name="Core Brand v2",
                            workspace_id=ws_id,
                            status=JobStatusEnum.COMPLETED,
                            visual_style_summary="Refreshed studio",
                        )
                    )
                    assert replacement.id is not None
                    moved = await repo.repoint_children(
                        parent_id, replacement.id, ws_id
                    )
                    assert moved == 1
                    assert await repo.count_children(parent_id) == 0
                    assert await repo.count_children(replacement.id) == 1
                    await repo.delete(parent_id)
            finally:
                await engine.dispose()

        asyncio.run(_verify_upgraded_schema())
        # Upgrade to head before exercising the current SQLAlchemy ORM model.
        run_alembic_upgrade(throwaway_db, "head")
        asyncio.run(_verify_repository())
        run_alembic_downgrade(throwaway_db, DOWN_REVISION)

        async def _verify_downgraded() -> None:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                cols = {
                    row["column_name"]
                    for row in await conn.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'brand_guidelines'"
                    )
                }
                for col in NEW_COLUMNS:
                    assert col not in cols
            finally:
                await conn.close()

        asyncio.run(_verify_downgraded())

    in_worker_thread(_run_scenario)
