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
"""Fail-closed authorization tests for storyboard media & asset references."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from src.projects.dto.project_dto import (
    ProjectResponse,
    SceneDTO,
    StoryboardCreate,
    StoryboardResponse,
    StoryboardUpdate,
)
from src.projects.project_service import ProjectService
from src.users.user_model import UserModel, UserRoleEnum


def _user(user_id: int = 1) -> UserModel:
    return UserModel(
        id=user_id,
        email=f"u{user_id}@example.com",
        roles=[UserRoleEnum.USER],
        name=f"User {user_id}",
    )


def _project(project_id: int = 50, workspace_id: int = 10) -> ProjectResponse:
    return ProjectResponse(
        id=project_id,
        workspace_id=workspace_id,
        owner_id=1,
        name="Project",
    )


def _make_service():
    storyboard_repo = AsyncMock()
    media_repo = AsyncMock()
    media_repo.db = AsyncMock()
    signer = MagicMock()
    signer.generate_presigned_url.return_value = "https://signed/ok"
    project_repo = AsyncMock()
    project_repo.get_by_id.return_value = _project(50, workspace_id=10)
    project_repo.ensure_default.return_value = _project(50, workspace_id=10)
    project_auth = AsyncMock()
    workspace_auth = AsyncMock()
    agent_session_repo = AsyncMock()
    agent_session_repo.get.return_value = None
    service = ProjectService(
        storyboard_repo=storyboard_repo,
        media_repo=media_repo,
        iam_signer_credentials=signer,
        project_repo=project_repo,
        project_auth=project_auth,
        workspace_auth=workspace_auth,
        agent_session_repo=agent_session_repo,
    )
    return SimpleNamespace(
        service=service,
        storyboard_repo=storyboard_repo,
        media_repo=media_repo,
        signer=signer,
        project_repo=project_repo,
        workspace_auth=workspace_auth,
    )


class TestStoryboardCreateAndUpdateReferenceAuth:
    """Reference checks run before mutations on storyboard create/update."""

    @pytest.mark.anyio
    async def test_create_storyboard_authorizes_bg_music_before_mutation(self):
        ctx = _make_service()
        user = _user(1)

        with patch(
            "src.projects.project_service.ensure_can_reference_inputs",
            new=AsyncMock(
                side_effect=HTTPException(status_code=403, detail="Forbidden")
            ),
        ) as mock_ref_auth:
            with pytest.raises(HTTPException) as exc:
                await ctx.service.create_storyboard(
                    StoryboardCreate(workspace_id=10, bg_music_asset_id=999),
                    user=user,
                )

        assert exc.value.status_code == 403
        mock_ref_auth.assert_awaited_once_with(
            ctx.media_repo.db,
            user,
            media_item_ids={999},
            source_asset_ids=set(),
        )
        ctx.storyboard_repo.create.assert_not_called()
        ctx.storyboard_repo.update.assert_not_called()

    @pytest.mark.anyio
    async def test_update_storyboard_authorizes_all_refs_before_mutation(
        self,
    ):
        ctx = _make_service()
        user = _user(1)
        ctx.storyboard_repo.get_by_id_with_details.return_value = (
            StoryboardResponse(id=14, user_id=1, workspace_id=10, project_id=50)
        )

        update = StoryboardUpdate(
            template_name="Updated",
            bg_music_asset_id=101,
            scenes=[
                {
                    "first_frame_prompt": {
                        "media_item_id": 201,
                        "source_asset_id": 301,
                    },
                    "video_prompt": {
                        "asset_id": 202,
                        "source_asset_id": 302,
                    },
                    "voiceover_prompt": {
                        "media_item_id": 203,
                        "source_asset_id": 303,
                    },
                }
            ],
        )

        with patch(
            "src.projects.project_service.ensure_can_reference_inputs",
            new=AsyncMock(
                side_effect=HTTPException(status_code=403, detail="Forbidden")
            ),
        ) as mock_ref_auth:
            with pytest.raises(HTTPException) as exc:
                await ctx.service.update_storyboard(14, update, user=user)

        assert exc.value.status_code == 403
        mock_ref_auth.assert_awaited_once_with(
            ctx.media_repo.db,
            user,
            media_item_ids={101, 201, 202, 203},
            source_asset_ids={301, 302, 303},
        )
        ctx.storyboard_repo.update.assert_not_called()
        ctx.storyboard_repo.update_storyboard_data.assert_not_called()


class TestStoryboardEnrichAuth:
    """Presigning in _enrich_storyboard fails closed on unauthorized media."""

    @pytest.mark.anyio
    async def test_get_storyboard_with_user_skips_signing_unauthorized_media(
        self,
    ):
        ctx = _make_service()
        user = _user(1)
        ctx.storyboard_repo.get_by_id_with_details.return_value = (
            StoryboardResponse(
                id=14,
                user_id=1,
                workspace_id=10,
                project_id=50,
                scenes=[
                    SceneDTO(
                        id=1,
                        first_frame_media_item_id=401,
                        first_frame_generated_url="https://stale/should-clear",
                    ),
                    SceneDTO(id=2, first_frame_media_item_id=402),
                ],
            )
        )
        ctx.media_repo.get_by_id.side_effect = [
            SimpleNamespace(
                id=401, workspace_id=99, gcs_uris=["gs://b/foreign.png"]
            ),
            SimpleNamespace(
                id=402, workspace_id=10, gcs_uris=["gs://b/allowed.png"]
            ),
        ]

        async def _auth(workspace_id: int, user: UserModel):
            del user
            if workspace_id == 99:
                raise HTTPException(status_code=403, detail="Forbidden")

        ctx.workspace_auth.authorize.side_effect = _auth

        res = await ctx.service.get_storyboard(14, user=user)

        assert res is not None
        assert res.scenes[0].first_frame_generated_url is None
        assert res.scenes[1].first_frame_generated_url == "https://signed/ok"
        ctx.signer.generate_presigned_url.assert_called_once_with(
            "gs://b/allowed.png"
        )

    @pytest.mark.anyio
    async def test_get_storyboard_without_user_fails_closed_cross_workspace(
        self,
    ):
        ctx = _make_service()
        ctx.project_repo.get_by_id.return_value = _project(50, workspace_id=10)
        ctx.storyboard_repo.get_by_id_with_details.return_value = (
            StoryboardResponse(
                id=14,
                user_id=1,
                workspace_id=10,
                project_id=50,
                scenes=[
                    SceneDTO(id=1, first_frame_media_item_id=401),
                    SceneDTO(id=2, first_frame_media_item_id=402),
                ],
            )
        )
        ctx.media_repo.get_by_id.side_effect = [
            SimpleNamespace(
                id=401, workspace_id=99, gcs_uris=["gs://b/foreign.png"]
            ),
            SimpleNamespace(
                id=402, workspace_id=10, gcs_uris=["gs://b/same-ws.png"]
            ),
        ]

        res = await ctx.service.get_storyboard(14)

        assert res is not None
        assert res.scenes[0].first_frame_generated_url is None
        assert res.scenes[1].first_frame_generated_url == "https://signed/ok"
        ctx.signer.generate_presigned_url.assert_called_once_with(
            "gs://b/same-ws.png"
        )

    @pytest.mark.anyio
    async def test_list_storyboards_for_user_passes_user_to_enrichment(self):
        ctx = _make_service()
        user = _user(1)
        ctx.storyboard_repo.find_by_workspace.return_value = [
            StoryboardResponse(
                id=14,
                user_id=1,
                workspace_id=10,
                project_id=50,
                scenes=[SceneDTO(id=1, first_frame_media_item_id=401)],
            )
        ]
        ctx.media_repo.get_by_id.return_value = SimpleNamespace(
            id=401, workspace_id=99, gcs_uris=["gs://b/foreign.png"]
        )

        async def _auth(workspace_id: int, user: UserModel):
            del user
            if workspace_id == 99:
                raise HTTPException(status_code=403, detail="Forbidden")

        ctx.workspace_auth.authorize.side_effect = _auth

        items = await ctx.service.list_storyboards_for_user(user, 10)

        assert len(items) == 1
        assert items[0].scenes[0].first_frame_generated_url is None
        ctx.signer.generate_presigned_url.assert_not_called()
