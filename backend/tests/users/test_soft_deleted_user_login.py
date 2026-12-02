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
"""PostgreSQL contract tests for soft-deleted user login behavior."""

from __future__ import annotations

from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
import pytest

from src.common import (
    events as _events,
)  # noqa: F401  # registers soft-delete hook
from src.config.config_service import config_service
from src.database import get_db
from main import app
from src.users.repository.user_repository import UserRepository
from src.users.user_service import UserService
from tests.postgres_harness import (
    drop_throwaway_db,
    make_nullpool_session_factory,
    recreate_throwaway_db,
    run_alembic_upgrade,
)


@pytest.mark.anyio
async def test_soft_deleted_user_login_returns_403_and_restores_cleanly():
    """Soft-deleted users must receive HTTP 403 instead of a 500 SQL crash."""
    db_name = f"test_soft_del_login_{uuid.uuid4().hex[:10]}"
    await recreate_throwaway_db(db_name)
    engine = None
    try:
        run_alembic_upgrade(db_name, "head")
        engine, session_factory = make_nullpool_session_factory(db_name)

        email = "deleted.user@example.com"
        async with session_factory() as session:
            repo = UserRepository(db=session)
            service = UserService(user_repo=repo)
            created = await service.create_user_if_not_exists(
                email=email,
                name="Deleted User",
                picture="",
            )
            assert created.id is not None
            assert await service.delete_user(created.id) is True

        # Default get_by_email must continue to exclude soft-deleted users.
        async with session_factory() as session:
            repo = UserRepository(db=session)
            assert await repo.get_by_email(email) is None

        async def _override_get_db():
            async with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_get_db
        try:
            with (
                patch.object(config_service, "ENVIRONMENT", "local"),
                patch.object(config_service, "ALLOWED_EMAILS_STR", ""),
                patch.object(config_service, "ALLOWED_ORGS_STR", ""),
                patch(
                    "src.auth.auth_guard.auth.verify_id_token",
                    return_value={
                        "email": email,
                        "name": "Deleted User",
                        "picture": "",
                    },
                ),
            ):
                client = TestClient(app)
                response = client.get(
                    "/api/users/me",
                    headers={"Authorization": "Bearer fake-token"},
                )

                assert response.status_code == 403, response.text
                detail = response.json().get("detail", "")
                assert "disabled" in detail.lower()
                assert "unique constraint" not in detail.lower()

                # Admin restores the user; login must succeed again.
                async with session_factory() as session:
                    repo = UserRepository(db=session)
                    service = UserService(user_repo=repo)
                    assert await service.restore_user(created.id) is True

                restored_response = client.get(
                    "/api/users/me",
                    headers={"Authorization": "Bearer fake-token"},
                )
                assert (
                    restored_response.status_code == 200
                ), restored_response.text
                assert restored_response.json()["email"] == email
        finally:
            app.dependency_overrides.pop(get_db, None)
    finally:
        if engine is not None:
            await engine.dispose()
        await drop_throwaway_db(db_name)
