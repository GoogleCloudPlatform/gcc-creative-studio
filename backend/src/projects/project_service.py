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

import asyncio
import logging
from typing import Any

from fastapi import Depends, HTTPException, status
from src.agents.agent_session_repository import AgentSessionRepository
from src.projects.project_auth_guard import ProjectAuth
from src.projects.project_repository import (
    ProjectRepository,
    StoryboardRepository,
)
from src.images.repository.media_item_repository import MediaRepository
from src.auth.iam_signer_credentials_service import IamSignerCredentials
from src.projects.dto.project_dto import (
    ProjectCreate,
    ProjectResponse,
    StoryboardResponse,
    StoryboardCreateResponse,
    StoryboardCreate,
    StoryboardUpdate,
    SceneDTO,
)
from src.users.user_model import UserModel
from src.workspaces.generation_workspace import (
    ensure_can_reference_inputs,
    is_asset_deleted,
)
from src.workspaces.workspace_auth_guard import WorkspaceAuth

logger = logging.getLogger(__name__)

DEFAULT_PROJECT_DELETE_DETAIL = "The default project cannot be deleted."


def _add_positive_int(target: set[int], value: Any) -> None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        target.add(value)


def _collect_storyboard_refs(
    bg_music_asset_id: Any = None,
    scenes_data: list[dict[str, Any]] | None = None,
) -> tuple[set[int], set[int]]:
    """Collects referenced media item and source asset IDs from storyboards."""
    media_item_ids: set[int] = set()
    source_asset_ids: set[int] = set()
    _add_positive_int(media_item_ids, bg_music_asset_id)
    for scene_data in scenes_data or ():
        if not isinstance(scene_data, dict):
            continue
        for prompt_key in (
            "first_frame_prompt",
            "video_prompt",
            "voiceover_prompt",
        ):
            prompt = scene_data.get(prompt_key)
            if isinstance(prompt, dict):
                _add_positive_int(media_item_ids, prompt.get("media_item_id"))
                _add_positive_int(media_item_ids, prompt.get("asset_id"))
                _add_positive_int(
                    source_asset_ids, prompt.get("source_asset_id")
                )
        for media_key in (
            "first_frame_media_item_id",
            "video_media_item_id",
            "voiceover_media_item_id",
        ):
            _add_positive_int(media_item_ids, scene_data.get(media_key))
        for asset_key in (
            "first_frame_source_asset_id",
            "video_source_asset_id",
            "voiceover_source_asset_id",
        ):
            _add_positive_int(source_asset_ids, scene_data.get(asset_key))
    return media_item_ids, source_asset_ids


