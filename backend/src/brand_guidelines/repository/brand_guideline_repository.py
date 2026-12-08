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
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.brand_guidelines.dto.brand_guideline_search_dto import (
    BrandGuidelineSearchDto,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandGuideline,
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
