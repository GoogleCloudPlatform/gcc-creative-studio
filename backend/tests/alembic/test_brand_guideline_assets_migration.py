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
"""Integration tests for the Brand Guideline Visual Assets migration."""

import asyncio
from collections.abc import Iterator

import asyncpg
import pytest

from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandAssetOriginEnum,
    BrandAssetRoleEnum,
    BrandGuidelineAssetModel,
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

REVISION = "f7a9c2e4b8d1"
DOWN_REVISION = "e9a1c3f5b7d2"
THROWAWAY_DB = "creative_studio_brand_guideline_assets_migration_test"

EXPECTED_COLUMNS = {
    "id",
    "guideline_id",
    "gcs_uri",
    "thumbnail_gcs_uri",
    "original_filename",
    "mime_type",
    "role",
    "is_primary_logo",
    "is_pinned",
    "display_order",
    "notes",
    "origin",
    "created_by",
    "created_at",
}


@pytest.fixture(name="throwaway_db")
def fixture_throwaway_db() -> Iterator[str]:
    in_worker_thread(lambda: asyncio.run(recreate_throwaway_db(THROWAWAY_DB)))
    try:
        yield THROWAWAY_DB
    finally:
        in_worker_thread(lambda: asyncio.run(drop_throwaway_db(THROWAWAY_DB)))


