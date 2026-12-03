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
"""Integration tests for the Brand Guidelines Catalogue migration & Postgres repository."""

import asyncio
from collections.abc import Iterator

import asyncpg
import pytest

from src.brand_guidelines.dto.brand_guideline_search_dto import (
    BrandGuidelineSearchDto,
)
from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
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

REVISION = "f2c8d4e6a1b9"
DOWN_REVISION = "b3d9f7e2a1c6"
THROWAWAY_DB = "creative_studio_brand_catalogue_migration_test"


@pytest.fixture(name="throwaway_db")
def fixture_throwaway_db() -> Iterator[str]:
    in_worker_thread(lambda: asyncio.run(recreate_throwaway_db(THROWAWAY_DB)))
    try:
        yield THROWAWAY_DB
    finally:
        in_worker_thread(lambda: asyncio.run(drop_throwaway_db(THROWAWAY_DB)))


def test_brand_guidelines_catalogue_upgrade_repository_and_downgrade(
    throwaway_db: str,
) -> None:
    def _run_scenario() -> None:
        run_alembic_upgrade(throwaway_db, DOWN_REVISION)

        async def _seed_legacy() -> int:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                owner_id = await conn.fetchval(
                    "INSERT INTO users (email, roles, name, picture) "
                    "VALUES ('brand-owner@example.com', ARRAY['user'], 'Owner', '') "
                    "RETURNING id"
                )
                ws_id = await conn.fetchval(
                    "INSERT INTO workspaces (name, owner_id, scope) "
                    "VALUES ('Brand Team', $1, 'private') RETURNING id",
                    owner_id,
                )
                await conn.execute(
                    "INSERT INTO brand_guidelines (name, status, workspace_id, source_pdf_gcs_uris, color_palette) "
                    "VALUES ('Completed Legacy', 'completed', $1, ARRAY['gs://b/1.pdf'], ARRAY['#112233'])",
                    ws_id,
                )
                await conn.execute(
                    "INSERT INTO brand_guidelines (name, status, workspace_id, source_pdf_gcs_uris, color_palette) "
                    "VALUES ('Processing Legacy', 'processing', $1, ARRAY['gs://b/2.pdf'], ARRAY[]::varchar[])",
                    ws_id,
                )
                return int(ws_id)
            finally:
                await conn.close()

        ws_id = asyncio.run(_seed_legacy())
        run_alembic_upgrade(throwaway_db, REVISION)

        async def _verify_upgraded_schema() -> int:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                cols = {
                    row["column_name"]
                    for row in await conn.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'brand_guidelines'"
                    )
                }
                assert {
                    "description",
                    "category",
                    "tags",
                    "is_default",
                    "created_by",
                }.issubset(cols)

                rows = await conn.fetch(
                    "SELECT id, name, status, is_default, tags FROM brand_guidelines ORDER BY id"
                )
                by_name = {r["name"]: r for r in rows}
                assert by_name["Completed Legacy"]["is_default"] is True
                assert by_name["Processing Legacy"]["is_default"] is False
                assert by_name["Completed Legacy"]["tags"] == []

                # Partial unique index blocks a second default in the same workspace.
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(
                        "INSERT INTO brand_guidelines "
                        "(name, status, workspace_id, is_default, source_pdf_gcs_uris, color_palette) "
                        "VALUES ('Second Default', 'completed', $1, TRUE, ARRAY[]::varchar[], ARRAY[]::varchar[])",
                        ws_id,
                    )

                holiday_id = await conn.fetchval(
                    "INSERT INTO brand_guidelines "
                    "(name, status, workspace_id, is_default, category, description, tags, source_pdf_gcs_uris, color_palette) "
                    "VALUES ('Holiday Kit', 'completed', $1, FALSE, 'Campaign', 'Q4 festive deck', ARRAY['q4', 'winter'], ARRAY[]::varchar[], ARRAY['#FF0000']) "
                    "RETURNING id",
                    ws_id,
                )
                assert holiday_id is not None
                return int(by_name["Completed Legacy"]["id"])
            finally:
                await conn.close()

        legacy_id = asyncio.run(_verify_upgraded_schema())
        # Upgrade to head before exercising the current SQLAlchemy ORM model.
        run_alembic_upgrade(throwaway_db, "head")

        async def _verify_repository() -> None:
            # Exercise real SQLAlchemy BrandGuidelineRepository queries & locked mutations.
            engine, session_factory = make_nullpool_session_factory(
                throwaway_db
            )
            try:
                async with session_factory() as db:
                    repo = BrandGuidelineRepository(db)

                    # Default-first ordering + total count.
                    all_page = await repo.query(
                        BrandGuidelineSearchDto(workspace_id=ws_id, limit=10),
                        workspace_id=ws_id,
                    )
                    assert all_page.count == 3
                    assert all_page.data[0].name == "Completed Legacy"
                    assert all_page.data[0].is_default is True

                    # Category + text search across tags & description.
                    filtered = await repo.query(
                        BrandGuidelineSearchDto(
                            workspace_id=ws_id,
                            q="winter",
                            category="campaign",
                            status=JobStatusEnum.COMPLETED,
                        ),
                        workspace_id=ws_id,
                    )
                    assert filtered.count == 1
                    assert filtered.data[0].name == "Holiday Kit"
                    holiday_kit_id = filtered.data[0].id
                    assert holiday_kit_id is not None

                    # set_default switches atomically under FOR UPDATE workspace lock.
                    switched = await repo.set_default(ws_id, holiday_kit_id)
                    assert switched is not None and switched.is_default is True

                    # set_default_if_none is a no-op when a default already exists.
                    unchanged = await repo.set_default_if_none(ws_id, legacy_id)
                    assert (
                        unchanged is not None and unchanged.is_default is False
                    )

                    # Deleting default + promote_latest_default promotes a COMPLETED kit (never PROCESSING).
                    await repo.delete(holiday_kit_id)
                    promoted = await repo.promote_latest_default(ws_id)
                    assert promoted is not None
                    assert promoted.name == "Completed Legacy"
                    assert promoted.is_default is True

                    # Deleting the last completed kit leaves only PROCESSING -> promote_latest_default returns None.
                    await repo.delete(legacy_id)
                    none_promoted = await repo.promote_latest_default(ws_id)
                    assert none_promoted is None
            finally:
                await engine.dispose()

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
                assert "is_default" not in cols
                assert "category" not in cols
                assert "description" not in cols
                assert "tags" not in cols
                assert "created_by" not in cols
            finally:
                await conn.close()

        asyncio.run(_verify_downgraded())

    in_worker_thread(_run_scenario)
