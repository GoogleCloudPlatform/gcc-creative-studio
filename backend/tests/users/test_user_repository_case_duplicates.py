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
"""PostgreSQL tests for email lookups when emails differ only in case."""

from __future__ import annotations

import datetime
import uuid

import pytest

from src.common import (
    events as _events,
)  # noqa: F401  # registers soft-delete hook
from src.users.repository.user_repository import UserRepository
from src.users.user_model import User
from tests.postgres_harness import (
    drop_throwaway_db,
    make_nullpool_session_factory,
    recreate_throwaway_db,
    run_alembic_upgrade,
)


async def _seed_case_pair(session_factory, older_deleted: bool):
    """Inserts an older `Alice@x.com` and a newer `alice@x.com` row."""
    async with session_factory() as session:
        older = User(email="Alice@x.com", name="Older", roles=["user"])
        if older_deleted:
            older.deleted_at = datetime.datetime.now(datetime.timezone.utc)
        session.add(older)
        await session.flush()
        newer = User(email="alice@x.com", name="Newer", roles=["user"])
        session.add(newer)
        await session.commit()
        return older.id, newer.id


async def _run_case(older_deleted: bool):
    db_name = f"test_user_case_dup_{uuid.uuid4().hex[:10]}"
    await recreate_throwaway_db(db_name)
    engine = None
    try:
        run_alembic_upgrade(db_name, "head")
        engine, session_factory = make_nullpool_session_factory(db_name)
        older_id, newer_id = await _seed_case_pair(
            session_factory, older_deleted
        )
        async with session_factory() as session:
            repo = UserRepository(db=session)
            found = await repo.get_by_email("ALICE@x.com", include_deleted=True)
        return older_id, newer_id, found
    finally:
        if engine is not None:
            await engine.dispose()
        await drop_throwaway_db(db_name)


@pytest.mark.anyio
async def test_lookup_prefers_active_row_over_older_soft_deleted_row():
    """A soft-deleted older account must not shadow an active newer one."""
    older_id, newer_id, found = await _run_case(older_deleted=True)
    assert older_id < newer_id
    assert found is not None
    assert found.id == newer_id
    assert found.deleted_at is None


@pytest.mark.anyio
async def test_lookup_returns_lowest_id_when_both_rows_are_active():
    """With several active case variants the oldest account wins."""
    older_id, newer_id, found = await _run_case(older_deleted=False)
    assert older_id < newer_id
    assert found is not None
    assert found.id == older_id
