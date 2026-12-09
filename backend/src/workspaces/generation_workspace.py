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
"""Resolves private-first output workspaces and validates input references."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
import datetime
import logging
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.brand_guidelines.schema.brand_guideline_model import BrandGuideline
from src.common.schema.media_item_model import JobStatusEnum, MediaItem
from src.folders.output_folder import (
    OUTPUT_FOLDER_NOT_FOUND_DETAIL,
    resolve_output_folder_id,
)
from src.folders.repository.folder_repository import FolderRepository
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    SourceAsset,
)
from src.users.user_model import UserModel
from src.workspaces.repository.workspace_repository import WorkspaceRepository
from src.workspaces.schema.workspace_model import WorkspaceScopeEnum
from src.workspaces.workspace_auth_guard import WorkspaceAuth

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class GenerationContext:
    """Resolved output destination and Brand Guideline context for a job."""

    output_workspace_id: int
    brand_workspace_id: int
    resolved_folder_id: int | None


async def ensure_folder_in_workspace(
    db: AsyncSession, workspace_id: int, folder_id: int | None
) -> int | None:
    """Validates that ``folder_id`` (if set) exists in ``workspace_id``."""
    if folder_id is None:
        return None
    folder = await FolderRepository(db).get_folder_by_id(folder_id)
    if folder is None or folder.workspace_id != workspace_id:
        raise HTTPException(422, detail=OUTPUT_FOLDER_NOT_FOUND_DETAIL)
    return folder_id


async def _resolve_requested_folder_for_personal(
    db: AsyncSession,
    ws_repo: WorkspaceRepository,
    ws_auth: WorkspaceAuth,
    user: UserModel,
    req_ws_id: int,
    out_ws_id: int,
    req_folder_id: int | None,
) -> int | None:
    if req_folder_id is None:
        return None
    folder = await FolderRepository(db).get_folder_by_id(req_folder_id)
    if folder is None:
        raise HTTPException(422, detail=OUTPUT_FOLDER_NOT_FOUND_DETAIL)
    if folder.workspace_id == out_ws_id:
        return req_folder_id
    if folder.workspace_id != req_ws_id:
        folder_ws = await ws_repo.get_by_id(folder.workspace_id)
        if folder_ws is None or folder_ws.scope == WorkspaceScopeEnum.PERSONAL:
            raise HTTPException(422, detail=OUTPUT_FOLDER_NOT_FOUND_DETAIL)
        try:
            await ws_auth.authorize(folder.workspace_id, user)
        except HTTPException as exc:
            raise HTTPException(
                422, detail=OUTPUT_FOLDER_NOT_FOUND_DETAIL
            ) from exc
    logger.info(
        "Ignoring shared folder_id=%s for personal output ws=%s",
        req_folder_id,
        out_ws_id,
    )
    return None


async def resolve_generation_context(
    db: AsyncSession,
    requested_workspace_id: int,
    user: UserModel,
    requested_folder_id: int | None = None,
    context_workspace_id: int | None = None,
    *,
    agent_folder_resolver: (
        Callable[[AsyncSession, int, UserModel], Awaitable[int | None]] | None
    ) = None,
    resolve_folder: bool = True,
) -> GenerationContext:
    """Routes AI outputs to the caller's personal workspace while preserving Brand Guidelines context."""
    brand_ws_id = context_workspace_id or requested_workspace_id
    ws_repo = WorkspaceRepository(db)
    ws_auth = WorkspaceAuth(ws_repo)
    workspace = await ws_auth.authorize(requested_workspace_id, user)

    if workspace.scope == WorkspaceScopeEnum.PERSONAL:
        output_ws_id, effective_folder_id = (
            requested_workspace_id,
            requested_folder_id,
        )
    else:
        personal_ws = await ws_repo.ensure_personal_workspace(
            user, commit_on_create=False
        )
        if personal_ws.id is None:
            raise HTTPException(500, detail="Personal workspace missing.")
        output_ws_id = personal_ws.id
        effective_folder_id = await _resolve_requested_folder_for_personal(
            db,
            ws_repo,
            ws_auth,
            user,
            requested_workspace_id,
            output_ws_id,
            requested_folder_id,
        )

    if context_workspace_id and context_workspace_id != requested_workspace_id:
        await ws_auth.authorize(context_workspace_id, user)

    if not resolve_folder:
        resolved_folder_id = None
    elif agent_folder_resolver is not None and effective_folder_id is None:
        resolved_folder_id = await agent_folder_resolver(db, output_ws_id, user)
    else:
        resolved_folder_id = await resolve_output_folder_id(
            db, output_ws_id, user, effective_folder_id
        )

    return GenerationContext(output_ws_id, brand_ws_id, resolved_folder_id)


