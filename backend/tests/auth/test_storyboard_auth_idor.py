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

import datetime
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

    @pytest.mark.anyio
    async def test_update_storyboard_rejects_string_coercion_bypass_and_bools(
        self,
    ):
        ctx = _make_service()
        user = _user(1)
        ctx.storyboard_repo.get_by_id_with_details.return_value = (
            StoryboardResponse(id=14, user_id=1, workspace_id=10, project_id=50)
        )

        # String-encoded IDs are coerced cleanly BEFORE ensure_can_reference_inputs
        update_str = StoryboardUpdate(
            storyboard={
                "scenes": [
                    {
                        "first_frame_prompt": {
                            "media_item_id": "201",
                            "source_asset_id": "301",
                        },
                        "video_media_item_id": "202",
                        "voiceover_source_asset_id": "302",
                    }
                ]
            }
        )
        with patch(
            "src.projects.project_service.ensure_can_reference_inputs",
            new=AsyncMock(
                side_effect=HTTPException(status_code=403, detail="Forbidden")
            ),
        ) as mock_ref_auth:
            with pytest.raises(HTTPException) as exc:
                await ctx.service.update_storyboard(14, update_str, user=user)
        assert exc.value.status_code == 403
        mock_ref_auth.assert_awaited_once_with(
            ctx.media_repo.db,
            user,
            media_item_ids={201, 202},
            source_asset_ids={301, 302},
        )
        ctx.storyboard_repo.update_storyboard_data.assert_not_called()

        # Boolean IDs must fail closed with 422 rather than coercing True -> 1
        update_bool = StoryboardUpdate(
            scenes=[{"first_frame_prompt": {"media_item_id": True}}]
        )
        with pytest.raises(HTTPException) as exc_bool:
            await ctx.service.update_storyboard(14, update_bool, user=user)
        assert exc_bool.value.status_code == 422
        ctx.storyboard_repo.update_storyboard_data.assert_not_called()

        # None user must fail closed with 403
        with pytest.raises(HTTPException) as exc_no_user:
            await ctx.service.update_storyboard(14, update_str, user=None)
        assert exc_no_user.value.status_code == 403

    @pytest.mark.anyio
    async def test_create_storyboard_extra_scenes_and_flat_keys_checked(self):
        ctx = _make_service()
        user = _user(1)

        create_extra = StoryboardCreate(
            workspace_id=10,
            scenes=[
                {
                    "first_frame_media_item_id": "211",
                    "video_source_asset_id": "311",
                    "voiceover_media_item_id": 212,
                    "voiceover_source_asset_id": 312,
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
                await ctx.service.create_storyboard(create_extra, user=user)
        assert exc.value.status_code == 403
        mock_ref_auth.assert_awaited_once_with(
            ctx.media_repo.db,
            user,
            media_item_ids={211, 212},
            source_asset_ids={311, 312},
        )
        ctx.storyboard_repo.create.assert_not_called()

        create_bool = StoryboardCreate(
            workspace_id=10,
            scenes=[{"first_frame_source_asset_id": True}],
        )
        with pytest.raises(HTTPException) as exc_bool:
            await ctx.service.create_storyboard(create_bool, user=user)
        assert exc_bool.value.status_code == 422
        ctx.storyboard_repo.create.assert_not_called()

        for bad_str in ("++1", "+-42", "--1", "²"):
            create_bad_str = StoryboardCreate(
                workspace_id=10,
                scenes=[{"first_frame_media_item_id": bad_str}],
            )
            with pytest.raises(HTTPException) as exc_bad_str:
                await ctx.service.create_storyboard(create_bad_str, user=user)
            assert exc_bad_str.value.status_code == 422
        ctx.storyboard_repo.create.assert_not_called()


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

    @pytest.mark.anyio
    async def test_enrich_storyboard_skips_soft_deleted_and_missing_project(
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
                        first_frame_generated_url="https://stale/deleted",
                    ),
                ],
            )
        )
        ctx.media_repo.get_by_id.return_value = SimpleNamespace(
            id=401,
            workspace_id=10,
            deleted_at=datetime.datetime.now(datetime.timezone.utc),
            gcs_uris=["gs://b/deleted.png"],
        )

        res = await ctx.service.get_storyboard(14, user=user)
        assert res is not None
        assert res.scenes[0].first_frame_generated_url is None
        ctx.signer.generate_presigned_url.assert_not_called()

        # user=None edge cases: project_id is None, missing project, or bool workspace_id fail closed
        for proj_id, proj_val, media_ws_id in (
            (None, None, 10),
            (50, None, 10),
            (50, _project(50, workspace_id=10), True),
        ):
            ctx2 = _make_service()
            ctx2.project_repo.get_by_id.return_value = proj_val
            ctx2.storyboard_repo.get_by_id_with_details.return_value = (
                StoryboardResponse(
                    id=15,
                    user_id=1,
                    workspace_id=10,
                    project_id=proj_id,
                    scenes=[SceneDTO(id=1, first_frame_media_item_id=402)],
                )
            )
            ctx2.media_repo.get_by_id.return_value = SimpleNamespace(
                id=402, workspace_id=media_ws_id, gcs_uris=["gs://b/item.png"]
            )
            out = await ctx2.service.get_storyboard(15)
            assert out.scenes[0].first_frame_generated_url is None
            ctx2.signer.generate_presigned_url.assert_not_called()

    @pytest.mark.anyio
    async def test_update_storyboard_post_mutation_enrichment_clears_unauthorized_urls(
        self,
    ):
        ctx = _make_service()
        user = _user(1)
        ctx.storyboard_repo.get_by_id_with_details.return_value = (
            StoryboardResponse(id=14, user_id=1, workspace_id=10, project_id=50)
        )
        ctx.storyboard_repo.update_storyboard_data.return_value = (
            StoryboardResponse(
                id=14,
                user_id=1,
                workspace_id=10,
                project_id=50,
                scenes=[
                    SceneDTO(
                        id=1,
                        first_frame_media_item_id=401,
                        first_frame_generated_url="https://stale/secret",
                    )
                ],
            )
        )
        ctx.media_repo.get_by_id.return_value = SimpleNamespace(
            id=401, workspace_id=99, gcs_uris=["gs://b/foreign.png"]
        )
        ctx.workspace_auth.authorize.side_effect = HTTPException(
            status_code=403, detail="Forbidden"
        )

        with patch(
            "src.projects.project_service.ensure_can_reference_inputs",
            new=AsyncMock(return_value={10}),
        ):
            updated = await ctx.service.update_storyboard(
                14, StoryboardUpdate(scenes=[{"topic": "Updated"}]), user=user
            )

        assert updated is not None
        assert updated.scenes[0].first_frame_generated_url is None
        ctx.signer.generate_presigned_url.assert_not_called()
