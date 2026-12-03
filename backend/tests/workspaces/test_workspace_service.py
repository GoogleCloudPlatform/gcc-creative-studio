# Copyright 2025 Google LLC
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
"""Tests for Workspace Service."""


import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from src.config.config_service import config_service
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.dto.create_workspace_dto import CreateWorkspaceDto
from src.workspaces.dto.invite_user_dto import InviteUserDto
from src.workspaces.schema.workspace_model import (
    WorkspaceModel,
    WorkspaceRoleEnum,
)
from src.workspaces.workspace_service import WorkspaceService


@pytest.fixture(name="mock_workspace_repo")
def fixture_mock_workspace_repo():
    return AsyncMock()


@pytest.fixture(name="mock_user_repo")
def fixture_mock_user_repo():
    return AsyncMock()


@pytest.fixture(name="mock_email_service")
def fixture_mock_email_service():
    return MagicMock()  # Synchronous service usually


@pytest.fixture(name="workspace_service")
def fixture_workspace_service(
    mock_workspace_repo, mock_user_repo, mock_email_service
):
    return WorkspaceService(
        workspace_repo=mock_workspace_repo,
        user_repo=mock_user_repo,
        email_service=mock_email_service,
    )


class TestCreateWorkspace:
    """Tests for WorkspaceService.create_workspace."""

    @pytest.mark.anyio
    async def test_create_workspace_success(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user,
    ):
        create_dto = CreateWorkspaceDto(name="New Workspace")

        # Mock repo to return the created workspace
        mock_workspace = WorkspaceModel(
            id=1,
            name="New Workspace",
            owner_id=mock_user.id,
        )
        mock_workspace_repo.create.return_value = mock_workspace

        result = await workspace_service.create_workspace(mock_user, create_dto)

        assert result == mock_workspace
        mock_workspace_repo.create.assert_called_once()

        # Verify initial_members was passed correctly
        called_args = mock_workspace_repo.create.call_args[1]
        initial_members = called_args.get("initial_members")
        assert len(initial_members) == 1
        assert initial_members[0].user_id == mock_user.id
        assert initial_members[0].role == WorkspaceRoleEnum.OWNER


