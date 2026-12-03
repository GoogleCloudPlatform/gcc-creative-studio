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
"""Real PostgreSQL tests for inviting unregistered users to private workspaces."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
import contextlib
import datetime
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
import pytest

from src.config.config_service import config_service
from src.users.repository.user_repository import UserRepository
from src.users.user_model import UserModel, UserRoleEnum
from src.users.user_service import UserService
from src.workspaces.dto.invite_user_dto import InviteUserDto
from src.workspaces.repository.workspace_repository import WorkspaceRepository
from src.workspaces.schema.workspace_model import (
    WorkspaceRoleEnum,
    WorkspaceScopeEnum,
)
from src.workspaces.workspace_service import WorkspaceService
from tests.factories import make_user, make_workspace, make_workspace_member
from tests.postgres_harness import (
    drop_throwaway_db,
    in_worker_thread,
    make_nullpool_session_factory,
    recreate_throwaway_db,
    run_alembic_upgrade,
)

THROWAWAY_DB = "creative_studio_ws_invite_unreg_test"


@pytest.fixture(scope="module")
def postgres_invite_db() -> Iterator[str]:
    """Creates a throwaway Postgres DB migrated to Alembic head."""
    in_worker_thread(lambda: asyncio.run(recreate_throwaway_db(THROWAWAY_DB)))
    try:
        run_alembic_upgrade(THROWAWAY_DB, "head")
        yield THROWAWAY_DB
    finally:
        with contextlib.suppress(Exception):
            in_worker_thread(
                lambda: asyncio.run(drop_throwaway_db(THROWAWAY_DB))
            )


async def _run_invite_unregistered_and_first_login() -> dict:
    engine, session_factory = make_nullpool_session_factory(THROWAWAY_DB)
    try:
        async with session_factory() as session:
            owner = make_user(
                email="owner@example.com",
                roles=[UserRoleEnum.USER],
                name="Workspace Owner",
            )
            session.add(owner)
            await session.flush()

            private_ws = make_workspace(
                owner_id=owner.id,
                name="Design Private WS",
                scope=WorkspaceScopeEnum.PRIVATE,
            )
            session.add(private_ws)
            await session.flush()
            session.add(
                make_workspace_member(
                    workspace_id=private_ws.id,
                    user_id=owner.id,
                    role=WorkspaceRoleEnum.OWNER,
                )
            )
            await session.commit()

            owner_model = UserModel.model_validate(owner)
            workspace_id = private_ws.id

        # 1. Invite a colleague who has never logged in (mixed case email)
        async with session_factory() as session:
            ws_repo = WorkspaceRepository(db=session)
            user_repo = UserRepository(db=session)
            email_service = MagicMock()
            ws_service = WorkspaceService(
                workspace_repo=ws_repo,
                user_repo=user_repo,
                email_service=email_service,
            )
            with (
                patch.object(config_service, "ALLOWED_EMAILS_STR", ""),
                patch.object(config_service, "ALLOWED_ORGS_STR", ""),
            ):
                invited_ws = await ws_service.invite_user_to_workspace(
                    workspace_id=workspace_id,
                    invite_dto=InviteUserDto(
                        email="New.Colleague@Example.com",
                        role=WorkspaceRoleEnum.EDITOR,
                    ),
                    current_user=owner_model,
                )

        if invited_ws is None:
            return {"invited_ws": None}

        # 2. Simulate the invited user's first OAuth login
        async with session_factory() as session:
            user_repo = UserRepository(db=session)
            user_service = UserService(user_repo=user_repo)
            logged_in_user = await user_service.create_user_if_not_exists(
                email="new.colleague@example.com",
                name="New Colleague",
                picture="https://example.com/avatar.png",
            )

            ws_repo = WorkspaceRepository(db=session)
            ws_service = WorkspaceService(
                workspace_repo=ws_repo,
                user_repo=user_repo,
                email_service=MagicMock(),
            )
            workspaces = await ws_service.list_workspaces_for_user(
                logged_in_user
            )

        return {
            "invited_ws_id": invited_ws.id,
            "email_sent_to": email_service.send_workspace_invitation_email.call_args.kwargs[
                "recipient_email"
            ],
            "logged_in_email": logged_in_user.email,
            "logged_in_name": logged_in_user.name,
            "workspace_roles": {w.id: w.current_user_role for w in workspaces},
            "target_workspace_id": workspace_id,
        }
    finally:
        await engine.dispose()


async def _run_invite_disabled_user() -> HTTPException | None:
    engine, session_factory = make_nullpool_session_factory(THROWAWAY_DB)
    try:
        async with session_factory() as session:
            owner = make_user(
                email="owner-disabled-check@example.com",
                roles=[UserRoleEnum.USER],
                name="Owner",
            )
            disabled = make_user(
                email="disabled-colleague@example.com",
                roles=[UserRoleEnum.USER],
                name="Disabled User",
            )
            disabled.deleted_at = datetime.datetime.now(datetime.UTC)
            session.add_all([owner, disabled])
            await session.flush()

            private_ws = make_workspace(
                owner_id=owner.id,
                name="Private Disabled Check",
                scope=WorkspaceScopeEnum.PRIVATE,
            )
            session.add(private_ws)
            await session.flush()
            session.add(
                make_workspace_member(
                    workspace_id=private_ws.id,
                    user_id=owner.id,
                    role=WorkspaceRoleEnum.OWNER,
                )
            )
            await session.commit()

            owner_model = UserModel.model_validate(owner)
            workspace_id = private_ws.id

        async with session_factory() as session:
            ws_service = WorkspaceService(
                workspace_repo=WorkspaceRepository(db=session),
                user_repo=UserRepository(db=session),
                email_service=MagicMock(),
            )
            try:
                await ws_service.invite_user_to_workspace(
                    workspace_id=workspace_id,
                    invite_dto=InviteUserDto(
                        email="disabled-colleague@example.com",
                        role=WorkspaceRoleEnum.VIEWER,
                    ),
                    current_user=owner_model,
                )
            except HTTPException as exc:
                return exc
            return None
    finally:
        await engine.dispose()


def test_invite_unregistered_user_and_first_login_postgres(postgres_invite_db):
    """Unregistered users can be invited and immediately see the workspace on first login."""
    result = in_worker_thread(
        lambda: asyncio.run(_run_invite_unregistered_and_first_login())
    )
    assert result.get("invited_ws_id") == result.get("target_workspace_id")
    assert result["email_sent_to"] == "new.colleague@example.com"
    assert result["logged_in_email"] == "new.colleague@example.com"
    assert result["logged_in_name"] == "New Colleague"
    assert (
        result["workspace_roles"][result["target_workspace_id"]]
        == WorkspaceRoleEnum.EDITOR
    )


def test_invite_disabled_user_rejected_with_400_postgres(postgres_invite_db):
    """Soft-deleted users cannot be invited or silently reactivated."""
    exc = in_worker_thread(lambda: asyncio.run(_run_invite_disabled_user()))
    assert exc is not None
    assert exc.status_code == 400
    assert "disabled" in exc.detail.lower()
