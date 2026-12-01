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
"""Real-Postgres ORM session tests for cross-workspace lineage and soft-delete."""

import asyncio
from collections.abc import Iterator
import contextlib
import datetime
from unittest.mock import MagicMock

import asyncpg
from fastapi import HTTPException
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.common.base_dto import GenerationModelEnum, MimeTypeEnum
import src.common.events  # noqa: F401  # pylint: disable=unused-import
from src.common.schema.media_item_model import MediaItem
from src.lineage.lineage_builder import LineageEdgeSpec
from src.lineage.lineage_service import LineageService
from src.lineage.repository.lineage_repository import LineageRepository
from src.lineage.schema.item_lineage_model import (
    LineageItemTypeEnum,
    LineageRoleEnum,
)
from src.source_assets.schema.source_asset_model import AssetScopeEnum
from src.users.user_model import UserModel, UserRoleEnum
from src.workspaces.repository.workspace_repository import WorkspaceRepository
from src.workspaces.schema.workspace_model import (
    WorkspaceRoleEnum,
    WorkspaceScopeEnum,
)
from src.workspaces.workspace_auth_guard import WorkspaceAuth
from tests.factories import (
    make_media_item,
    make_source_asset,
    make_user,
    make_workspace,
    make_workspace_member,
)
from tests.postgres_harness import (
    drop_throwaway_db,
    in_worker_thread,
    make_nullpool_session_factory,
    recreate_throwaway_db,
    run_alembic_upgrade,
)

THROWAWAY_DB = "creative_studio_lineage_orm_test"
DB_ERRORS = (
    OSError,
    TimeoutError,
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
)


def _fake_sign_gcs_uri(uri: str) -> str:
    return f"https://signed.example/{uri.removeprefix('gs://')}"


def _make_lineage_service(session: AsyncSession) -> LineageService:
    workspace_repo = WorkspaceRepository(session)
    workspace_auth = WorkspaceAuth(workspace_repo)
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.side_effect = _fake_sign_gcs_uri
    return LineageService(
        lineage_repo=LineageRepository(session),
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=session,
    )


def _to_user_model(user) -> UserModel:
    return UserModel(
        id=user.id,
        email=user.email,
        name=user.name,
        roles=[UserRoleEnum(r) for r in user.roles],
    )


@pytest.fixture(name="pg_db", scope="module")
def fixture_pg_db() -> Iterator[None]:
    """Creates and migrates a throwaway Postgres DB for lineage ORM tests."""
    in_worker_thread(asyncio.run, recreate_throwaway_db(THROWAWAY_DB))
    try:
        run_alembic_upgrade(THROWAWAY_DB, "head")
        yield
    finally:
        with contextlib.suppress(DB_ERRORS):
            in_worker_thread(asyncio.run, drop_throwaway_db(THROWAWAY_DB))


