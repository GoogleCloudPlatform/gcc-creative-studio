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
"""Integration tests for the Structured Brand Prompt Engine migration."""

import asyncio
from collections.abc import Iterator

import pytest

from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from tests.postgres_harness import (
    connect_throwaway_db,
    drop_throwaway_db,
    in_worker_thread,
    make_nullpool_session_factory,
    recreate_throwaway_db,
    run_alembic_downgrade,
    run_alembic_upgrade,
)

REVISION = "d4e7f1a2b3c5"
DOWN_REVISION = "f2c8d4e6a1b9"
THROWAWAY_DB = "creative_studio_brand_prompt_engine_migration_test"

NEW_COLUMNS = {
    "brand_donts",
    "image_guidance",
    "video_guidance",
    "audio_guidance",
    "copy_guidance",
}


@pytest.fixture(name="throwaway_db")
def fixture_throwaway_db() -> Iterator[str]:
    in_worker_thread(lambda: asyncio.run(recreate_throwaway_db(THROWAWAY_DB)))
    try:
        yield THROWAWAY_DB
    finally:
        in_worker_thread(lambda: asyncio.run(drop_throwaway_db(THROWAWAY_DB)))


def test_structured_brand_prompt_engine_upgrade_and_downgrade(
    throwaway_db: str,
) -> None:
    def _run_scenario() -> None:
        run_alembic_upgrade(throwaway_db, DOWN_REVISION)

        async def _seed_pre_migration() -> int:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                owner_id = await conn.fetchval(
                    "INSERT INTO users (email, roles, name, picture) "
                    "VALUES ('prompt-owner@example.com', ARRAY['user'], 'Owner', '') "
                    "RETURNING id"
                )
                ws_id = await conn.fetchval(
                    "INSERT INTO workspaces (name, owner_id, scope) "
                    "VALUES ('Prompt Brand Team', $1, 'private') RETURNING id",
                    owner_id,
                )
                kit_id = await conn.fetchval(
                    "INSERT INTO brand_guidelines "
                    "(name, status, workspace_id, is_default, source_pdf_gcs_uris, color_palette, visual_style_summary) "
                    "VALUES ('Legacy Brand Kit', 'completed', $1, TRUE, ARRAY['gs://b/legacy.pdf'], ARRAY['#112233'], 'Minimalist studio') "
                    "RETURNING id",
                    ws_id,
                )
                return int(kit_id)
            finally:
                await conn.close()

        legacy_kit_id = asyncio.run(_seed_pre_migration())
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
                    "SELECT brand_donts, image_guidance, video_guidance, audio_guidance, copy_guidance "
                    "FROM brand_guidelines WHERE id = $1",
                    legacy_kit_id,
                )
                assert row is not None
                assert row["brand_donts"] == []
                assert row["image_guidance"] is None
                assert row["video_guidance"] is None
                assert row["audio_guidance"] is None
                assert row["copy_guidance"] is None
            finally:
                await conn.close()

        async def _verify_repository() -> None:
            engine, session_factory = make_nullpool_session_factory(
                throwaway_db
            )
            try:
                async with session_factory() as db:
                    repo = BrandGuidelineRepository(db)
                    updated = await repo.update(
                        legacy_kit_id,
                        {
                            "brand_donts": [
                                "neon colors",
                                "cluttered background",
                            ],
                            "image_guidance": "Warm editorial studio photography.",
                            "video_guidance": "Smooth slow dolly motion.",
                            "audio_guidance": "Acoustic guitar bed.",
                            "copy_guidance": "Short active-voice headlines.",
                        },
                    )
                    assert updated is not None
                    assert updated.brand_donts == [
                        "neon colors",
                        "cluttered background",
                    ]
                    assert (
                        updated.image_guidance
                        == "Warm editorial studio photography."
                    )
                    assert updated.video_guidance == "Smooth slow dolly motion."
                    assert updated.audio_guidance == "Acoustic guitar bed."
                    assert (
                        updated.copy_guidance == "Short active-voice headlines."
                    )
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