async def ensure_can_reference_inputs(
    db: AsyncSession,
    user: UserModel,
    media_item_ids: Iterable[int] = (),
    source_asset_ids: Iterable[int] = (),
) -> set[int]:
    """Verifies read access for referenced MediaItems and non-SYSTEM SourceAssets.

    Returns the set of authorized workspace IDs verified for those inputs.
    """
    media_ids = sorted({m for m in media_item_ids if m and m > 0})
    asset_ids = sorted({a for a in source_asset_ids if a and a > 0})
    if not media_ids and not asset_ids:
        return set()

    ws_auth, authorized = WorkspaceAuth(WorkspaceRepository(db)), set()

    async def _auth(ws_id: int | None) -> None:
        if ws_id is None:
            raise HTTPException(
                403,
                detail="You do not have permission to access this workspace.",
            )
        if ws_id not in authorized:
            await ws_auth.authorize(ws_id, user)
            authorized.add(ws_id)

    if media_ids:
        q = select(MediaItem.workspace_id).where(
            MediaItem.id.in_(media_ids), MediaItem.deleted_at.is_(None)
        )
        for (ws_id,) in (await db.execute(q)).all():
            await _auth(ws_id)
    if asset_ids:
        q = select(SourceAsset.workspace_id, SourceAsset.scope).where(
            SourceAsset.id.in_(asset_ids), SourceAsset.deleted_at.is_(None)
        )
        for ws_id, scope in (await db.execute(q)).all():
            if scope != AssetScopeEnum.SYSTEM:
                await _auth(ws_id)
    return authorized


def is_asset_deleted(asset: object) -> bool:
    """Returns True when an asset or media item carries a soft-delete timestamp."""
    return isinstance(getattr(asset, "deleted_at", None), datetime.datetime)


def belongs_to_workspace(
    obj: object, workspace_id: int, *, allow_system_scope: bool = False
) -> bool:
    """Checks direct workspace ownership or optional SYSTEM asset scope."""
    if (
        allow_system_scope
        and getattr(obj, "scope", None) == AssetScopeEnum.SYSTEM
    ):
        return True
    obj_ws = getattr(obj, "workspace_id", None)
    if isinstance(obj_ws, int) and not isinstance(obj_ws, bool):
        return obj_ws == workspace_id
    return False


async def get_active_media_item(media_repo: Any, item_id: int) -> Any | None:
    """Fetches a MediaItem, treating soft-deleted items as missing."""
    media_item = await media_repo.get_by_id(item_id)
    if media_item is None or is_asset_deleted(media_item):
        return None
    return media_item


class WorkerReferenceAuthorizer:
    """Caches caller workspace read checks inside background workers."""

    def __init__(
        self,
        db: AsyncSession,
        workspace_id: int,
        *,
        context_workspace_id: int | None = None,
        user: UserModel | None = None,
        user_email: str | None = None,
        workspace_auth_cls: type[WorkspaceAuth] = WorkspaceAuth,
        workspace_repo_cls: type[WorkspaceRepository] = WorkspaceRepository,
        user_repo_cls: type[Any] | None = None,
    ) -> None:
        self.db = db
        self.workspace_id = workspace_id
        self.context_workspace_id = context_workspace_id
        self._user = user
        self._user_loaded = user is not None
        self._user_email = user_email
        self._workspace_auth_cls = workspace_auth_cls
        self._workspace_repo_cls = workspace_repo_cls
        self._user_repo_cls = user_repo_cls
        self._authorized_workspaces: set[int] = set()

    async def _resolve_user(self) -> UserModel | None:
        if not self._user_loaded:
            self._user_loaded = True
            if self._user_email:
                repo_cls = self._user_repo_cls
                if repo_cls is None:
                    from src.users.repository.user_repository import (  # pylint: disable=import-outside-toplevel
                        UserRepository,
                    )

                    repo_cls = UserRepository
                self._user = await repo_cls(self.db).get_by_email(
                    self._user_email
                )
        return self._user

    async def is_allowed(
        self,
        obj: object,
        *,
        allow_system_scope: bool = False,
    ) -> bool:
        """Returns True iff the caller may read ``obj`` inside the worker."""
        if belongs_to_workspace(
            obj, self.workspace_id, allow_system_scope=allow_system_scope
        ):
            return True
        if self.context_workspace_id is not None and belongs_to_workspace(
            obj,
            self.context_workspace_id,
            allow_system_scope=allow_system_scope,
        ):
            return True
        obj_ws = getattr(obj, "workspace_id", None)
        if not isinstance(obj_ws, int) or isinstance(obj_ws, bool):
            return False
        if obj_ws in self._authorized_workspaces:
            return True
        worker_user = await self._resolve_user()
        if worker_user is None:
            return False
        try:
            await self._workspace_auth_cls(
                self._workspace_repo_cls(self.db)
            ).authorize(obj_ws, worker_user)
            self._authorized_workspaces.add(obj_ws)
            return True
        except HTTPException:
            return False