class ProjectService:
    """Service for the Project aggregate: projects and their storyboards."""

    def __init__(
        self,
        storyboard_repo: StoryboardRepository = Depends(),
        media_repo: MediaRepository = Depends(),
        iam_signer_credentials: IamSignerCredentials = Depends(),
        project_repo: ProjectRepository = Depends(),
        project_auth: ProjectAuth = Depends(),
        workspace_auth: WorkspaceAuth = Depends(),
        agent_session_repo: AgentSessionRepository = Depends(),
    ):
        self.storyboard_repo = storyboard_repo
        self.media_repo = media_repo
        self.iam_signer_credentials = iam_signer_credentials
        self.project_repo = project_repo
        self.project_auth = project_auth
        self.workspace_auth = workspace_auth
        self.agent_session_repo = agent_session_repo

    # --- Projects -------------------------------------------------------

    async def list_projects(
        self, user: UserModel, workspace_id: int
    ) -> list[ProjectResponse]:
        """The caller's own projects in a workspace (owner-only feature)."""
        await self.workspace_auth.authorize(
            workspace_id=workspace_id, user=user
        )
        return await self.project_repo.list_for_owner(workspace_id, user.id)

    async def ensure_default_project(
        self, user: UserModel, workspace_id: int
    ) -> ProjectResponse:
        """The caller's default project in a workspace, created on demand."""
        await self.workspace_auth.authorize_write(
            workspace_id=workspace_id, user=user
        )
        project = await self.project_repo.ensure_default(workspace_id, user.id)
        return await self.project_repo.get_summary(project.id) or project

    async def create_project(
        self, user: UserModel, project_create: ProjectCreate
    ) -> ProjectResponse:
        await self.workspace_auth.authorize_write(
            workspace_id=project_create.workspace_id, user=user
        )
        return await self.project_repo.create_project(
            project_create.workspace_id, user.id, project_create.name
        )

    async def get_project(
        self, user: UserModel, project_id: int
    ) -> ProjectResponse:
        await self.project_auth.authorize(project_id, user)
        project = await self.project_repo.get_summary(project_id)
        if project is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Project with ID '{project_id}' not found.",
            )
        return project

    async def rename_project(
        self, user: UserModel, project_id: int, name: str
    ) -> ProjectResponse:
        await self.project_auth.authorize(project_id, user, write=True)
        await self.project_repo.update(project_id, {"name": name})
        return await self.get_project(user, project_id)

    async def prepare_project_delete(
        self, user: UserModel, project_id: int
    ) -> dict[str, str]:
        """Authorizes deleting a project and returns its chats as
        ``{session_id: app_name}``.

        The first step of a delete: it runs before the agent sessions are
        removed, so a refused delete leaves everything intact.
        """
        await self._authorize_project_delete(user, project_id)
        return await self.agent_session_repo.app_names_for_project(project_id)

    async def delete_project(self, user: UserModel, project_id: int) -> None:
        """Deletes the project and, through ON DELETE CASCADE, its chats'
        registry rows, storyboards (and scenes) and timelines (and clips).

        Authorizes again, so the destructive step is safe on its own. The
        agent sessions live outside the database: the caller removes them
        first (see ``prepare_project_delete``).
        """
        await self._authorize_project_delete(user, project_id)
        await self.project_repo.delete(project_id)

    async def _authorize_project_delete(
        self, user: UserModel, project_id: int
    ) -> ProjectResponse:
        """Owner-only (``ProjectAuth``), and never the default project (409).

        Deleting the default project only threw its content away:
        ``ensure_default`` re-creates an empty one on the next agent save,
        chat listing or Workbench visit.
        """
        project = await self.project_auth.authorize(
            project_id, user, write=True
        )
        if project.is_default:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=DEFAULT_PROJECT_DELETE_DETAIL,
            )
        return project

    async def resolve_project_from_child(
        self,
        user: UserModel,
        session_id: str | None = None,
        storyboard_id: int | None = None,
        timeline_id: int | None = None,
    ) -> ProjectResponse:
        """The project that owns a deep-linked chat, storyboard or timeline.

        Exactly one id must be given. Each id type is looked up in its own
        table, so ids that collide across tables cannot match the wrong
        project.
        """
        provided = [
            value
            for value in (session_id, storyboard_id, timeline_id)
            if value not in (None, "")
        ]
        if len(provided) != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Provide exactly one of session_id, storyboard_id or "
                    "timeline_id."
                ),
            )
        if session_id:
            row = await self.agent_session_repo.get(session_id)
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="This chat is not registered in any project.",
                )
            if row.user_id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not have permission to access this chat.",
                )
            project_id = row.project_id
        elif storyboard_id is not None:
            owner = await self.storyboard_repo.get_owner_and_project(
                storyboard_id
            )
            if owner is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Storyboard not found",
                )
            if owner[0] != user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Not authorized to access this storyboard",
                )
            project_id = owner[1]
        else:
            exists, project_id = await self.project_repo.get_timeline_project(
                timeline_id  # type: ignore[arg-type]
            )
            if not exists or project_id is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Timeline not found",
                )
        return await self.get_project(user, project_id)

    async def authorize_storyboard(
        self, user: UserModel, storyboard_id: int, *, write: bool = False
    ) -> ProjectResponse:
        """The project of a storyboard ``user`` owns (404/403 otherwise)."""
        owner = await self.storyboard_repo.get_owner_and_project(storyboard_id)
        if owner is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Storyboard not found",
            )
        if owner[0] != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to use this storyboard",
            )
        if write:
            return await self.project_auth.authorize(owner[1], user, write=True)
        return await self.project_auth.authorize(owner[1], user)

    async def resolve_project_for_write(
        self,
        user: UserModel,
        workspace_id: int | None,
        project_id: int | None = None,
        storyboard_id: int | None = None,
        session_id: str | None = None,
    ) -> ProjectResponse:
        """Picks the project a new storyboard, timeline or chat belongs to.

        Priority: the storyboard's project, then an explicit ``project_id``,
        then the chat's registered project (Izumi only ever sends
        ``session_id``), then the user's default project. Ownership and
        workspace access are enforced on every path. ``workspace_id`` may be
        None only when a storyboard or project already determines the
        workspace.

        An unregistered ``session_id`` is never adopted here: it comes from
        the client and proves nothing about who owns the chat, so adopting
        it let a caller claim (then delete) another user's chat. The
        user-scoped ``list_sessions`` adopts it into the same default project.
        """
        if storyboard_id is not None:
            return await self.authorize_storyboard(
                user, storyboard_id, write=True
            )

        if project_id is not None:
            project = await self.project_auth.authorize(
                project_id, user, write=True
            )
            if (
                workspace_id is not None
                and project.workspace_id != workspace_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="The project belongs to another workspace.",
                )
            return project

        if workspace_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A numeric workspace_id is required.",
            )

        if session_id:
            row = await self.agent_session_repo.get(session_id)
            if row is not None:
                if row.user_id != user.id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Not authorized to use this chat",
                    )
                if row.workspace_id == workspace_id:
                    return await self.project_auth.authorize(
                        row.project_id, user, write=True
                    )
                logger.warning(
                    "[Projects] session_id=%s is registered in workspace %s "
                    "but was used in workspace %s; using that workspace's "
                    "default project",
                    session_id,
                    row.workspace_id,
                    workspace_id,
                )

        await self.workspace_auth.authorize_write(
            workspace_id=workspace_id, user=user
        )
        return await self.project_repo.ensure_default(workspace_id, user.id)

    # --- Storyboards ----------------------------------------------------

    async def _enrich_storyboard(  # hygiene: allow-dynamic-attr (optional user preserves agent_service/unit-test compat)
        self,
        storyboard: StoryboardResponse,
        user: UserModel | None = None,
    ):
        """Enriches a storyboard with presigned URLs after workspace auth checks."""
        authorized_workspaces: dict[int, bool] = {}
        project_ws_loaded = False
        project_ws_id: int | None = None

        async def _can_sign_media(media_ws_id: Any) -> bool:
            nonlocal project_ws_loaded, project_ws_id
            if not isinstance(media_ws_id, int) or isinstance(
                media_ws_id, bool
            ):
                return False
            if user is not None:
                if media_ws_id not in authorized_workspaces:
                    try:
                        await self.workspace_auth.authorize(
                            workspace_id=media_ws_id, user=user
                        )
                        authorized_workspaces[media_ws_id] = True
                    except HTTPException:
                        authorized_workspaces[media_ws_id] = False
                return authorized_workspaces[media_ws_id]

            if not project_ws_loaded:
                project_ws_loaded = True
                if storyboard.project_id is not None:
                    project = await self.project_repo.get_by_id(
                        storyboard.project_id
                    )
                    candidate = (
                        project.workspace_id if project is not None else None
                    )
                    if isinstance(candidate, int) and not isinstance(
                        candidate, bool
                    ):
                        project_ws_id = candidate
            return project_ws_id is not None and media_ws_id == project_ws_id

        for scene in storyboard.scenes:
            if scene.first_frame_media_item_id:
                media_item = await self.media_repo.get_by_id(
                    scene.first_frame_media_item_id
                )
                if (
                    not media_item
                    or is_asset_deleted(media_item)
                    or not media_item.gcs_uris
                ):
                    scene.first_frame_generated_url = None
                    continue
                if not await _can_sign_media(media_item.workspace_id):
                    scene.first_frame_generated_url = None
                    continue
                gcs_uri = media_item.gcs_uris[0]
                presigned_url = await asyncio.to_thread(
                    self.iam_signer_credentials.generate_presigned_url,
                    gcs_uri,
                )
                scene.first_frame_generated_url = presigned_url

    async def create_storyboard(
        self,
        storyboard_create: StoryboardCreate,
        user: UserModel,
        reuse_session_record: bool = False,
    ) -> StoryboardCreateResponse:
        """Creates a storyboard record in its project.

        With ``reuse_session_record`` (the agent's create path) a session that
        already owns a storyboard gets that record back, with the scalar
        fields refreshed, instead of a second one: Izumi re-creates its
        storyboard on every pipeline restart and would otherwise leave the
        Workbench pointing at a stale record. That record is authorized
        first, like the by-id routes (owner, then ``ProjectAuth``): any
        signed-in caller can send the agent header, so a member removed
        from a private workspace could otherwise keep reading and editing
        their storyboards in it.

        A new record's project comes from ``resolve_project_for_write``.
        Izumi sends no ``project_id``, so the chat's registered project is
        used.
        """
        extra_scenes = (
            storyboard_create.model_extra.get("scenes")
            if storyboard_create.model_extra
            else None
        )
        media_ids, asset_ids = _collect_storyboard_refs(
            bg_music_asset_id=storyboard_create.bg_music_asset_id,
            scenes_data=(
                extra_scenes if isinstance(extra_scenes, list) else None
            ),
        )
        await ensure_can_reference_inputs(
            self.media_repo.db,
            user,
            media_item_ids=media_ids,
            source_asset_ids=asset_ids,
        )
        data = storyboard_create.model_dump()
        data["user_id"] = user.id
        session_id = storyboard_create.session_id
        if reuse_session_record and session_id:
            existing = await self.storyboard_repo.find_latest_by_session(
                storyboard_create.workspace_id, session_id, user.id
            )
            if existing:
                await self.authorize_storyboard(user, existing.id, write=True)
                scalar_updates = {
                    key: data[key]
                    for key in (
                        "template_name",
                        "bg_music_description",
                        "bg_music_asset_id",
                    )
                    if data.get(key) is not None
                }
                if scalar_updates:
                    await self.storyboard_repo.update(
                        existing.id, scalar_updates
                    )
                    existing = existing.model_copy(update=scalar_updates)
                return existing
        project = await self.resolve_project_for_write(
            user,
            storyboard_create.workspace_id,
            project_id=storyboard_create.project_id,
            session_id=session_id,
        )
        data["project_id"] = project.id
        return await self.storyboard_repo.create(data)

    async def get_storyboard(  # hygiene: allow-dynamic-attr (optional user preserves agent_service/unit-test compat)
        self,
        storyboard_id: int,
        user: UserModel | None = None,
    ) -> StoryboardResponse | None:
        storyboard = await self.storyboard_repo.get_by_id_with_details(
            storyboard_id
        )
        if storyboard:
            await self._enrich_storyboard(storyboard, user=user)
        return storyboard

    async def list_storyboards(  # hygiene: allow-dynamic-attr (optional user/user_id preserves agent_service/unit-test compat)
        self,
        workspace_id: int,
        session_id: str | None = None,
        user_id: int | None = None,
        user: UserModel | None = None,
    ) -> list[StoryboardResponse]:
        storyboards = await self.storyboard_repo.find_by_workspace(
            workspace_id, session_id, user_id
        )
        for sb in storyboards:
            await self._enrich_storyboard(sb, user=user)
        return storyboards

    async def list_storyboards_for_user(
        self,
        user: UserModel,
        workspace_id: int,
        session_id: str | None = None,
    ) -> list[StoryboardResponse]:
        """``GET /api/storyboards``: the caller's own storyboards only.

        The workspace is authorized first. Before this, any signed-in user
        could list another workspace's storyboards, presigned URLs included.
        """
        await self.workspace_auth.authorize(
            workspace_id=workspace_id, user=user
        )
        return await self.list_storyboards(
            workspace_id, session_id, user.id, user=user
        )

    async def update_storyboard(  # hygiene: allow-dynamic-attr (optional user preserves unit-test compat)
        self,
        storyboard_id: int,
        storyboard_update: StoryboardUpdate,
        user: UserModel | None = None,
    ) -> StoryboardResponse | None:
        storyboard = await self.storyboard_repo.get_by_id_with_details(
            storyboard_id
        )
        if not storyboard:
            return None

        scenes_data = storyboard_update.scenes

        if storyboard_update.storyboard is not None:
            if scenes_data is None:
                scenes_data = storyboard_update.storyboard.get("scenes")

        if user is not None:
            media_ids, asset_ids = _collect_storyboard_refs(
                bg_music_asset_id=storyboard_update.bg_music_asset_id,
                scenes_data=scenes_data,
            )
            await ensure_can_reference_inputs(
                self.media_repo.db,
                user,
                media_item_ids=media_ids,
                source_asset_ids=asset_ids,
            )

        if storyboard_update.template_name is not None:
            await self.storyboard_repo.update(
                storyboard_id,
                {"template_name": storyboard_update.template_name},
            )

        if storyboard_update.bg_music_asset_id is not None:
            await self.storyboard_repo.update(
                storyboard_id,
                {"bg_music_asset_id": storyboard_update.bg_music_asset_id},
            )

        if (
            scenes_data is not None
            or storyboard_update.bg_music_description is not None
        ):
            scenes_dto = None
            if scenes_data is not None:
                scenes_dto = []
                for idx, scene_data in enumerate(scenes_data):
                    first_frame_media_item_id = scene_data.get(
                        "first_frame_prompt", {}
                    ).get("media_item_id", None) or scene_data.get(
                        "first_frame_prompt", {}
                    ).get(
                        "asset_id"
                    )

                    video_media_item_id = scene_data.get(
                        "video_prompt", {}
                    ).get("media_item_id", None) or scene_data.get(
                        "video_prompt", {}
                    ).get(
                        "asset_id"
                    )

                    voiceover_media_item_id = scene_data.get(
                        "voiceover_prompt", {}
                    ).get("media_item_id", None) or scene_data.get(
                        "voiceover_prompt", {}
                    ).get(
                        "asset_id"
                    )

                    raw_scene_id = scene_data.get("scene_id")
                    scenes_dto.append(
                        SceneDTO(
                            scene_id=(
                                str(raw_scene_id)
                                if raw_scene_id not in (None, "")
                                else None
                            ),
                            order=idx,
                            topic=scene_data.get("topic"),
                            duration_seconds=scene_data.get("duration_seconds"),
                            first_frame_description=scene_data.get(
                                "first_frame_prompt", {}
                            ).get("description"),
                            first_frame_media_item_id=first_frame_media_item_id,
                            first_frame_source_asset_id=scene_data.get(
                                "first_frame_prompt", {}
                            ).get("source_asset_id"),
                            video_description=scene_data.get(
                                "video_prompt", {}
                            ).get("description"),
                            video_duration_seconds=scene_data.get(
                                "video_prompt", {}
                            ).get("duration_seconds"),
                            video_media_item_id=video_media_item_id,
                            video_source_asset_id=scene_data.get(
                                "video_prompt", {}
                            ).get("source_asset_id"),
                            video_generated_url=scene_data.get(
                                "video_prompt", {}
                            ).get("generated_url"),
                            voiceover_text=scene_data.get(
                                "voiceover_prompt", {}
                            ).get("text"),
                            voiceover_gender=scene_data.get(
                                "voiceover_prompt", {}
                            ).get("gender"),
                            voiceover_description=scene_data.get(
                                "voiceover_prompt", {}
                            ).get("description"),
                            voiceover_media_item_id=voiceover_media_item_id,
                            voiceover_source_asset_id=scene_data.get(
                                "voiceover_prompt", {}
                            ).get("source_asset_id"),
                            transition_type=scene_data.get(
                                "transition_hints", {}
                            ).get("type"),
                            transition_duration=scene_data.get(
                                "transition_hints", {}
                            ).get("duration"),
                            audio_ambient_description=scene_data.get(
                                "audio_hints", {}
                            ).get("ambient_sound"),
                            audio_sfx_description=scene_data.get(
                                "audio_hints", {}
                            ).get("sfx"),
                        )
                    )

            updated_storyboard = (
                await self.storyboard_repo.update_storyboard_data(
                    storyboard_id=storyboard_id,
                    bg_music_description=storyboard_update.bg_music_description,
                    scenes=scenes_dto,
                )
            )
            if updated_storyboard:
                await self._enrich_storyboard(updated_storyboard, user=user)
            return updated_storyboard

        refreshed = await self.storyboard_repo.get_by_id_with_details(
            storyboard_id
        )
        if refreshed:
            await self._enrich_storyboard(refreshed, user=user)
        return refreshed

    async def assign_scene_ids(
        self,
        storyboard_id: int,
        scenes: list[SceneDTO],
        scene_ids: list[str],
    ) -> dict[int, str]:
        """Stamps the agent's stable identities onto freshly saved scene rows.

        ``scene_ids`` is what the session sync resolved, one per scene in
        display order. Rows that already carry their id are left alone; the
        others are written and the DTOs patched in place, so the response
        the Workbench adopts carries them and the next edit matches by
        identity. Returns ``{row_id: scene_id}`` of what was written.
        """
        if len(scene_ids) != len(scenes):
            return {}
        assignments: dict[int, str] = {}
        for scene, scene_id in zip(scenes, scene_ids):
            if scene.id is None or not scene_id or scene.scene_id == scene_id:
                continue
            assignments[scene.id] = scene_id
        if not assignments:
            return {}
        await self.storyboard_repo.set_scene_ids(storyboard_id, assignments)
        for scene in scenes:
            if scene.id in assignments:
                scene.scene_id = assignments[scene.id]
        return assignments

    async def delete_storyboard(self, storyboard_id: int):
        await self.storyboard_repo.delete(storyboard_id)