@pytest.mark.anyio
async def test_postgres_multi_hop_cross_workspace_cte_and_prompt_redaction(
    pg_db: None,
) -> None:
    """Real CTE walks multi-hop cross-workspace edges and redacts foreign steps."""
    _ = pg_db
    engine, session_factory = make_nullpool_session_factory(THROWAWAY_DB)
    now = datetime.datetime.now(datetime.UTC)
    try:
        async with session_factory() as session:
            alice = make_user(
                email="alice-lineage@example.com", roles=[UserRoleEnum.USER]
            )
            bob = make_user(
                email="bob-lineage@example.com", roles=[UserRoleEnum.USER]
            )
            admin = make_user(
                email="admin-lineage@example.com", roles=[UserRoleEnum.ADMIN]
            )
            session.add_all([alice, bob, admin])
            await session.flush()

            shared_ws = make_workspace(
                owner_id=bob.id,
                name="Shared Campaign WS",
                scope=WorkspaceScopeEnum.PRIVATE,
            )
            alice_personal = make_workspace(
                owner_id=alice.id,
                name="Alice Personal",
                scope=WorkspaceScopeEnum.PERSONAL,
            )
            bob_personal = make_workspace(
                owner_id=bob.id,
                name="Bob Secret Personal",
                scope=WorkspaceScopeEnum.PERSONAL,
            )
            session.add_all([shared_ws, alice_personal, bob_personal])
            await session.flush()

            session.add_all(
                [
                    make_workspace_member(
                        workspace_id=shared_ws.id,
                        user_id=bob.id,
                        role=WorkspaceRoleEnum.OWNER,
                    ),
                    make_workspace_member(
                        workspace_id=shared_ws.id,
                        user_id=alice.id,
                        role=WorkspaceRoleEnum.EDITOR,
                    ),
                ]
            )
            await session.flush()

            # Spine across 3 workspaces (4 hops):
            # 1. shared_root (shared_ws)
            # 2. shared_edit (shared_ws, edge stored in shared_ws)
            # 3. bob_secret_crop (bob_personal, SOFT-DELETED, edge stored in bob_personal)
            # 4. bob_secret_video (bob_personal, active, edge stored in bob_personal)
            # 5. alice_final (alice_personal, edge stored in alice_personal)
            shared_root = make_source_asset(
                workspace_id=shared_ws.id,
                user_id=bob.id,
                original_filename="campaign_hero.png",
                gcs_uri="gs://bucket/shared_hero.png",
                scope=AssetScopeEnum.PRIVATE,
            )
            shared_edit = make_media_item(
                workspace_id=shared_ws.id,
                user_id=bob.id,
                user_email=bob.email,
                mime_type=MimeTypeEnum.IMAGE_PNG,
                prompt="Shared marble studio edit",
            )
            shared_edit.gcs_uris = [
                "gs://bucket/shared_edit_0.png",
                "gs://bucket/shared_edit_1.png",
            ]
            shared_edit.thumbnail_uris = []

            bob_secret_crop = make_source_asset(
                workspace_id=bob_personal.id,
                user_id=bob.id,
                original_filename="secret_crop.png",
                gcs_uri="gs://bucket/secret_crop.png",
                scope=AssetScopeEnum.PRIVATE,
            )
            bob_secret_crop.deleted_at = now

            bob_secret_video = make_media_item(
                workspace_id=bob_personal.id,
                user_id=bob.id,
                user_email=bob.email,
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI,
                prompt="Top secret Bob personal prompt",
            )
            bob_secret_video.gcs_uris = ["gs://bucket/secret_vid.mp4"]
            bob_secret_video.thumbnail_uris = ["gs://bucket/secret_vid.jpg"]

            alice_final = make_media_item(
                workspace_id=alice_personal.id,
                user_id=alice.id,
                user_email=alice.email,
                mime_type=MimeTypeEnum.VIDEO_MP4,
                model=GenerationModelEnum.GEMINI_OMNI,
                prompt="Alice final golden hour cut",
            )
            alice_final.gcs_uris = ["gs://bucket/alice_final.mp4"]
            alice_final.thumbnail_uris = ["gs://bucket/alice_final.jpg"]

            session.add_all(
                [
                    shared_root,
                    shared_edit,
                    bob_secret_crop,
                    bob_secret_video,
                    alice_final,
                ]
            )
            await session.flush()

            repo = LineageRepository(session)
            await repo.replace_child_edges(
                workspace_id=shared_ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=shared_edit.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                        parent_id=shared_root.id,
                        parent_index=0,
                        role=LineageRoleEnum.IMAGE_EDIT_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Shared marble studio edit",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=bob_personal.id,
                child_type=LineageItemTypeEnum.SOURCE_ASSET,
                child_id=bob_secret_crop.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=shared_edit.id,
                        parent_index=1,
                        role=LineageRoleEnum.CROP_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Secret Bob crop annotation",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=bob_personal.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=bob_secret_video.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                        parent_id=bob_secret_crop.id,
                        parent_index=0,
                        role=LineageRoleEnum.START_FRAME.value,
                        is_primary_parent=True,
                        action_summary="Secret Bob animation prompt",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=alice_personal.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=alice_final.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=bob_secret_video.id,
                        parent_index=0,
                        role=LineageRoleEnum.OMNI_EDIT_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Alice final golden hour cut",
                    )
                ],
            )

            # Verify child-first index exists on item_lineage
            idx_rows = await session.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename = 'item_lineage'"
                )
            )
            index_names = {r[0] for r in idx_rows.fetchall()}
            assert "ix_item_lineage_child_primary" in index_names

            # Verify real multi-hop CTE returns all 4 edges across workspaces
            chain = await repo.get_primary_ancestor_chain(
                workspace_id=alice_personal.id,
                item_type=LineageItemTypeEnum.MEDIA_ITEM,
                item_id=alice_final.id,
            )
            assert len(chain) == 4
            assert [(r.parent_id, r.child_id, r.depth) for r in chain] == [
                (shared_root.id, shared_edit.id, 4),
                (shared_edit.id, bob_secret_crop.id, 3),
                (bob_secret_crop.id, bob_secret_video.id, 2),
                (bob_secret_video.id, alice_final.id, 1),
            ]

            svc = _make_lineage_service(session)
            resp = await svc.get_item_lineage(
                item_type=LineageItemTypeEnum.MEDIA_ITEM,
                item_id=alice_final.id,
                current_user=_to_user_model(alice),
            )
            assert len(resp.spine) == 5

            # Hops 0 & 1 (shared_ws, beyond depth 1): authorized & resolved
            assert resp.spine[0].id == shared_root.id
            assert resp.spine[0].deleted is False
            assert (
                resp.spine[0].thumbnail_url
                == "https://signed.example/bucket/shared_hero.png"
            )
            assert resp.spine[1].id == shared_edit.id
            assert resp.spine[1].deleted is False
            assert resp.spine[1].media_index == 1
            assert (
                resp.spine[1].thumbnail_url
                == "https://signed.example/bucket/shared_edit_1.png"
            )
            assert resp.spine[1].prompt == "Shared marble studio edit"

            # Hop 2 (soft-deleted foreign SourceAsset in bob_personal): fully redacted
            assert resp.spine[2].id == bob_secret_crop.id
            assert resp.spine[2].deleted is True
            assert resp.spine[2].prompt is None
            assert resp.spine[2].role is None
            assert resp.spine[2].mime_type is None
            assert resp.spine[2].thumbnail_url is None
            assert resp.spine[2].created_at is None

            # Hop 3 (active foreign MediaItem in bob_personal): fully redacted
            assert resp.spine[3].id == bob_secret_video.id
            assert resp.spine[3].deleted is True
            assert resp.spine[3].prompt is None
            assert resp.spine[3].role is None
            assert resp.spine[3].mime_type is None
            assert resp.spine[3].model is None
            assert resp.spine[3].thumbnail_url is None
            assert resp.spine[3].preview_url is None
            assert resp.spine[3].created_at is None

            # Hop 4 (target in alice_personal): resolved cleanly
            assert resp.spine[4].id == alice_final.id
            assert resp.spine[4].deleted is False
            assert resp.spine[4].prompt == "Alice final golden hour cut"
            assert resp.spine[4].role == LineageRoleEnum.OMNI_EDIT_SOURCE.value

            # Even global ADMIN cannot inspect Bob's personal ancestors when
            # viewing a target in a shared workspace
            shared_child = make_media_item(
                workspace_id=shared_ws.id,
                user_id=bob.id,
                user_email=bob.email,
                mime_type=MimeTypeEnum.VIDEO_MP4,
                prompt="Shared publish from personal",
            )
            session.add(shared_child)
            await session.flush()
            await repo.replace_child_edges(
                workspace_id=shared_ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=shared_child.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=bob_secret_video.id,
                        parent_index=0,
                        role=LineageRoleEnum.OMNI_EDIT_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Shared publish from personal",
                    )
                ],
            )

            admin_resp = await svc.get_item_lineage(
                item_type=LineageItemTypeEnum.MEDIA_ITEM,
                item_id=shared_child.id,
                current_user=_to_user_model(admin),
            )
            bob_node = next(
                n for n in admin_resp.spine if n.id == bob_secret_video.id
            )
            assert bob_node.deleted is True
            assert bob_node.prompt is None
            assert bob_node.role is None
            assert bob_node.thumbnail_url is None
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_postgres_soft_delete_events_admin_and_tombstones(
    pg_db: None,
) -> None:
    """Real ORM session with events.py preserves admin access and tombstones."""
    _ = pg_db
    engine, session_factory = make_nullpool_session_factory(THROWAWAY_DB)
    now = datetime.datetime.now(datetime.UTC)
    try:
        async with session_factory() as session:
            member = make_user(
                email="member-softdel@example.com", roles=[UserRoleEnum.USER]
            )
            admin = make_user(
                email="admin-softdel@example.com", roles=[UserRoleEnum.ADMIN]
            )
            session.add_all([member, admin])
            await session.flush()

            ws = make_workspace(
                owner_id=member.id,
                name="Soft Delete WS",
                scope=WorkspaceScopeEnum.PRIVATE,
            )
            session.add(ws)
            await session.flush()
            session.add(
                make_workspace_member(
                    workspace_id=ws.id,
                    user_id=member.id,
                    role=WorkspaceRoleEnum.OWNER,
                )
            )
            await session.flush()

            root_asset = make_source_asset(
                workspace_id=ws.id,
                user_id=member.id,
                original_filename="deleted_upload.png",
                gcs_uri="gs://bucket/deleted_upload.png",
            )
            root_asset.deleted_at = now

            mid_media = make_media_item(
                workspace_id=ws.id,
                user_id=member.id,
                user_email=member.email,
                mime_type=MimeTypeEnum.IMAGE_PNG,
                prompt="Soft deleted middle step",
            )
            mid_media.gcs_uris = ["gs://bucket/mid_deleted.png"]
            mid_media.thumbnail_uris = ["gs://bucket/mid_deleted.png"]
            mid_media.deleted_at = now

            active_target = make_media_item(
                workspace_id=ws.id,
                user_id=member.id,
                user_email=member.email,
                mime_type=MimeTypeEnum.VIDEO_MP4,
                prompt="Active video target",
            )
            active_target.gcs_uris = ["gs://bucket/active_target.mp4"]
            active_target.thumbnail_uris = ["gs://bucket/active_target.jpg"]

            deleted_target = make_media_item(
                workspace_id=ws.id,
                user_id=member.id,
                user_email=member.email,
                mime_type=MimeTypeEnum.VIDEO_MP4,
                prompt="Soft deleted video target",
            )
            deleted_target.gcs_uris = ["gs://bucket/deleted_target.mp4"]
            deleted_target.thumbnail_uris = ["gs://bucket/deleted_target.jpg"]
            deleted_target.deleted_at = now

            deleted_derivative = make_media_item(
                workspace_id=ws.id,
                user_id=member.id,
                user_email=member.email,
                mime_type=MimeTypeEnum.VIDEO_MP4,
                prompt="Deleted derivative",
            )
            deleted_derivative.deleted_at = now

            session.add_all(
                [
                    root_asset,
                    mid_media,
                    active_target,
                    deleted_target,
                    deleted_derivative,
                ]
            )
            await session.flush()

            repo = LineageRepository(session)
            await repo.replace_child_edges(
                workspace_id=ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=mid_media.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                        parent_id=root_asset.id,
                        parent_index=0,
                        role=LineageRoleEnum.IMAGE_EDIT_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Soft deleted middle step",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=active_target.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=mid_media.id,
                        parent_index=0,
                        role=LineageRoleEnum.START_FRAME.value,
                        is_primary_parent=True,
                        action_summary="Active video target",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=deleted_target.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=mid_media.id,
                        parent_index=0,
                        role=LineageRoleEnum.START_FRAME.value,
                        is_primary_parent=True,
                        action_summary="Soft deleted video target",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=deleted_derivative.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=active_target.id,
                        parent_index=0,
                        role=LineageRoleEnum.OMNI_EDIT_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Deleted derivative",
                    )
                ],
            )

            # Sanity-check: default ORM SELECT without include_deleted=True
            # strips soft-deleted rows via src.common.events.
            default_lookup = await session.execute(
                select(MediaItem).where(MediaItem.id == mid_media.id)
            )
            assert default_lookup.scalar_one_or_none() is None

            svc = _make_lineage_service(session)

            # 1. Regular user viewing active target sees readable soft-deleted
            # tombstones (metadata + edge_summary/role preserved, URLs stripped)
            # and never sees soft-deleted derivatives.
            member_resp = await svc.get_item_lineage(
                item_type=LineageItemTypeEnum.MEDIA_ITEM,
                item_id=active_target.id,
                current_user=_to_user_model(member),
            )
            assert len(member_resp.spine) == 3
            assert member_resp.spine[0].id == root_asset.id
            assert member_resp.spine[0].deleted is True
            assert member_resp.spine[0].prompt == "Uploaded source removed"
            assert (
                member_resp.spine[0].mime_type == MimeTypeEnum.IMAGE_PNG.value
            )
            assert member_resp.spine[0].thumbnail_url is None

            assert member_resp.spine[1].id == mid_media.id
            assert member_resp.spine[1].deleted is True
            assert member_resp.spine[1].prompt == "Soft deleted middle step"
            assert (
                member_resp.spine[1].role
                == LineageRoleEnum.IMAGE_EDIT_SOURCE.value
            )
            assert (
                member_resp.spine[1].mime_type == MimeTypeEnum.IMAGE_PNG.value
            )
            assert member_resp.spine[1].thumbnail_url is None

            assert member_resp.spine[2].id == active_target.id
            assert member_resp.spine[2].deleted is False
            assert member_resp.derivatives == []

            # 2. Regular user requesting a soft-deleted target gets 404.
            with pytest.raises(HTTPException) as exc_info:
                await svc.get_item_lineage(
                    item_type=LineageItemTypeEnum.MEDIA_ITEM,
                    item_id=deleted_target.id,
                    current_user=_to_user_model(member),
                )
            assert exc_info.value.status_code == 404

            # 3. Global ADMIN can inspect soft-deleted targets and soft-deleted
            # ancestors in authorized shared workspaces with signed URLs.
            admin_resp = await svc.get_item_lineage(
                item_type=LineageItemTypeEnum.MEDIA_ITEM,
                item_id=deleted_target.id,
                current_user=_to_user_model(admin),
            )
            assert len(admin_resp.spine) == 3
            assert admin_resp.spine[0].deleted is True
            assert (
                admin_resp.spine[0].thumbnail_url
                == "https://signed.example/bucket/deleted_upload.png"
            )
            assert admin_resp.spine[1].deleted is True
            assert (
                admin_resp.spine[1].thumbnail_url
                == "https://signed.example/bucket/mid_deleted.png"
            )
            assert admin_resp.spine[2].id == deleted_target.id
            assert admin_resp.spine[2].deleted is True
            assert (
                admin_resp.spine[2].preview_url
                == "https://signed.example/bucket/deleted_target.mp4"
            )
    finally:
        await engine.dispose()