def test_brand_guideline_assets_upgrade_and_downgrade(
    throwaway_db: str,
) -> None:
    def _run_scenario() -> None:
        run_alembic_upgrade(throwaway_db, DOWN_REVISION)

        async def _seed_pre_migration() -> tuple[int, int]:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                owner_id = await conn.fetchval(
                    "INSERT INTO users (email, roles, name, picture) "
                    "VALUES ('assets-owner@example.com', ARRAY['user'], 'Owner', '') "
                    "RETURNING id"
                )
                ws_id = await conn.fetchval(
                    "INSERT INTO workspaces (name, owner_id, scope) "
                    "VALUES ('Visual Brand Team', $1, 'private') RETURNING id",
                    owner_id,
                )
                kit_id = await conn.fetchval(
                    "INSERT INTO brand_guidelines "
                    "(name, status, workspace_id, is_default, source_pdf_gcs_uris, color_palette, visual_style_summary) "
                    "VALUES ('Core Brand', 'completed', $1, TRUE, ARRAY['gs://b/core.pdf'], ARRAY['#112233'], 'Minimalist studio') "
                    "RETURNING id",
                    ws_id,
                )
                return int(owner_id), int(kit_id)
            finally:
                await conn.close()

        owner_id, kit_id = asyncio.run(_seed_pre_migration())
        run_alembic_upgrade(throwaway_db, REVISION)

        async def _verify_schema_and_constraints() -> None:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                cols = {
                    row["column_name"]
                    for row in await conn.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'brand_guideline_assets'"
                    )
                }
                assert EXPECTED_COLUMNS.issubset(cols)

                # CHECK constraint rejects primary logo with non-logo role
                with pytest.raises(asyncpg.CheckViolationError):
                    await conn.execute(
                        "INSERT INTO brand_guideline_assets "
                        "(guideline_id, gcs_uri, original_filename, mime_type, role, is_primary_logo, origin) "
                        "VALUES ($1, 'gs://b/p.png', 'p.png', 'image/png', 'product', TRUE, 'upload')",
                        kit_id,
                    )

                # CHECK constraint rejects invalid origin
                with pytest.raises(asyncpg.CheckViolationError):
                    await conn.execute(
                        "INSERT INTO brand_guideline_assets "
                        "(guideline_id, gcs_uri, original_filename, mime_type, role, is_primary_logo, origin) "
                        "VALUES ($1, 'gs://b/o.png', 'o.png', 'image/png', 'logo', FALSE, 'invalid_origin')",
                        kit_id,
                    )

                # Partial unique index enforces at most one primary logo per guideline
                await conn.execute(
                    "INSERT INTO brand_guideline_assets "
                    "(guideline_id, gcs_uri, original_filename, mime_type, role, is_primary_logo, origin) "
                    "VALUES ($1, 'gs://b/logo1.png', 'logo1.png', 'image/png', 'logo', TRUE, 'upload')",
                    kit_id,
                )
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(
                        "INSERT INTO brand_guideline_assets "
                        "(guideline_id, gcs_uri, original_filename, mime_type, role, is_primary_logo, origin) "
                        "VALUES ($1, 'gs://b/logo2.png', 'logo2.png', 'image/png', 'logo', TRUE, 'upload')",
                        kit_id,
                    )
            finally:
                await conn.close()

        async def _verify_repository_and_cascade() -> None:
            engine, session_factory = make_nullpool_session_factory(
                throwaway_db
            )
            try:
                async with session_factory() as db:
                    repo = BrandGuidelineRepository(db)
                    # Creating a new primary logo atomically clears the previous one
                    new_primary = await repo.create_asset(
                        BrandGuidelineAssetModel(
                            guideline_id=kit_id,
                            gcs_uri="gs://b/logo-new.png",
                            thumbnail_gcs_uri="gs://b/logo-new-thumb.webp",
                            original_filename="logo-new.png",
                            mime_type="image/png",
                            role=BrandAssetRoleEnum.LOGO,
                            is_primary_logo=True,
                            display_order=1,
                            notes="Primary wordmark",
                            origin=BrandAssetOriginEnum.UPLOAD,
                            created_by=owner_id,
                        )
                    )
                    assert new_primary.id is not None
                    assets = await repo.list_assets_for_guideline(kit_id)
                    assert len(assets) == 2
                    primaries = [a for a in assets if a.is_primary_logo]
                    assert len(primaries) == 1
                    assert primaries[0].id == new_primary.id

                    # Demoting role away from logo clears is_primary_logo
                    updated = await repo.update_asset(
                        kit_id,
                        new_primary.id,
                        {
                            "role": BrandAssetRoleEnum.PRODUCT.value,
                            "is_primary_logo": False,
                            "is_pinned": True,
                        },
                    )
                    assert updated is not None
                    assert updated.role == BrandAssetRoleEnum.PRODUCT
                    assert updated.is_primary_logo is False
                    assert updated.is_pinned is True
                    assert (
                        await repo.count_uri_references("gs://b/logo-new.png")
                        == 1
                    )

                    # Bulk update & bulk delete round-trip
                    bulk_updated = await repo.bulk_update_assets(
                        kit_id,
                        [new_primary.id],
                        role=BrandAssetRoleEnum.STYLE_REFERENCE.value,
                        is_pinned=False,
                    )
                    assert len(bulk_updated) == 1
                    assert (
                        bulk_updated[0].role
                        == BrandAssetRoleEnum.STYLE_REFERENCE
                    )
                    assert bulk_updated[0].is_pinned is False

                    deleted_rows = await repo.bulk_delete_assets(
                        kit_id, [new_primary.id]
                    )
                    assert len(deleted_rows) == 1
                    assert deleted_rows[0].id == new_primary.id

                    # Deleting parent guideline cascades to brand_guideline_assets
                    await repo.delete(kit_id)
                    assert await repo.list_assets_for_guideline(kit_id) == []
            finally:
                await engine.dispose()

        asyncio.run(_verify_schema_and_constraints())
        run_alembic_upgrade(throwaway_db, "head")
        asyncio.run(_verify_repository_and_cascade())
        run_alembic_downgrade(throwaway_db, DOWN_REVISION)

        async def _verify_downgraded() -> None:
            conn = await connect_throwaway_db(throwaway_db)
            try:
                exists = await conn.fetchval(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'brand_guideline_assets'"
                    ")"
                )
                assert exists is False
            finally:
                await conn.close()

        asyncio.run(_verify_downgraded())

    in_worker_thread(_run_scenario)
