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
"""Unit and lifecycle tests for Step 6 — Brand Sub-Guidelines."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.brand_guidelines.brand_guideline_service import (
    BrandGuidelineService,
    _finalize_processed_guideline,
)
from src.brand_guidelines.dto.brand_guideline_editor_dto import (
    CreateManualBrandGuidelineDto,
    UpdateBrandGuidelineDto,
)
from src.brand_guidelines.dto.finalize_upload_dto import FinalizeUploadDto
from src.brand_guidelines.inheritance import (
    EXTEND_ADDITIONS_HEADER,
    MAX_EFFECTIVE_COLORS,
    MAX_EFFECTIVE_DONTS,
    infer_pdf_sub_guideline_modes,
    normalize_inheritance_modes,
    resolve_effective_brand_guideline,
    resolve_effective_fields,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandGuidelineModel,
)
from src.common.dto.pagination_response_dto import PaginationResponseDto
from src.common.schema.media_item_model import JobStatusEnum
from src.multimodal.gemini_service import GeminiService
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.schema.workspace_model import (
    WorkspaceModel,
    WorkspaceScopeEnum,
)


def _make_parent(**overrides) -> BrandGuidelineModel:
    data = {
        "id": 10,
        "name": "Core Brand",
        "workspace_id": 5,
        "status": JobStatusEnum.COMPLETED,
        "is_default": True,
        "color_palette": ["#0058A3", "#FFDB00"],
        "visual_style_summary": "Bright Scandinavian daylight interiors.",
        "tone_of_voice_summary": "Warm, practical, everyday language.",
        "brand_donts": ["neon colors", "luxury elitism"],
        "image_guidance": "Natural oak surfaces and warm sunlit shadows.",
        "video_guidance": "Steady handheld lifestyle shots.",
        "audio_guidance": "Acoustic folk guitar with gentle marimba.",
        "copy_guidance": "Short active-voice everyday headlines.",
    }
    data.update(overrides)
    return BrandGuidelineModel(**data)


def _make_child(**overrides) -> BrandGuidelineModel:
    data = {
        "id": 20,
        "name": "Q4 Holiday Campaign",
        "workspace_id": 5,
        "parent_guideline_id": 10,
        "status": JobStatusEnum.COMPLETED,
        "inheritance_modes": {},
        "color_palette": [],
        "brand_donts": [],
    }
    data.update(overrides)
    return BrandGuidelineModel(**data)


class TestInheritanceModesValidation:
    def test_normalize_drops_inherit_and_preserves_extend_override(self):
        result = normalize_inheritance_modes(
            {
                "color_palette": "extend",
                "image_guidance": "override",
                "video_guidance": "inherit",
                "brand_donts": "extend",
            }
        )
        assert result == {
            "color_palette": "extend",
            "image_guidance": "override",
        }

    def test_rejects_brand_donts_override(self):
        with pytest.raises(ValueError, match="cannot be overridden"):
            normalize_inheritance_modes({"brand_donts": "override"})

    def test_rejects_unknown_field_and_invalid_mode(self):
        with pytest.raises(ValueError, match="does not support"):
            normalize_inheritance_modes({"name": "override"})
        with pytest.raises(ValueError, match="Invalid inheritance mode"):
            normalize_inheritance_modes({"image_guidance": "replace"})
        with pytest.raises(ValueError, match="Invalid inheritance mode"):
            normalize_inheritance_modes({"brand_donts": "drop"})


class TestPureEffectiveResolver:
    def test_inherit_extend_override_matrix_and_provenance(self):
        parent = _make_parent()
        child = _make_child(
            inheritance_modes={
                "color_palette": "extend",
                "image_guidance": "extend",
                "video_guidance": "override",
                "audio_guidance": "extend",
                "copy_guidance": "override",
            },
            color_palette=["#FFDB00", "#B91C1C"],
            brand_donts=["NEON COLORS", "plastic glitter"],
            image_guidance="Add warm candlelight and evergreen garlands.",
            video_guidance="Slow festive dolly reveal.",
            audio_guidance="",  # blank child in extend mode falls back to inherited
            copy_guidance=None,  # explicit override to None clears field
        )

        resolved, sources = resolve_effective_fields(child, parent)

        # Palette extended & deduped with child campaign accents first
        assert resolved["color_palette"] == ["#FFDB00", "#B91C1C", "#0058A3"]
        assert sources["color_palette"] == "extended"

        # Inherited fields untouched
        assert resolved["visual_style_summary"] == parent.visual_style_summary
        assert sources["visual_style_summary"] == "inherited"
        assert resolved["tone_of_voice_summary"] == parent.tone_of_voice_summary
        assert sources["tone_of_voice_summary"] == "inherited"

        # Extended text notes child precedence
        assert parent.image_guidance in resolved["image_guidance"]
        assert EXTEND_ADDITIONS_HEADER in resolved["image_guidance"]
        assert (
            "Add warm candlelight and evergreen garlands."
            in resolved["image_guidance"]
        )
        assert sources["image_guidance"] == "extended"

        # Override replaces completely (and can clear when None)
        assert resolved["video_guidance"] == "Slow festive dolly reveal."
        assert sources["video_guidance"] == "overridden"
        assert resolved["copy_guidance"] is None
        assert sources["copy_guidance"] == "overridden"

        # Blank child under extend falls back cleanly to parent & reports inherited
        assert resolved["audio_guidance"] == parent.audio_guidance
        assert sources["audio_guidance"] == "inherited"

        # brand_donts always extends parent first, case-insensitive dedup
        assert resolved["brand_donts"] == [
            "neon colors",
            "luxury elitism",
            "plastic glitter",
        ]
        assert sources["brand_donts"] == "extended"

    def test_caps_protect_parent_brand_donts_prioritize_child_colors_and_balance_long_text(
        self,
    ):
        parent = _make_parent(
            color_palette=[f"#{i:06X}" for i in range(25)],
            brand_donts=[f"parent-rule-{i}" for i in range(20)],
            image_guidance="Parent core guidance. " * 110,  # ~2,420 chars
        )
        child = _make_child(
            inheritance_modes={
                "color_palette": "extend",
                "image_guidance": "extend",
            },
            color_palette=[f"#{i + 100:06X}" for i in range(20)],
            brand_donts=[f"child-rule-{i}" for i in range(20)],
            image_guidance="Holiday red ribbons and candlelit tables. "
            * 60,  # ~2,520 chars
        )

        effective = resolve_effective_brand_guideline(child, parent)
        assert len(effective.color_palette) == MAX_EFFECTIVE_COLORS
        # Child accents appear first so they stay inside the 10-color prompt window
        assert effective.color_palette[:20] == child.color_palette
        assert len(effective.brand_donts) == MAX_EFFECTIVE_DONTS
        # All 20 parent guardrails survive; remaining 10 slots go to child
        assert effective.brand_donts[:20] == parent.brand_donts
        assert effective.brand_donts[20:] == child.brand_donts[:10]
        # Balanced cap keeps BOTH parent and child inside <= 2500 (never drops parent)
        assert effective.image_guidance is not None
        assert len(effective.image_guidance) <= 2500
        assert "Parent core guidance." in effective.image_guidance
        assert (
            "Holiday red ribbons and candlelit tables."
            in effective.image_guidance
        )

    def test_provenance_reports_inherited_when_child_adds_no_surviving_items(
        self,
    ):
        parent = _make_parent(
            color_palette=["#0058A3", "#FFDB00"],
            brand_donts=[f"parent-rule-{i}" for i in range(30)],
        )
        child = _make_child(
            inheritance_modes={"color_palette": "extend"},
            # Same colors in exact same order as parent
            color_palette=["#0058A3", "#FFDB00"],
            # Parent already fills all 30 brand_donts slots
            brand_donts=["extra-child-rule"],
        )
        _, sources = resolve_effective_fields(child, parent)
        assert sources["color_palette"] == "inherited"
        assert sources["brand_donts"] == "inherited"

    def test_infer_pdf_sub_guideline_modes_defaults_extracted_fields_to_extend(
        self,
    ):
        modes = infer_pdf_sub_guideline_modes(
            {
                "color_palette": ["#AA0000"],
                "image_guidance": "Festive lighting",
                "video_guidance": None,
                "audio_guidance": "   ",
                "copy_guidance": "Holiday warmth",
            },
            existing_modes={"copy_guidance": "override"},
        )
        assert modes == {
            "color_palette": "extend",
            "image_guidance": "extend",
            "copy_guidance": "override",
        }


class TestSubGuidelineDtos:
    def test_manual_sub_guideline_allows_empty_content_but_blocks_orphan_modes(
        self,
    ):
        sub = CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Q4 Holiday",
            parent_guideline_id=10,
            brand_donts=["snowflakes"],
        )
        assert sub.parent_guideline_id == 10
        assert sub.inheritance_modes == {}

        with pytest.raises(ValidationError, match="inheritance_modes requires"):
            CreateManualBrandGuidelineDto(
                workspace_id=5,
                name="Standalone",
                visual_style_summary="Clean",
                inheritance_modes={"color_palette": "extend"},
            )

        with pytest.raises(ValidationError, match="cannot be overridden"):
            CreateManualBrandGuidelineDto(
                workspace_id=5,
                name="Q4 Holiday",
                parent_guideline_id=10,
                inheritance_modes={"brand_donts": "override"},
            )

    def test_patch_and_finalize_upload_validate_inheritance_modes(self):
        with pytest.raises(
            ValidationError, match="inheritance_modes cannot be null"
        ):
            UpdateBrandGuidelineDto(inheritance_modes=None)

        with pytest.raises(ValidationError, match="inheritance_modes requires"):
            FinalizeUploadDto(
                name="Campaign PDF",
                workspace_id=5,
                gcs_uri="gs://b/brand-guidelines/5/uploads/u/a.pdf",
                original_filename="a.pdf",
                inheritance_modes={"image_guidance": "extend"},
            )

        with pytest.raises(
            ValidationError, match="both replaced and used as the parent"
        ):
            FinalizeUploadDto(
                name="Self Parent PDF",
                workspace_id=5,
                gcs_uri="gs://b/brand-guidelines/5/uploads/u/a.pdf",
                original_filename="a.pdf",
                replace_guideline_id=10,
                parent_guideline_id=10,
            )


class TestSubGuidelineServiceLifecycle:
    @staticmethod
    def _build_service():
        repo = AsyncMock()
        repo.count_children = AsyncMock(return_value=0)
        repo.count_children_by_parent_ids = AsyncMock(return_value={})
        repo.get_by_ids = AsyncMock(return_value={})
        gcs = MagicMock()
        gcs.bucket_name = "test-bucket"
        gemini = MagicMock()
        ws_repo = AsyncMock()
        ws_repo.get_by_id = AsyncMock(
            return_value=WorkspaceModel(
                id=5,
                name="Team Workspace",
                owner_id=1,
                scope=WorkspaceScopeEnum.PRIVATE,
            )
        )
        signer = MagicMock()
        service = BrandGuidelineService(
            repo=repo,
            gcs_service=gcs,
            gemini_service=gemini,
            workspace_repo=ws_repo,
            iam_signer_credentials=signer,
        )
        manager = UserModel(
            id=1,
            email="mgr@example.com",
            name="Mgr",
            roles=[UserRoleEnum.USER],
        )
        member = UserModel(
            id=2,
            email="viewer@example.com",
            name="Viewer",
            roles=[UserRoleEnum.USER],
        )
        return service, repo, gcs, manager, member

    @pytest.mark.anyio
    async def test_create_manual_sub_guideline_validates_parent_and_returns_effective(
        self,
    ):
        service, repo, _, manager, _ = self._build_service()
        parent = _make_parent()
        repo.get_by_id.return_value = parent
        repo.create.side_effect = lambda m: m.model_copy(update={"id": 21})
        repo.set_default_if_none.return_value = None

        dto = CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Q4 Holiday",
            parent_guideline_id=10,
            inheritance_modes={"color_palette": "extend"},
            color_palette=["#B91C1C"],
            brand_donts=["cheap tinsel"],
        )
        with patch(
            "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
            new=AsyncMock(
                return_value=service.workspace_repo.get_by_id.return_value
            ),
        ):
            resp = await service.create_manual_guideline(dto, manager)

        assert resp.parent_guideline_id == 10
        assert resp.parent_guideline_name == "Core Brand"
        assert resp.effective is not None
        assert resp.effective.color_palette == [
            "#B91C1C",
            "#0058A3",
            "#FFDB00",
        ]
        assert resp.effective.field_sources["color_palette"] == "extended"
        assert resp.effective.field_sources["image_guidance"] == "inherited"
        assert resp.effective.brand_donts == [
            "neon colors",
            "luxury elitism",
            "cheap tinsel",
        ]

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("parent_obj", "expected_status"),
        [
            (None, 404),
            (_make_parent(workspace_id=99), 400),
            (_make_parent(status=JobStatusEnum.PROCESSING), 400),
            (_make_parent(parent_guideline_id=1), 400),
        ],
    )
    async def test_validate_parent_rejects_invalid_hierarchy(
        self, parent_obj, expected_status
    ):
        service, repo, _, manager, _ = self._build_service()
        repo.get_by_id.return_value = parent_obj
        dto = CreateManualBrandGuidelineDto(
            workspace_id=5,
            name="Invalid Sub",
            parent_guideline_id=10,
        )
        with (
            patch(
                "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
                new=AsyncMock(
                    return_value=service.workspace_repo.get_by_id.return_value
                ),
            ),
            pytest.raises(HTTPException) as exc_info,
        ):
            await service.create_manual_guideline(dto, manager)
        assert exc_info.value.status_code == expected_status

    @pytest.mark.anyio
    async def test_delete_parent_blocked_with_409_when_children_exist(self):
        service, repo, _, manager, _ = self._build_service()
        repo.get_by_id.return_value = _make_parent()
        repo.count_children.return_value = 2

        with (
            patch(
                "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
                new=AsyncMock(
                    return_value=service.workspace_repo.get_by_id.return_value
                ),
            ),
            pytest.raises(HTTPException) as exc_info,
        ):
            await service.delete_guideline(10, manager)

        assert exc_info.value.status_code == 409
        assert "2 sub-guideline(s)" in exc_info.value.detail
        repo.delete.assert_not_awaited()

    @pytest.mark.anyio
    async def test_finalize_processed_guideline_repoints_children_and_infers_pdf_modes(
        self,
    ):
        repo = AsyncMock()
        gcs = MagicMock()
        old_parent = _make_parent(id=10, source_pdf_gcs_uris=["gs://b/old.pdf"])
        repo.get_by_id.return_value = old_parent

        await _finalize_processed_guideline(
            repo=repo,
            gcs_service=gcs,
            guideline_id=30,
            workspace_id=5,
            update_data={
                "status": JobStatusEnum.COMPLETED,
                "visual_style_summary": "Updated core brand",
            },
            replace_guideline_id=10,
        )
        repo.repoint_children.assert_awaited_once_with(10, 30, 5)
        repo.delete.assert_awaited_once_with(10)

        # Sub-guideline PDF extraction defaults populated fields to 'extend'
        repo.reset_mock()
        await _finalize_processed_guideline(
            repo=repo,
            gcs_service=gcs,
            guideline_id=40,
            workspace_id=5,
            update_data={
                "status": JobStatusEnum.COMPLETED,
                "color_palette": ["#AA0000"],
                "image_guidance": "Festive greenery",
                "video_guidance": None,
            },
            parent_guideline_id=30,
            initial_inheritance_modes={},
        )
        saved_update = repo.update.await_args.args[1]
        assert saved_update["inheritance_modes"] == {
            "color_palette": "extend",
            "image_guidance": "extend",
        }

    @pytest.mark.anyio
    async def test_detach_materializes_effective_fields_and_enforces_manager_auth(
        self,
    ):
        service, repo, _, manager, member = self._build_service()
        parent = _make_parent()
        child = _make_child(
            inheritance_modes={"image_guidance": "extend"},
            image_guidance="Add holiday lanterns.",
            brand_donts=["cheap glitter"],
        )
        repo.get_by_id.side_effect = lambda gid: parent if gid == 10 else child
        repo.update.side_effect = lambda gid, data: child.model_copy(
            update=data
        )

        with patch(
            "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
            new=AsyncMock(
                return_value=service.workspace_repo.get_by_id.return_value
            ),
        ):
            # Non-manager gets 403
            with pytest.raises(HTTPException) as exc_info:
                await service.detach_guideline(20, member)
            assert exc_info.value.status_code == 403

            # Manager detaches cleanly
            detached = await service.detach_guideline(20, manager)

        assert detached.parent_guideline_id is None
        assert detached.inheritance_modes == {}
        assert detached.effective is None
        assert detached.color_palette == ["#0058A3", "#FFDB00"]
        assert "Add holiday lanterns." in (detached.image_guidance or "")
        assert parent.image_guidance in (detached.image_guidance or "")
        assert detached.brand_donts == [
            "neon colors",
            "luxury elitism",
            "cheap glitter",
        ]

    @pytest.mark.anyio
    async def test_list_guidelines_batch_enriches_parents_and_child_counts(
        self,
    ):
        service, repo, _, manager, _ = self._build_service()
        parent = _make_parent()
        child = _make_child(
            inheritance_modes={"color_palette": "extend"},
            color_palette=["#B91C1C"],
        )
        repo.query.return_value = PaginationResponseDto[BrandGuidelineModel](
            count=2, page=1, page_size=24, total_pages=1, data=[parent, child]
        )
        repo.count_children_by_parent_ids.return_value = {10: 1}

        with patch(
            "src.brand_guidelines.brand_guideline_service.WorkspaceAuth.authorize",
            new=AsyncMock(
                return_value=service.workspace_repo.get_by_id.return_value
            ),
        ):
            page = await service.list_guidelines_for_workspace(5, manager)

        assert len(page.data) == 2
        assert page.data[0].child_count == 1
        assert page.data[0].effective is None
        assert page.data[1].parent_guideline_name == "Core Brand"
        assert page.data[1].effective is not None
        assert page.data[1].effective.color_palette == [
            "#B91C1C",
            "#0058A3",
            "#FFDB00",
        ]
        # Parent was already in page rows, so get_by_ids wasn't even needed
        repo.get_by_ids.assert_not_awaited()


class TestGeminiLiveInheritanceResolution:
    @pytest.mark.anyio
    async def test_resolve_brand_guideline_for_workspace_merges_parent_live(
        self,
    ):
        parent = _make_parent(
            copy_guidance="Warm everyday Scandinavian voice.",
            brand_donts=["corporate jargon"],
        )
        child = _make_child(
            inheritance_modes={"copy_guidance": "extend"},
            copy_guidance="Highlight winter coziness and gifting.",
            brand_donts=["slang"],
        )
        repo = AsyncMock()
        repo.get_by_id.side_effect = lambda gid: parent if gid == 10 else child

        resolved = await GeminiService.resolve_brand_guideline_for_workspace(
            repo, workspace_id=5, guideline_id=20
        )
        assert resolved is not None
        assert resolved.color_palette == ["#0058A3", "#FFDB00"]
        assert "Warm everyday Scandinavian voice." in (
            resolved.copy_guidance or ""
        )
        assert "Highlight winter coziness and gifting." in (
            resolved.copy_guidance or ""
        )
        assert resolved.brand_donts == ["corporate jargon", "slang"]

        # Verify live propagation: updating parent immediately affects resolution
        parent_v2 = parent.model_copy(
            update={"color_palette": ["#111111", "#222222"]}
        )
        repo.get_by_id.side_effect = lambda gid: (
            parent_v2 if gid == 10 else child
        )
        resolved_v2 = await GeminiService.resolve_brand_guideline_for_workspace(
            repo, workspace_id=5, guideline_id=20
        )
        assert resolved_v2 is not None
        assert resolved_v2.color_palette == ["#111111", "#222222"]