class TestInviteUserToWorkspace:
    """Tests for WorkspaceService.invite_user_to_workspace."""

    @pytest.mark.anyio
    async def test_workspace_not_found(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user,
    ):
        mock_workspace_repo.get_by_id.return_value = None
        invite_dto = InviteUserDto(
            email="guest@example.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with pytest.raises(HTTPException) as exc_info:
            await workspace_service.invite_user_to_workspace(
                999, invite_dto, mock_user
            )

        assert exc_info.value.status_code == 404
        assert "Workspace not found" in exc_info.value.detail

    @pytest.mark.anyio
    async def test_forbidden_not_owner_or_admin(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user,
    ):
        # Workspace owned by someone else (ID 99)
        workspace = WorkspaceModel(id=1, name="Test", owner_id=99)
        mock_workspace_repo.get_by_id.return_value = workspace
        invite_dto = InviteUserDto(
            email="guest@example.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with pytest.raises(HTTPException) as exc_info:
            await workspace_service.invite_user_to_workspace(
                1, invite_dto, mock_user
            )

        assert exc_info.value.status_code == 403
        assert "Only the workspace owner" in exc_info.value.detail

    @pytest.mark.anyio
    async def test_invite_unregistered_user_creates_placeholder_and_adds_member(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_email_service,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace

        # User has not logged in yet
        mock_user_repo.get_by_email.return_value = None
        created_placeholder = UserModel(
            id=42,
            email="new.colleague@example.com",
            roles=[UserRoleEnum.USER],
            name="",
            picture="",
        )
        mock_user_repo.create.return_value = created_placeholder

        updated_workspace = WorkspaceModel(
            id=1, name="Test", owner_id=mock_user.id
        )
        mock_workspace_repo.add_member_to_workspace.return_value = (
            updated_workspace
        )

        invite_dto = InviteUserDto(
            email="New.Colleague@Example.com",
            role=WorkspaceRoleEnum.EDITOR,
        )

        with (
            patch.object(config_service, "ALLOWED_EMAILS_STR", ""),
            patch.object(config_service, "ALLOWED_ORGS_STR", ""),
        ):
            result = await workspace_service.invite_user_to_workspace(
                1,
                invite_dto,
                mock_user,
            )

        assert result == updated_workspace
        assert result.current_user_role == WorkspaceRoleEnum.OWNER
        mock_user_repo.get_by_email.assert_called_once_with(
            "new.colleague@example.com", include_deleted=True
        )
        mock_user_repo.create.assert_awaited_once_with(
            {
                "email": "new.colleague@example.com",
                "name": "",
                "picture": "",
                "roles": [UserRoleEnum.USER],
            }
        )
        mock_workspace_repo.add_member_to_workspace.assert_awaited_once()
        added_member = mock_workspace_repo.add_member_to_workspace.call_args[0][
            1
        ]
        assert added_member.user_id == 42
        assert added_member.email == "new.colleague@example.com"
        assert added_member.role == WorkspaceRoleEnum.EDITOR
        mock_email_service.send_workspace_invitation_email.assert_called_once_with(
            recipient_email="new.colleague@example.com",
            inviter_name=mock_user.name,
            workspace_name="Test",
            workspace_id=1,
        )

    @pytest.mark.anyio
    async def test_invite_disabled_user_raises_400(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_email_service,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace
        mock_user_repo.get_by_email.return_value = UserModel(
            id=55,
            email="disabled@example.com",
            roles=[UserRoleEnum.USER],
            name="Disabled User",
            deleted_at=datetime.datetime.now(datetime.UTC),
        )
        invite_dto = InviteUserDto(
            email="disabled@example.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with pytest.raises(HTTPException) as exc_info:
            await workspace_service.invite_user_to_workspace(
                1, invite_dto, mock_user
            )

        assert exc_info.value.status_code == 400
        assert "disabled" in exc_info.value.detail.lower()
        mock_user_repo.create.assert_not_called()
        mock_workspace_repo.add_member_to_workspace.assert_not_called()
        mock_email_service.send_workspace_invitation_email.assert_not_called()

    @pytest.mark.anyio
    async def test_invite_unregistered_user_rejected_outside_allowed_orgs(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace
        mock_user_repo.get_by_email.return_value = None
        invite_dto = InviteUserDto(
            email="outsider@untrusted.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with (
            patch.object(config_service, "ALLOWED_EMAILS_STR", ""),
            patch.object(config_service, "ALLOWED_ORGS_STR", "example.com"),
            pytest.raises(HTTPException) as exc_info,
        ):
            await workspace_service.invite_user_to_workspace(
                1, invite_dto, mock_user
            )

        assert exc_info.value.status_code == 400
        assert "allowed" in exc_info.value.detail.lower()
        mock_user_repo.create.assert_not_called()
        mock_workspace_repo.add_member_to_workspace.assert_not_called()

    @pytest.mark.anyio
    async def test_invite_unregistered_user_allowed_by_allowed_orgs(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_email_service,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace
        mock_user_repo.get_by_email.return_value = None
        mock_user_repo.create.return_value = UserModel(
            id=60,
            email="teammate@example.com",
            roles=[UserRoleEnum.USER],
            name="",
        )
        updated_workspace = WorkspaceModel(
            id=1, name="Test", owner_id=mock_user.id
        )
        mock_workspace_repo.add_member_to_workspace.return_value = (
            updated_workspace
        )
        invite_dto = InviteUserDto(
            email="teammate@example.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with (
            patch.object(config_service, "ALLOWED_EMAILS_STR", ""),
            patch.object(config_service, "ALLOWED_ORGS_STR", "Example.com"),
        ):
            result = await workspace_service.invite_user_to_workspace(
                1, invite_dto, mock_user
            )

        assert result == updated_workspace
        mock_user_repo.create.assert_awaited_once()
        mock_email_service.send_workspace_invitation_email.assert_called_once()

    @pytest.mark.anyio
    async def test_invite_unregistered_user_allowed_by_allowed_emails(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_email_service,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace
        mock_user_repo.get_by_email.return_value = None
        mock_user_repo.create.return_value = UserModel(
            id=61,
            email="partner@external.org",
            roles=[UserRoleEnum.USER],
            name="",
        )
        updated_workspace = WorkspaceModel(
            id=1, name="Test", owner_id=mock_user.id
        )
        mock_workspace_repo.add_member_to_workspace.return_value = (
            updated_workspace
        )
        invite_dto = InviteUserDto(
            email="partner@external.org",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with (
            patch.object(
                config_service, "ALLOWED_EMAILS_STR", "Partner@External.org"
            ),
            patch.object(config_service, "ALLOWED_ORGS_STR", "example.com"),
        ):
            result = await workspace_service.invite_user_to_workspace(
                1, invite_dto, mock_user
            )

        assert result == updated_workspace
        mock_user_repo.create.assert_awaited_once()
        mock_email_service.send_workspace_invitation_email.assert_called_once()

    @pytest.mark.anyio
    async def test_invite_unregistered_user_integrity_error_race_uses_winner(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_email_service,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace
        winner_user = UserModel(
            id=77,
            email="race@example.com",
            roles=[UserRoleEnum.USER],
            name="Race Winner",
        )
        mock_user_repo.get_by_email.side_effect = [None, winner_user]
        mock_user_repo.create.side_effect = IntegrityError(
            "INSERT", {}, Exception("duplicate key")
        )
        updated_workspace = WorkspaceModel(
            id=1, name="Test", owner_id=mock_user.id
        )
        mock_workspace_repo.add_member_to_workspace.return_value = (
            updated_workspace
        )
        invite_dto = InviteUserDto(
            email="race@example.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with (
            patch.object(config_service, "ALLOWED_EMAILS_STR", ""),
            patch.object(config_service, "ALLOWED_ORGS_STR", ""),
        ):
            result = await workspace_service.invite_user_to_workspace(
                1, invite_dto, mock_user
            )

        assert result == updated_workspace
        mock_user_repo.db.rollback.assert_awaited_once()
        assert mock_user_repo.get_by_email.call_count == 2
        mock_workspace_repo.add_member_to_workspace.assert_awaited_once()
        added_member = mock_workspace_repo.add_member_to_workspace.call_args[0][
            1
        ]
        assert added_member.user_id == 77
        mock_email_service.send_workspace_invitation_email.assert_called_once()

    @pytest.mark.anyio
    async def test_invite_unregistered_user_integrity_error_race_disabled_raises_400(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace
        disabled_user = UserModel(
            id=78,
            email="race-disabled@example.com",
            roles=[UserRoleEnum.USER],
            name="Disabled",
            deleted_at=datetime.datetime.now(datetime.UTC),
        )
        mock_user_repo.get_by_email.side_effect = [None, disabled_user]
        mock_user_repo.create.side_effect = IntegrityError(
            "INSERT", {}, Exception("duplicate key")
        )
        invite_dto = InviteUserDto(
            email="race-disabled@example.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        with (
            patch.object(config_service, "ALLOWED_EMAILS_STR", ""),
            patch.object(config_service, "ALLOWED_ORGS_STR", ""),
            pytest.raises(HTTPException) as exc_info,
        ):
            await workspace_service.invite_user_to_workspace(
                1, invite_dto, mock_user
            )

        assert exc_info.value.status_code == 400
        mock_user_repo.db.rollback.assert_awaited_once()
        mock_workspace_repo.add_member_to_workspace.assert_not_called()

    @pytest.mark.anyio
    async def test_success_invite(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user_repo,
        mock_email_service,
        mock_user,
    ):
        workspace = WorkspaceModel(id=1, name="Test", owner_id=mock_user.id)
        mock_workspace_repo.get_by_id.return_value = workspace

        # Mock invited user
        from src.users.user_model import UserModel

        invited_user = UserModel(
            id=2,
            email="guest@example.com",
            roles=[],
            name="Guest",
        )
        mock_user_repo.get_by_email.return_value = invited_user

        updated_workspace = WorkspaceModel(
            id=1, name="Test", owner_id=mock_user.id
        )
        mock_workspace_repo.add_member_to_workspace.return_value = (
            updated_workspace
        )

        invite_dto = InviteUserDto(
            email="guest@example.com",
            role=WorkspaceRoleEnum.VIEWER,
        )

        result = await workspace_service.invite_user_to_workspace(
            1,
            invite_dto,
            mock_user,
        )

        assert result == updated_workspace
        assert result.current_user_role == WorkspaceRoleEnum.OWNER
        mock_workspace_repo.add_member_to_workspace.assert_called_once()
        mock_email_service.send_workspace_invitation_email.assert_called_once()


class TestListWorkspacesForUser:
    """Tests for WorkspaceService.list_workspaces_for_user."""

    @pytest.mark.anyio
    async def test_list_workspaces_combine_lists(
        self,
        workspace_service,
        mock_workspace_repo,
        mock_user,
    ):
        from src.workspaces.schema.workspace_model import (
            WorkspaceRoleEnum,
            WorkspaceScopeEnum,
        )

        personal = WorkspaceModel(
            id=10,
            name="My Workspace",
            owner_id=mock_user.id,
            scope=WorkspaceScopeEnum.PERSONAL,
        )
        w1 = WorkspaceModel(
            id=1,
            name="Private 1",
            owner_id=mock_user.id,
            scope=WorkspaceScopeEnum.PRIVATE,
        )
        w2 = WorkspaceModel(
            id=2,
            name="Public 1",
            owner_id=99,
            scope=WorkspaceScopeEnum.PUBLIC,
        )  # Public, owned by someone else

        mock_workspace_repo.ensure_personal_workspace.return_value = personal
        mock_workspace_repo.find_by_member_id.return_value = [w1]
        mock_workspace_repo.get_all_public_workspaces.return_value = [w2]

        result = await workspace_service.list_workspaces_for_user(mock_user)

        assert len(result) == 3
        assert [w.id for w in result] == [10, 1, 2]
        assert result[0].current_user_role == WorkspaceRoleEnum.OWNER
        assert result[1].current_user_role == WorkspaceRoleEnum.OWNER
        assert result[2].current_user_role == WorkspaceRoleEnum.EDITOR