async def ensure_can_use_brand_guideline(
    db: AsyncSession,
    user: UserModel,
    brand_guideline_id: int | None,
    brand_workspace_id: int,
) -> None:
    """Validates an explicit brand_guideline_id against the caller's active shared workspace."""
    if brand_guideline_id is None:
        return

    stmt = select(
        BrandGuideline.id,
        BrandGuideline.workspace_id,
        BrandGuideline.status,
    ).where(BrandGuideline.id == brand_guideline_id)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise HTTPException(404, detail="Brand guideline not found.")

    _, guideline_ws_id, guideline_status = row
    if guideline_ws_id is None:
        raise HTTPException(
            400,
            detail="Brand guideline does not belong to the active shared workspace.",
        )

    ws_auth = WorkspaceAuth(WorkspaceRepository(db))
    guideline_ws = await ws_auth.authorize(guideline_ws_id, user)
    if guideline_ws.scope == WorkspaceScopeEnum.PERSONAL:
        raise HTTPException(
            400,
            detail="Brand guidelines are only available in shared workspaces.",
        )
    if guideline_ws_id != brand_workspace_id:
        raise HTTPException(
            400,
            detail="Brand guideline does not belong to the active shared workspace.",
        )

    status_val = (
        guideline_status.value
        if isinstance(guideline_status, JobStatusEnum)
        else str(guideline_status)
    )
    if status_val != JobStatusEnum.COMPLETED.value:
        raise HTTPException(
            400,
            detail="Brand guideline is not ready for use yet.",
        )


async def ensure_can_use_brand_assets(
    db: AsyncSession,
    user: UserModel,
    *,
    brand_workspace_id: int,
    brand_guideline_id: int | None,
    brand_asset_ids: list[int] | None,
    max_remaining_slots: int | None = None,
) -> None:
    """Validates explicit brand_asset_ids against the active/selected effective brand kit."""
    if not brand_asset_ids:
        return

    ws_auth = WorkspaceAuth(WorkspaceRepository(db))
    target_ws = await ws_auth.authorize(brand_workspace_id, user)
    if target_ws.scope == WorkspaceScopeEnum.PERSONAL:
        raise HTTPException(
            400,
            detail="Brand visual assets are only available in shared workspaces.",
        )

    from src.brand_guidelines.inheritance import (  # pylint: disable=import-outside-toplevel
        resolve_effective_visual_assets,
    )
    from src.brand_guidelines.repository.brand_guideline_repository import (  # pylint: disable=import-outside-toplevel
        BrandGuidelineRepository,
    )
    from src.brand_guidelines.dto.brand_guideline_search_dto import (  # pylint: disable=import-outside-toplevel
        BrandGuidelineSearchDto,
    )

    repo = BrandGuidelineRepository(db)
    guideline = None
    if brand_guideline_id is not None:
        guideline = await repo.get_by_id(brand_guideline_id)
    else:
        page = await repo.query(
            BrandGuidelineSearchDto(
                workspace_id=brand_workspace_id,
                limit=1,
                status=JobStatusEnum.COMPLETED,
            ),
            workspace_id=brand_workspace_id,
        )
        if page and page.data:
            guideline = page.data[0]

    if guideline is None or guideline.workspace_id != brand_workspace_id:
        raise HTTPException(
            400,
            detail="No completed brand guideline found in the active shared workspace.",
        )

    ids_to_load = [
        gid
        for gid in (guideline.id, guideline.parent_guideline_id)
        if gid is not None
    ]
    assets_map = await repo.list_assets_for_guidelines(ids_to_load)
    own_assets = (
        assets_map.get(guideline.id, []) if guideline.id is not None else []
    )
    if guideline.parent_guideline_id is not None:
        parent_assets = assets_map.get(guideline.parent_guideline_id, [])
        effective_pairs, _ = resolve_effective_visual_assets(
            own_assets,
            parent_assets,
            (guideline.inheritance_modes or {}).get("visual_assets"),
        )
        allowed_asset_ids = {
            int(asset.id)
            for asset, _ in effective_pairs
            if asset.id is not None
        }
    else:
        allowed_asset_ids = {
            int(asset.id) for asset in own_assets if asset.id is not None
        }

    invalid_ids = [
        aid for aid in brand_asset_ids if aid not in allowed_asset_ids
    ]
    if invalid_ids:
        raise HTTPException(
            400,
            detail=(
                "One or more selected brand visual assets do not belong to "
                "the active brand guideline."
            ),
        )

    if (
        max_remaining_slots is not None
        and len(brand_asset_ids) > max_remaining_slots
    ):
        raise HTTPException(
            400,
            detail=(
                f"Selected {len(brand_asset_ids)} brand visual asset(s), but "
                f"only {max_remaining_slots} reference image slot(s) remain "
                "for this model."
            ),
        )
