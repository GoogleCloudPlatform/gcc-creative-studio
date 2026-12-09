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


from collections.abc import Iterable

from fastapi import Depends
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.brand_guidelines.dto.brand_guideline_search_dto import (
    BrandGuidelineSearchDto,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandAssetOriginEnum,
    BrandAssetRoleEnum,
    BrandGuideline,
    BrandGuidelineAsset,
    BrandGuidelineAssetModel,
    BrandGuidelineModel,
)
from src.common.base_repository import BaseRepository
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.schema.media_item_model import JobStatusEnum
from src.database import get_db
from src.workspaces.schema.workspace_model import Workspace


class BrandGuidelineRepository(
    BaseRepository[BrandGuideline, BrandGuidelineModel]
):
    """Repository for all database operations related to the 'brand_guidelines' table."""

    def __init__(self, db: AsyncSession = Depends(get_db)):
        """Initializes the repository."""
        super().__init__(
            model=BrandGuideline, schema=BrandGuidelineModel, db=db
        )

    async def query(
        self,
        search_dto: BrandGuidelineSearchDto,
        workspace_id: int | None = None,
    ) -> PaginationResponseDto[BrandGuidelineModel]:
        """Performs a generic, paginated query on the brand_guidelines table."""
        query = select(self.model)

        # Apply filters
        if workspace_id is not None:
            query = query.where(self.model.workspace_id == workspace_id)

        if search_dto.status is not None:
            status_val = (
                search_dto.status.value
                if isinstance(search_dto.status, JobStatusEnum)
                else str(search_dto.status)
            )
            query = query.where(self.model.status == status_val)

        if search_dto.category:
            cat = search_dto.category.strip()
            if cat:
                query = query.where(
                    func.lower(self.model.category) == cat.lower()
                )

        if search_dto.q:
            term = search_dto.q.strip()
            if term:
                pattern = f"%{term}%"
                query = query.where(
                    or_(
                        self.model.name.ilike(pattern),
                        self.model.description.ilike(pattern),
                        self.model.category.ilike(pattern),
                        self.model.tone_of_voice_summary.ilike(pattern),
                        self.model.visual_style_summary.ilike(pattern),
                        func.array_to_string(self.model.tags, " ").ilike(
                            pattern
                        ),
                    )
                )

        # Count
        count_query = select(func.count()).select_from(query.subquery())
        count_result = await self.db.execute(count_query)
        total_count = count_result.scalar_one()

        # Order and Pagination (workspace default first, then newest)
        query = query.order_by(
            self.model.is_default.desc(),
            self.model.created_at.desc(),
            self.model.id.desc(),
        )
        query = query.offset(search_dto.offset).limit(search_dto.limit)

        # Execute
        result = await self.db.execute(query)
        guidelines = result.scalars().all()

        guideline_data = [self.schema.model_validate(g) for g in guidelines]

        # Calculate pagination metadata
        page = (search_dto.offset // search_dto.limit) + 1
        page_size = search_dto.limit
        total_pages = (total_count + page_size - 1) // page_size

        return PaginationResponseDto[BrandGuidelineModel](
            count=total_count,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            data=guideline_data,
        )

    async def _lock_workspace(self, workspace_id: int) -> None:
        """Serializes default-kit mutations for a workspace using FOR UPDATE."""
        await self.db.execute(
            select(Workspace.id)
            .where(Workspace.id == workspace_id)
            .with_for_update()
        )

    async def clear_default_for_workspace(
        self,
        workspace_id: int,
        *,
        exclude_id: int | None = None,
        commit: bool = False,
    ) -> None:
        """Clears the is_default flag on guidelines in a workspace."""
        stmt = update(self.model).where(
            self.model.workspace_id == workspace_id,
            self.model.is_default.is_(True),
        )
        if exclude_id is not None:
            stmt = stmt.where(self.model.id != exclude_id)
        stmt = stmt.values(is_default=False)
        await self.db.execute(stmt)
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()

    async def set_default(
        self,
        workspace_id: int,
        guideline_id: int,
    ) -> BrandGuidelineModel | None:
        """Atomically marks a single guideline as the workspace default."""
        await self._lock_workspace(workspace_id)
        await self.clear_default_for_workspace(
            workspace_id, exclude_id=guideline_id, commit=False
        )
        await self.db.execute(
            update(self.model)
            .where(
                self.model.id == guideline_id,
                self.model.workspace_id == workspace_id,
            )
            .values(is_default=True)
        )
        await self.db.commit()
        return await self.get_by_id(guideline_id)

    async def set_default_if_none(
        self,
        workspace_id: int,
        guideline_id: int,
    ) -> BrandGuidelineModel | None:
        """Marks guideline_id as default only if the workspace has no default yet."""
        await self._lock_workspace(workspace_id)
        existing_default = (
            await self.db.execute(
                select(self.model.id)
                .where(
                    self.model.workspace_id == workspace_id,
                    self.model.is_default.is_(True),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing_default is not None:
            await self.db.commit()
            return await self.get_by_id(guideline_id)

        await self.db.execute(
            update(self.model)
            .where(
                self.model.id == guideline_id,
                self.model.workspace_id == workspace_id,
            )
            .values(is_default=True)
        )
        await self.db.commit()
        return await self.get_by_id(guideline_id)

    async def promote_latest_default(
        self,
        workspace_id: int,
    ) -> BrandGuidelineModel | None:
        """Promotes the newest remaining completed kit to workspace default."""
        await self._lock_workspace(workspace_id)
        stmt = (
            select(self.model.id)
            .where(
                self.model.workspace_id == workspace_id,
                self.model.status == JobStatusEnum.COMPLETED.value,
            )
            .order_by(
                self.model.created_at.desc(),
                self.model.id.desc(),
            )
            .limit(1)
        )
        result = await self.db.execute(stmt)
        next_id = result.scalar_one_or_none()
        if next_id is None:
            await self.db.commit()
            return None
        await self.clear_default_for_workspace(
            workspace_id, exclude_id=next_id, commit=False
        )
        await self.db.execute(
            update(self.model)
            .where(
                self.model.id == next_id,
                self.model.workspace_id == workspace_id,
            )
            .values(is_default=True)
        )
        await self.db.commit()
        return await self.get_by_id(next_id)

    async def get_by_ids(
        self, guideline_ids: Iterable[int]
    ) -> dict[int, BrandGuidelineModel]:
        """Batch-fetches guidelines by ID into a lookup dictionary."""
        unique_ids = list({gid for gid in guideline_ids if gid is not None})
        if not unique_ids:
            return {}
        result = await self.db.execute(
            select(self.model).where(self.model.id.in_(unique_ids))
        )
        rows = result.scalars().all()
        return {
            int(row.id): self.schema.model_validate(row)
            for row in rows
            if row.id is not None
        }

    async def count_children(self, parent_guideline_id: int) -> int:
        """Counts active sub-guidelines referencing parent_guideline_id."""
        result = await self.db.execute(
            select(func.count())
            .select_from(self.model)
            .where(self.model.parent_guideline_id == parent_guideline_id)
        )
        return int(result.scalar_one() or 0)

    async def count_children_by_parent_ids(
        self, parent_ids: Iterable[int]
    ) -> dict[int, int]:
        """Batch-counts active sub-guidelines for a set of parent IDs."""
        unique_ids = list({pid for pid in parent_ids if pid is not None})
        if not unique_ids:
            return {}
        result = await self.db.execute(
            select(
                self.model.parent_guideline_id,
                func.count(self.model.id),
            )
            .where(self.model.parent_guideline_id.in_(unique_ids))
            .group_by(self.model.parent_guideline_id)
        )
        return {
            int(parent_id): int(cnt)
            for parent_id, cnt in result.all()
            if parent_id is not None
        }

    async def repoint_children(
        self,
        old_parent_id: int,
        new_parent_id: int,
        workspace_id: int,
    ) -> int:
        """Re-points all sub-guidelines from old_parent_id to new_parent_id."""
        result = await self.db.execute(
            update(self.model)
            .where(
                self.model.parent_guideline_id == old_parent_id,
                self.model.workspace_id == workspace_id,
                self.model.id != new_parent_id,
            )
            .values(parent_guideline_id=new_parent_id)
        )
        await self.db.commit()
        return int(result.rowcount or 0)

    # --- Brand Visual Assets ---

    async def list_assets_for_guideline(
        self, guideline_id: int
    ) -> list[BrandGuidelineAssetModel]:
        """Lists visual assets attached to a single guideline in priority/display order."""
        result = await self.db.execute(
            select(BrandGuidelineAsset)
            .where(BrandGuidelineAsset.guideline_id == guideline_id)
            .order_by(
                BrandGuidelineAsset.is_primary_logo.desc(),
                BrandGuidelineAsset.is_pinned.desc(),
                BrandGuidelineAsset.display_order.asc(),
                BrandGuidelineAsset.id.asc(),
            )
        )
        rows = result.scalars().all()
        return [BrandGuidelineAssetModel.model_validate(row) for row in rows]

    async def list_assets_for_guidelines(
        self, guideline_ids: Iterable[int]
    ) -> dict[int, list[BrandGuidelineAssetModel]]:
        """Batch-loads visual assets for multiple guidelines (zero N+1)."""
        unique_ids = list({gid for gid in guideline_ids if gid is not None})
        if not unique_ids:
            return {}
        result = await self.db.execute(
            select(BrandGuidelineAsset)
            .where(BrandGuidelineAsset.guideline_id.in_(unique_ids))
            .order_by(
                BrandGuidelineAsset.guideline_id.asc(),
                BrandGuidelineAsset.is_primary_logo.desc(),
                BrandGuidelineAsset.is_pinned.desc(),
                BrandGuidelineAsset.display_order.asc(),
                BrandGuidelineAsset.id.asc(),
            )
        )
        grouped: dict[int, list[BrandGuidelineAssetModel]] = {
            gid: [] for gid in unique_ids
        }
        for row in result.scalars().all():
            grouped.setdefault(int(row.guideline_id), []).append(
                BrandGuidelineAssetModel.model_validate(row)
            )
        return grouped

    async def get_asset_by_id(
        self, asset_id: int
    ) -> BrandGuidelineAssetModel | None:
        """Fetches a single brand visual asset by ID."""
        result = await self.db.execute(
            select(BrandGuidelineAsset).where(
                BrandGuidelineAsset.id == asset_id
            )
        )
        row = result.scalar_one_or_none()
        return BrandGuidelineAssetModel.model_validate(row) if row else None

    async def count_assets_for_guideline(self, guideline_id: int) -> int:
        """Counts attached visual assets on a guideline."""
        result = await self.db.execute(
            select(func.count())
            .select_from(BrandGuidelineAsset)
            .where(BrandGuidelineAsset.guideline_id == guideline_id)
        )
        return int(result.scalar_one() or 0)

    async def _lock_guideline(self, guideline_id: int) -> None:
        """Serializes primary-logo and asset-count mutations for a guideline."""
        await self.db.execute(
            select(self.model.id)
            .where(self.model.id == guideline_id)
            .with_for_update()
        )

    async def create_asset(
        self,
        asset: BrandGuidelineAssetModel,
    ) -> BrandGuidelineAssetModel:
        """Creates a new brand visual asset, clearing any prior primary logo if starred."""
        await self._lock_guideline(asset.guideline_id)
        role_val = (
            asset.role.value
            if isinstance(asset.role, BrandAssetRoleEnum)
            else str(asset.role)
        )
        origin_val = (
            asset.origin.value
            if isinstance(asset.origin, BrandAssetOriginEnum)
            else str(asset.origin)
        )
        is_primary = bool(asset.is_primary_logo)
        if is_primary:
            role_val = BrandAssetRoleEnum.LOGO.value
            await self.db.execute(
                update(BrandGuidelineAsset)
                .where(
                    BrandGuidelineAsset.guideline_id == asset.guideline_id,
                    BrandGuidelineAsset.is_primary_logo.is_(True),
                )
                .values(is_primary_logo=False)
            )

        db_row = BrandGuidelineAsset(
            guideline_id=asset.guideline_id,
            gcs_uri=asset.gcs_uri,
            thumbnail_gcs_uri=asset.thumbnail_gcs_uri,
            original_filename=asset.original_filename,
            mime_type=asset.mime_type,
            role=role_val,
            is_primary_logo=is_primary,
            is_pinned=bool(asset.is_pinned),
            display_order=asset.display_order,
            notes=asset.notes,
            origin=origin_val,
            created_by=asset.created_by,
        )
        self.db.add(db_row)
        await self.db.commit()
        await self.db.refresh(db_row)
        return BrandGuidelineAssetModel.model_validate(db_row)

    async def update_asset(
        self,
        guideline_id: int,
        asset_id: int,
        update_data: dict,
    ) -> BrandGuidelineAssetModel | None:
        """Updates metadata/role/primary-logo/order on a brand visual asset atomically."""
        await self._lock_guideline(guideline_id)
        existing_res = await self.db.execute(
            select(BrandGuidelineAsset).where(
                BrandGuidelineAsset.id == asset_id,
                BrandGuidelineAsset.guideline_id == guideline_id,
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing is None:
            return None

        values: dict[str, object] = {}
        next_role = existing.role
        if "role" in update_data and update_data["role"] is not None:
            raw_role = update_data["role"]
            next_role = (
                raw_role.value
                if isinstance(raw_role, BrandAssetRoleEnum)
                else str(raw_role)
            )
            values["role"] = next_role

        next_primary = existing.is_primary_logo
        if (
            "is_primary_logo" in update_data
            and update_data["is_primary_logo"] is not None
        ):
            next_primary = bool(update_data["is_primary_logo"])
            values["is_primary_logo"] = next_primary

        if next_primary:
            # Starring an asset guarantees role='logo' and clears any prior primary.
            if next_role != BrandAssetRoleEnum.LOGO.value:
                next_role = BrandAssetRoleEnum.LOGO.value
                values["role"] = next_role
            await self.db.execute(
                update(BrandGuidelineAsset)
                .where(
                    BrandGuidelineAsset.guideline_id == guideline_id,
                    BrandGuidelineAsset.id != asset_id,
                    BrandGuidelineAsset.is_primary_logo.is_(True),
                )
                .values(is_primary_logo=False)
            )
        elif (
            next_role != BrandAssetRoleEnum.LOGO.value
            and existing.is_primary_logo
        ):
            values["is_primary_logo"] = False

        if "is_pinned" in update_data and update_data["is_pinned"] is not None:
            values["is_pinned"] = bool(update_data["is_pinned"])
        if (
            "display_order" in update_data
            and update_data["display_order"] is not None
        ):
            values["display_order"] = int(update_data["display_order"])
        if "notes" in update_data:
            values["notes"] = update_data["notes"]

        if values:
            await self.db.execute(
                update(BrandGuidelineAsset)
                .where(
                    BrandGuidelineAsset.id == asset_id,
                    BrandGuidelineAsset.guideline_id == guideline_id,
                )
                .values(**values)
            )
            await self.db.commit()

        return await self.get_asset_by_id(asset_id)

    async def delete_asset(
        self, guideline_id: int, asset_id: int
    ) -> BrandGuidelineAssetModel | None:
        """Deletes a brand visual asset row and returns the deleted model."""
        existing = await self.get_asset_by_id(asset_id)
        if existing is None or existing.guideline_id != guideline_id:
            return None
        await self.db.execute(
            delete(BrandGuidelineAsset).where(
                BrandGuidelineAsset.id == asset_id,
                BrandGuidelineAsset.guideline_id == guideline_id,
            )
        )
        await self.db.commit()
        return existing

    async def bulk_update_assets(
        self,
        guideline_id: int,
        asset_ids: list[int],
        *,
        role: BrandAssetRoleEnum | None = None,
        is_pinned: bool | None = None,
    ) -> list[BrandGuidelineAssetModel]:
        """Bulk-updates role and/or is_pinned on matching assets of a guideline."""
        if not asset_ids or (role is None and is_pinned is None):
            return []
        await self._lock_guideline(guideline_id)
        values: dict[str, object] = {}
        if role is not None:
            role_val = (
                role.value
                if isinstance(role, BrandAssetRoleEnum)
                else str(role)
            )
            values["role"] = role_val
            if role_val != BrandAssetRoleEnum.LOGO.value:
                values["is_primary_logo"] = False
        if is_pinned is not None:
            values["is_pinned"] = bool(is_pinned)

        await self.db.execute(
            update(BrandGuidelineAsset)
            .where(
                BrandGuidelineAsset.guideline_id == guideline_id,
                BrandGuidelineAsset.id.in_(asset_ids),
            )
            .values(**values)
        )
        await self.db.commit()
        res = await self.db.execute(
            select(BrandGuidelineAsset)
            .where(
                BrandGuidelineAsset.guideline_id == guideline_id,
                BrandGuidelineAsset.id.in_(asset_ids),
            )
            .order_by(
                BrandGuidelineAsset.is_primary_logo.desc(),
                BrandGuidelineAsset.is_pinned.desc(),
                BrandGuidelineAsset.display_order.asc(),
                BrandGuidelineAsset.id.asc(),
            )
        )
        return [
            BrandGuidelineAssetModel.model_validate(row)
            for row in res.scalars().all()
        ]

    async def bulk_delete_assets(
        self, guideline_id: int, asset_ids: list[int]
    ) -> list[BrandGuidelineAssetModel]:
        """Bulk-deletes matching assets of a guideline and returns deleted models."""
        if not asset_ids:
            return []
        await self._lock_guideline(guideline_id)
        res = await self.db.execute(
            select(BrandGuidelineAsset).where(
                BrandGuidelineAsset.guideline_id == guideline_id,
                BrandGuidelineAsset.id.in_(asset_ids),
            )
        )
        deleted_models = [
            BrandGuidelineAssetModel.model_validate(row)
            for row in res.scalars().all()
        ]
        if not deleted_models:
            return []
        await self.db.execute(
            delete(BrandGuidelineAsset).where(
                BrandGuidelineAsset.guideline_id == guideline_id,
                BrandGuidelineAsset.id.in_(asset_ids),
            )
        )
        await self.db.commit()
        return deleted_models

    async def replace_assets_for_guideline(
        self,
        guideline_id: int,
        assets: list[BrandGuidelineAssetModel],
    ) -> list[BrandGuidelineAssetModel]:
        """Replaces all brand visual asset rows for a guideline atomically."""
        await self._lock_guideline(guideline_id)
        await self.db.execute(
            delete(BrandGuidelineAsset).where(
                BrandGuidelineAsset.guideline_id == guideline_id
            )
        )
        seen_primary = False
        created_rows: list[BrandGuidelineAsset] = []
        for idx, asset in enumerate(assets):
            role_val = (
                asset.role.value
                if isinstance(asset.role, BrandAssetRoleEnum)
                else str(asset.role)
            )
            origin_val = (
                asset.origin.value
                if isinstance(asset.origin, BrandAssetOriginEnum)
                else str(asset.origin)
            )
            is_primary = bool(asset.is_primary_logo) and not seen_primary
            if is_primary:
                role_val = BrandAssetRoleEnum.LOGO.value
                seen_primary = True
            row = BrandGuidelineAsset(
                guideline_id=guideline_id,
                gcs_uri=asset.gcs_uri,
                thumbnail_gcs_uri=asset.thumbnail_gcs_uri,
                original_filename=asset.original_filename,
                mime_type=asset.mime_type,
                role=role_val,
                is_primary_logo=is_primary,
                is_pinned=bool(asset.is_pinned),
                display_order=idx,
                notes=asset.notes,
                origin=origin_val,
                created_by=asset.created_by,
            )
            self.db.add(row)
            created_rows.append(row)
        await self.db.commit()
        for row in created_rows:
            await self.db.refresh(row)
        return [
            BrandGuidelineAssetModel.model_validate(row) for row in created_rows
        ]

    async def count_uri_references(
        self,
        gcs_uri: str,
        *,
        exclude_guideline_id: int | None = None,
    ) -> int:
        """Counts rows referencing a GCS URI (main or thumbnail) to guard blob cleanup."""
        stmt = (
            select(func.count())
            .select_from(BrandGuidelineAsset)
            .where(
                or_(
                    BrandGuidelineAsset.gcs_uri == gcs_uri,
                    BrandGuidelineAsset.thumbnail_gcs_uri == gcs_uri,
                )
            )
        )
        if exclude_guideline_id is not None:
            stmt = stmt.where(
                BrandGuidelineAsset.guideline_id != exclude_guideline_id
            )
        result = await self.db.execute(stmt)
        return int(result.scalar_one() or 0)