async def _run_system_asset_workspace_auth_scenario() -> None:
    engine, session_factory = make_nullpool_session_factory(THROWAWAY_DB)
    try:
        async with session_factory() as session:
            owner = make_user(email="sys-owner@example.com")
            viewer = make_user(email="sys-viewer@example.com")
            outsider = make_user(email="sys-outsider@example.com")
            admin = make_user(
                email="sys-admin@example.com",
                roles=[UserRoleEnum.USER.value, UserRoleEnum.ADMIN.value],
            )
            session.add_all([owner, viewer, outsider, admin])
            await session.flush()

            private_ws = make_workspace(
                owner_id=owner.id,
                name="Private Team WS",
                scope=WorkspaceScopeEnum.PRIVATE,
            )
            personal_ws = make_workspace(
                owner_id=owner.id,
                name="Owner Personal WS",
                scope=WorkspaceScopeEnum.PERSONAL,
            )
            public_ws = make_workspace(
                owner_id=owner.id,
                name="Public Shared WS",
                scope=WorkspaceScopeEnum.PUBLIC,
            )
            session.add_all([private_ws, personal_ws, public_ws])
            await session.flush()

            session.add_all(
                [
                    make_workspace_member(
                        workspace_id=private_ws.id,
                        user_id=owner.id,
                        role=WorkspaceRoleEnum.OWNER,
                    ),
                    make_workspace_member(
                        workspace_id=private_ws.id,
                        user_id=viewer.id,
                        role=WorkspaceRoleEnum.VIEWER,
                    ),
                    make_workspace_member(
                        workspace_id=personal_ws.id,
                        user_id=owner.id,
                        role=WorkspaceRoleEnum.OWNER,
                    ),
                ]
            )
            await session.flush()

            # 1. SYSTEM asset placed inside PRIVATE workspace
            priv_root = make_media_item(
                workspace_id=private_ws.id,
                user_id=owner.id,
                user_email=owner.email,
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
                prompt="Confidential team root",
            )
            priv_root.gcs_uris = ["gs://bucket/priv_root.png"]
            priv_sys = make_source_asset(
                workspace_id=private_ws.id,
                user_id=owner.id,
                gcs_uri="gs://bucket/priv_sys_garment.png",
                original_filename="priv_sys_garment.png",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                scope=AssetScopeEnum.SYSTEM,
            )
            priv_deriv = make_media_item(
                workspace_id=private_ws.id,
                user_id=owner.id,
                user_email=owner.email,
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
                prompt="Confidential team VTO output",
            )
            priv_deriv.gcs_uris = ["gs://bucket/priv_deriv.png"]

            # 2. SYSTEM assets (active + soft-deleted) inside owner's PERSONAL workspace
            deleted_ts = datetime.datetime.now(datetime.UTC)
            pers_deleted_sys = make_source_asset(
                workspace_id=personal_ws.id,
                user_id=owner.id,
                gcs_uri="gs://bucket/pers_deleted_sys.png",
                original_filename="pers_deleted_sys.png",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                scope=AssetScopeEnum.SYSTEM,
            )
            pers_deleted_sys.deleted_at = deleted_ts
            pers_active_sys = make_source_asset(
                workspace_id=personal_ws.id,
                user_id=owner.id,
                gcs_uri="gs://bucket/pers_active_sys.png",
                original_filename="pers_active_sys.png",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                scope=AssetScopeEnum.SYSTEM,
            )
            pers_deriv = make_media_item(
                workspace_id=personal_ws.id,
                user_id=owner.id,
                user_email=owner.email,
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
                prompt="Owner personal secret derivative",
            )
            pers_deriv.gcs_uris = ["gs://bucket/pers_deriv.png"]

            # 3. SYSTEM asset inside PUBLIC workspace
            pub_root = make_media_item(
                workspace_id=public_ws.id,
                user_id=owner.id,
                user_email=owner.email,
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
                prompt="Public template origin",
            )
            pub_root.gcs_uris = ["gs://bucket/pub_root.png"]
            pub_sys = make_source_asset(
                workspace_id=public_ws.id,
                user_id=owner.id,
                gcs_uri="gs://bucket/pub_sys.png",
                original_filename="pub_sys.png",
                mime_type=MimeTypeEnum.IMAGE_PNG,
                scope=AssetScopeEnum.SYSTEM,
            )
            pub_deriv = make_media_item(
                workspace_id=public_ws.id,
                user_id=owner.id,
                user_email=owner.email,
                mime_type=MimeTypeEnum.IMAGE_PNG,
                model=GenerationModelEnum.GEMINI_2_5_FLASH_IMAGE,
                prompt="Public template derivative",
            )
            pub_deriv.gcs_uris = ["gs://bucket/pub_deriv.png"]
            session.add_all(
                [
                    priv_root,
                    priv_sys,
                    priv_deriv,
                    pers_deleted_sys,
                    pers_active_sys,
                    pers_deriv,
                    pub_root,
                    pub_sys,
                    pub_deriv,
                ]
            )
            await session.flush()

            repo = LineageRepository(session)
            await repo.replace_child_edges(
                workspace_id=private_ws.id,
                child_type=LineageItemTypeEnum.SOURCE_ASSET,
                child_id=priv_sys.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=priv_root.id,
                        parent_index=0,
                        role=LineageRoleEnum.CROP_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Private team crop",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=private_ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=priv_deriv.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                        parent_id=priv_sys.id,
                        parent_index=0,
                        role=LineageRoleEnum.VTO_TOP.value,
                        is_primary_parent=False,
                        action_summary="Private VTO",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=personal_ws.id,
                child_type=LineageItemTypeEnum.SOURCE_ASSET,
                child_id=pers_active_sys.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                        parent_id=pers_deleted_sys.id,
                        parent_index=0,
                        role=LineageRoleEnum.CROP_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Personal crop summary",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=personal_ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=pers_deriv.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                        parent_id=pers_active_sys.id,
                        parent_index=0,
                        role=LineageRoleEnum.VTO_TOP.value,
                        is_primary_parent=False,
                        action_summary="Personal VTO",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=public_ws.id,
                child_type=LineageItemTypeEnum.SOURCE_ASSET,
                child_id=pub_sys.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.MEDIA_ITEM,
                        parent_id=pub_root.id,
                        parent_index=0,
                        role=LineageRoleEnum.CROP_SOURCE.value,
                        is_primary_parent=True,
                        action_summary="Public crop",
                    )
                ],
            )
            await repo.replace_child_edges(
                workspace_id=public_ws.id,
                child_type=LineageItemTypeEnum.MEDIA_ITEM,
                child_id=pub_deriv.id,
                edges=[
                    LineageEdgeSpec(
                        parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                        parent_id=pub_sys.id,
                        parent_index=0,
                        role=LineageRoleEnum.VTO_TOP.value,
                        is_primary_parent=False,
                        action_summary="Public VTO",
                    )
                ],
            )

            svc = _make_lineage_service(session)

            # A. Outsider reading SYSTEM asset in PRIVATE ws: target readable,
            # private ancestor redacted, private leaf summary stripped, derivatives empty.
            outsider_resp = await svc.get_item_lineage(
                item_type=LineageItemTypeEnum.SOURCE_ASSET,
                item_id=priv_sys.id,
                current_user=_to_user_model(outsider),
            )
            assert len(outsider_resp.spine) == 2
            assert outsider_resp.spine[0].deleted is True
            assert outsider_resp.spine[0].prompt == "Original source removed"
            assert outsider_resp.spine[0].thumbnail_url is None
            assert outsider_resp.spine[1].deleted is False
            assert (
                outsider_resp.spine[1].prompt
                == f"Uploaded: {priv_sys.titles[0]}"
            )
            assert outsider_resp.spine[1].role is None
            assert outsider_resp.derivatives == []

            # B. PRIVATE VIEWER and global ADMIN keep full read access on PRIVATE ws.
            for authorized_user in (viewer, admin):
                auth_resp = await svc.get_item_lineage(
                    item_type=LineageItemTypeEnum.SOURCE_ASSET,
                    item_id=priv_sys.id,
                    current_user=_to_user_model(authorized_user),
                )
                assert auth_resp.spine[0].deleted is False
                assert auth_resp.spine[0].prompt == "Confidential team root"
                assert len(auth_resp.derivatives) == 1
                assert auth_resp.derivatives[0].id == priv_deriv.id

            # C. Global ADMIN reading active SYSTEM asset in owner's PERSONAL ws:
            # soft-deleted SYSTEM ancestor redacts (no signed URLs) and derivatives stay empty.
            admin_pers_resp = await svc.get_item_lineage(
                item_type=LineageItemTypeEnum.SOURCE_ASSET,
                item_id=pers_active_sys.id,
                current_user=_to_user_model(admin),
            )
            assert len(admin_pers_resp.spine) == 2
            assert admin_pers_resp.spine[0].deleted is True
            assert admin_pers_resp.spine[0].prompt == "Uploaded source removed"
            assert admin_pers_resp.spine[0].thumbnail_url is None
            assert admin_pers_resp.spine[0].preview_url is None
            assert admin_pers_resp.spine[0].mime_type is None
            assert admin_pers_resp.spine[1].deleted is False
            assert (
                admin_pers_resp.spine[1].prompt
                == f"Uploaded: {pers_active_sys.titles[0]}"
            )
            assert admin_pers_resp.spine[1].role is None
            assert admin_pers_resp.derivatives == []

            # D. Global ADMIN reading soft-deleted SYSTEM target in owner's PERSONAL ws -> 404.
            with pytest.raises(HTTPException) as exc_info:
                await svc.get_item_lineage(
                    item_type=LineageItemTypeEnum.SOURCE_ASSET,
                    item_id=pers_deleted_sys.id,
                    current_user=_to_user_model(admin),
                )
            assert exc_info.value.status_code == 404

            # E. Regular user reading SYSTEM asset in PUBLIC ws sees ancestors + derivatives.
            pub_resp = await svc.get_item_lineage(
                item_type=LineageItemTypeEnum.SOURCE_ASSET,
                item_id=pub_sys.id,
                current_user=_to_user_model(outsider),
            )
            assert pub_resp.spine[0].deleted is False
            assert pub_resp.spine[0].prompt == "Public template origin"
            assert pub_resp.spine[1].role == LineageRoleEnum.CROP_SOURCE.value
            assert len(pub_resp.derivatives) == 1
            assert pub_resp.derivatives[0].id == pub_deriv.id
    finally:
        await engine.dispose()


def test_system_source_asset_workspace_authorization_and_redaction(
    pg_db,
):
    del pg_db
    in_worker_thread(asyncio.run, _run_system_asset_workspace_auth_scenario())
