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
"""Unit tests for LineageService and record_lineage_safely."""

import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
import pytest

from src.common.base_dto import MimeTypeEnum
from src.common.schema.media_item_model import JobStatusEnum, MediaItem
from src.lineage.lineage_builder import ExplicitPrimarySpec
from src.lineage.lineage_service import LineageService, record_lineage_safely
from src.lineage.repository.lineage_repository import AncestorChainRow
from src.lineage.schema.item_lineage_model import (
    ItemLineage,
    LineageItemTypeEnum,
    LineageRoleEnum,
)
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    AssetTypeEnum,
    SourceAsset,
)
from src.users.user_model import UserModel, UserRoleEnum


def _make_user(*, is_admin: bool = False) -> UserModel:
    return UserModel(
        id=1,
        email="creator@example.com",
        name="Creator",
        roles=[UserRoleEnum.ADMIN] if is_admin else [UserRoleEnum.USER],
    )


def _scalars_result(rows: list) -> MagicMock:
    scalars = MagicMock()
    scalars.all.return_value = rows
    res = MagicMock()
    res.scalars.return_value = scalars
    return res


@pytest.mark.anyio
async def test_record_lineage_safely_guards_and_error_recovery():
    # Invalid child_id / workspace_id -> immediate no-op
    mock_db = AsyncMock()
    await record_lineage_safely(
        mock_db,
        workspace_id=0,
        child_type=LineageItemTypeEnum.MEDIA_ITEM,
        child_id=10,
        source_assets=[{"asset_id": 1}],
    )
    mock_db.execute.assert_not_called()

    # Non-async MagicMock DB -> safely skipped without awaiting non-coroutines
    sync_mock_db = MagicMock()
    await record_lineage_safely(
        sync_mock_db,
        workspace_id=1,
        child_type=LineageItemTypeEnum.MEDIA_ITEM,
        child_id=10,
        source_assets=[{"asset_id": 1}],
    )
    sync_mock_db.execute.assert_not_called()

    # skip_if_exists=True short-circuits when edges already present
    with patch(
        "src.lineage.lineage_service.LineageRepository"
    ) as repo_cls_mock:
        repo_inst = AsyncMock()
        repo_inst.has_any_edges_for_child.return_value = True
        repo_cls_mock.return_value = repo_inst

        await record_lineage_safely(
            mock_db,
            workspace_id=1,
            child_type=LineageItemTypeEnum.MEDIA_ITEM,
            child_id=10,
            source_assets=[{"asset_id": 1}],
            skip_if_exists=True,
        )
        repo_inst.has_any_edges_for_child.assert_awaited_once()
        repo_inst.replace_child_edges.assert_not_called()

    # Database failure triggers rollback and never raises
    failing_db = AsyncMock()
    with patch(
        "src.lineage.lineage_service.LineageRepository"
    ) as repo_cls_mock:
        repo_inst = AsyncMock()
        repo_inst.replace_child_edges.side_effect = RuntimeError("DB boom")
        repo_cls_mock.return_value = repo_inst

        await record_lineage_safely(
            failing_db,
            workspace_id=1,
            child_type=LineageItemTypeEnum.MEDIA_ITEM,
            child_id=10,
            explicit_primary=ExplicitPrimarySpec(
                parent_type=LineageItemTypeEnum.SOURCE_ASSET,
                parent_id=5,
                role=LineageRoleEnum.CROP_SOURCE.value,
            ),
        )
        failing_db.rollback.assert_awaited_once()


def _fake_sign_gcs_uri(uri: str) -> str:
    prefix = "gs://"
    trimmed = uri.removeprefix(prefix)
    return f"https://signed.example/{trimmed}"


@pytest.mark.anyio
async def test_get_item_lineage_multi_hop_cross_modal_spine_and_derivatives():
    now = datetime.datetime(2026, 5, 1, 12, 0, tzinfo=datetime.UTC)
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_repo.get_by_id.return_value = MagicMock(id=7)
    workspace_auth = AsyncMock()
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.side_effect = _fake_sign_gcs_uri
    db = AsyncMock()

    # Spine:
    # SourceAsset #10 (uploaded photo)
    #   -> MediaItem #20 (4 image variations; variation #2 chosen next!)
    #   -> SourceAsset #30 (cropped & annotated asset)
    #   -> MediaItem #40 (Start Frame -> Video)
    #   -> MediaItem #50 (Edited with Omni - target item)
    lineage_repo.get_primary_ancestor_chain.return_value = [
        AncestorChainRow(
            id=1,
            child_type="media_item",
            child_id=20,
            child_index=None,
            parent_type="source_asset",
            parent_id=10,
            parent_index=0,
            role="image_edit_source",
            action_summary="Place product on marble pedestal",
            depth=4,
        ),
        AncestorChainRow(
            id=2,
            child_type="source_asset",
            child_id=30,
            child_index=0,
            parent_type="media_item",
            parent_id=20,
            parent_index=2,  # Picks variation #2 of MediaItem #20!
            role="crop_source",
            action_summary="Cropped & annotated",
            depth=3,
        ),
        AncestorChainRow(
            id=3,
            child_type="media_item",
            child_id=40,
            child_index=None,
            parent_type="source_asset",
            parent_id=30,
            parent_index=0,
            role="start_frame",
            action_summary="Camera orbits around pedestal",
            depth=2,
        ),
        AncestorChainRow(
            id=4,
            child_type="media_item",
            child_id=50,
            child_index=None,
            parent_type="media_item",
            parent_id=40,
            parent_index=0,
            role="omni_edit_source",
            action_summary="Add golden hour light rays",
            depth=1,
        ),
    ]

    # Derivatives of MediaItem #50:
    # - MediaItem #60 has both passive + primary edge -> deduplicated to primary
    # - MediaItem #61 is PROCESSING -> filtered out
    # - MediaItem #62 is soft-deleted -> filtered out
    # - SourceAsset #63 is an active cropped asset -> included!
    lineage_repo.get_direct_derivative_edges.return_value = [
        ItemLineage(
            id=10,
            workspace_id=7,
            child_type="media_item",
            child_id=60,
            parent_type="media_item",
            parent_id=50,
            parent_index=0,
            role="video_reference",
            is_primary_parent=False,
        ),
        ItemLineage(
            id=11,
            workspace_id=7,
            child_type="media_item",
            child_id=60,
            parent_type="media_item",
            parent_id=50,
            parent_index=0,
            role="omni_edit_source",
            is_primary_parent=True,
            action_summary="Add rain reflections",
        ),
        ItemLineage(
            id=12,
            workspace_id=7,
            child_type="media_item",
            child_id=61,
            parent_type="media_item",
            parent_id=50,
            parent_index=0,
            role="omni_edit_source",
            is_primary_parent=True,
            action_summary="In progress edit",
        ),
        ItemLineage(
            id=13,
            workspace_id=7,
            child_type="media_item",
            child_id=62,
            parent_type="media_item",
            parent_id=50,
            parent_index=0,
            role="omni_edit_source",
            is_primary_parent=True,
            action_summary="Deleted edit",
        ),
        ItemLineage(
            id=14,
            workspace_id=7,
            child_type="source_asset",
            child_id=63,
            parent_type="media_item",
            parent_id=50,
            parent_index=0,
            role="crop_source",
            is_primary_parent=True,
            action_summary="Cropped frame",
        ),
    ]

    m20 = MediaItem(
        id=20,
        workspace_id=7,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model="gemini-2.5-flash-image",
        original_prompt="Place product on marble pedestal",
        gcs_uris=[
            "gs://b/m20_0.png",
            "gs://b/m20_1.png",
            "gs://b/m20_2.png",
        ],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )
    m40 = MediaItem(
        id=40,
        workspace_id=7,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        model="veo-3.1-generate-001",
        original_prompt="Camera orbits around pedestal",
        gcs_uris=["gs://b/m40.mp4"],
        thumbnail_uris=["gs://b/m40_thumb.jpg"],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )
    m50 = MediaItem(
        id=50,
        workspace_id=7,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        model="veo-3.1-lite-generate-001",
        original_prompt="Add golden hour light rays",
        gcs_uris=["gs://b/m50.mp4"],
        thumbnail_uris=["gs://b/m50_thumb.jpg"],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )
    m60 = MediaItem(
        id=60,
        workspace_id=7,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        model="veo-3.1-lite-generate-001",
        original_prompt="Add rain reflections",
        gcs_uris=["gs://b/m60.mp4"],
        thumbnail_uris=["gs://b/m60_thumb.jpg"],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )
    m61_processing = MediaItem(
        id=61,
        workspace_id=7,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        status=JobStatusEnum.PROCESSING,
    )
    m62_deleted = MediaItem(
        id=62,
        workspace_id=7,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        status=JobStatusEnum.COMPLETED,
        deleted_at=now,
    )

    a10 = SourceAsset(
        id=10,
        workspace_id=7,
        scope=AssetScopeEnum.PRIVATE,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_JPEG,
        original_filename="bottle.jpg",
        gcs_uri="gs://b/a10.jpg",
        created_at=now,
    )
    a30 = SourceAsset(
        id=30,
        workspace_id=7,
        scope=AssetScopeEnum.PRIVATE,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_filename="cropped.png",
        gcs_uri="gs://b/a30.png",
        created_at=now,
    )
    a63 = SourceAsset(
        id=63,
        workspace_id=7,
        scope=AssetScopeEnum.PRIVATE,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_filename="frame_crop.png",
        gcs_uri="gs://b/a63.png",
        created_at=now,
    )

    # 1st: target lookup; 2nd: batch media lookup; 3rd: batch asset lookup
    db.execute.side_effect = [
        _scalars_result([m50]),
        _scalars_result([m20, m40, m50, m60, m61_processing, m62_deleted]),
        _scalars_result([a10, a30, a63]),
    ]

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    resp = await svc.get_item_lineage(
        item_type=LineageItemTypeEnum.MEDIA_ITEM,
        item_id=50,
        current_user=_make_user(),
    )

    assert [(n.item_type, n.id, n.media_index) for n in resp.spine] == [
        (LineageItemTypeEnum.SOURCE_ASSET, 10, 0),
        (LineageItemTypeEnum.MEDIA_ITEM, 20, 2),
        (LineageItemTypeEnum.SOURCE_ASSET, 30, 0),
        (LineageItemTypeEnum.MEDIA_ITEM, 40, 0),
        (LineageItemTypeEnum.MEDIA_ITEM, 50, 0),
    ]
    assert resp.spine[0].prompt == "Uploaded: bottle.jpg"
    assert resp.spine[1].thumbnail_url == "https://signed.example/b/m20_2.png"
    assert resp.spine[2].prompt == "Cropped & annotated"
    assert resp.spine[3].role == "start_frame"
    assert resp.spine[4].prompt == "Add golden hour light rays"

    assert [(d.item_type, d.id, d.role) for d in resp.derivatives] == [
        (LineageItemTypeEnum.MEDIA_ITEM, 60, "omni_edit_source"),
        (LineageItemTypeEnum.SOURCE_ASSET, 63, "crop_source"),
    ]


@pytest.mark.anyio
async def test_get_item_lineage_tombstones_youtube_and_system_asset_auth():
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_auth = AsyncMock()
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.side_effect = _fake_sign_gcs_uri
    db = AsyncMock()

    # Target is a SYSTEM SourceAsset -> target stays readable while workspace_auth
    # checks whether workspace 1's ancestors/derivatives are also readable.
    sys_target = SourceAsset(
        id=99,
        workspace_id=1,
        scope=AssetScopeEnum.SYSTEM,
        asset_type=AssetTypeEnum.YOUTUBE_VIDEO,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        original_filename="demo_yt",
        external_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    deleted_parent = MediaItem(
        id=11,
        workspace_id=1,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_prompt="Deleted root prompt",
        gcs_uris=["gs://b/secret.png"],
        status=JobStatusEnum.COMPLETED,
        deleted_at=datetime.datetime.now(datetime.UTC),
    )

    lineage_repo.get_primary_ancestor_chain.return_value = [
        AncestorChainRow(
            id=1,
            child_type="media_item",
            child_id=12,  # missing row altogether
            child_index=None,
            parent_type="media_item",
            parent_id=11,  # soft-deleted row
            parent_index=0,
            role="image_edit_source",
            action_summary="Missing step edit",
            depth=2,
        ),
        AncestorChainRow(
            id=2,
            child_type="source_asset",
            child_id=99,
            child_index=0,
            parent_type="media_item",
            parent_id=12,
            parent_index=0,
            role="crop_source",
            action_summary="Extracted clip",
            depth=1,
        ),
    ]
    lineage_repo.get_direct_derivative_edges.return_value = []

    db.execute.side_effect = [
        _scalars_result([sys_target]),
        _scalars_result([deleted_parent]),
        _scalars_result([sys_target]),
    ]

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    user = _make_user(is_admin=False)
    resp = await svc.get_item_lineage(
        item_type=LineageItemTypeEnum.SOURCE_ASSET,
        item_id=99,
        current_user=user,
    )
    workspace_auth.authorize.assert_awaited_once_with(workspace_id=1, user=user)

    # Step 0: soft-deleted root -> tombstone without presigned URLs
    assert resp.spine[0].deleted is True
    assert resp.spine[0].thumbnail_url is None
    assert resp.spine[0].prompt == "Deleted root prompt"
    # Step 1: missing row -> fails closed without leaking edge summary or role
    assert resp.spine[1].deleted is True
    assert resp.spine[1].prompt is None
    assert resp.spine[1].role is None
    # Step 2: YouTube asset -> YouTube thumbnail + external preview URL
    assert (
        resp.spine[2].thumbnail_url
        == "https://img.youtube.com/vi/dQw4w9WgXcQ/mqdefault.jpg"
    )
    assert (
        resp.spine[2].preview_url
        == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    )


@pytest.mark.anyio
async def test_get_item_lineage_raises_404_for_missing_targets():
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_auth = AsyncMock()
    iam_signer = MagicMock()
    db = AsyncMock()
    db.execute.return_value = _scalars_result([])

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    with pytest.raises(HTTPException) as exc_info:
        await svc.get_item_lineage(
            item_type=LineageItemTypeEnum.MEDIA_ITEM,
            item_id=404,
            current_user=_make_user(),
        )
    assert exc_info.value.status_code == 404

    with pytest.raises(HTTPException) as asset_exc:
        await svc.get_item_lineage(
            item_type=LineageItemTypeEnum.SOURCE_ASSET,
            item_id=404,
            current_user=_make_user(),
        )
    assert asset_exc.value.status_code == 404


@pytest.mark.anyio
async def test_get_item_lineage_resolves_shared_ancestors_and_redacts_foreign():
    now = datetime.datetime(2026, 5, 2, 10, 0, tzinfo=datetime.UTC)
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_repo.get_by_id.return_value = MagicMock(id=11)
    workspace_auth = AsyncMock()

    async def _auth_side_effect(*, workspace_id: int, **_kwargs):
        if workspace_id in (11, 22):
            return MagicMock(id=workspace_id)
        raise HTTPException(status_code=403, detail="Forbidden")

    workspace_auth.authorize.side_effect = _auth_side_effect
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.side_effect = _fake_sign_gcs_uri
    db = AsyncMock()

    # Spine in personal ws 11:
    # SourceAsset #10 (shared ws 22) -> MediaItem #20 (shared ws 22)
    #   -> MediaItem #30 (unauthorized ws 99)
    #   -> SourceAsset #40 (SYSTEM asset in ws 88)
    #   -> MediaItem #200 (target in personal ws 11)
    lineage_repo.get_primary_ancestor_chain.return_value = [
        AncestorChainRow(
            id=1,
            child_type="media_item",
            child_id=20,
            child_index=0,
            parent_type="source_asset",
            parent_id=10,
            parent_index=0,
            role="image_edit_source",
            action_summary="Edit shared photo",
            depth=4,
        ),
        AncestorChainRow(
            id=2,
            child_type="media_item",
            child_id=30,
            child_index=0,
            parent_type="media_item",
            parent_id=20,
            parent_index=0,
            role="image_edit_source",
            action_summary="Top secret foreign action summary",
            depth=3,
        ),
        AncestorChainRow(
            id=3,
            child_type="source_asset",
            child_id=40,
            child_index=0,
            parent_type="media_item",
            parent_id=30,
            parent_index=0,
            role="crop_source",
            action_summary="System crop",
            depth=2,
        ),
        AncestorChainRow(
            id=4,
            child_type="media_item",
            child_id=200,
            child_index=0,
            parent_type="source_asset",
            parent_id=40,
            parent_index=0,
            role="start_frame",
            action_summary="Animate in My Workspace",
            depth=1,
        ),
    ]
    # Derivative pointing to a row in ws 22 must still be filtered out
    lineage_repo.get_direct_derivative_edges.return_value = [
        ItemLineage(
            id=50,
            workspace_id=11,
            child_type="media_item",
            child_id=300,
            parent_type="media_item",
            parent_id=200,
            parent_index=0,
            role="omni_edit_source",
            is_primary_parent=True,
            action_summary="Foreign derivative",
        ),
    ]

    a10_shared = SourceAsset(
        id=10,
        workspace_id=22,
        scope=AssetScopeEnum.PRIVATE,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_filename="shared_photo.png",
        gcs_uri="gs://b/shared_photo.png",
        created_at=now,
    )
    m20_shared = MediaItem(
        id=20,
        workspace_id=22,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model="gemini-2.5-flash-image",
        original_prompt="Shared campaign hero",
        gcs_uris=["gs://b/shared_m20.png"],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )
    m30_forbidden = MediaItem(
        id=30,
        workspace_id=99,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model="gemini-2.5-flash-image",
        original_prompt="Top secret foreign prompt",
        gcs_uris=["gs://b/secret_m30.png"],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )
    a40_system = SourceAsset(
        id=40,
        workspace_id=88,
        scope=AssetScopeEnum.SYSTEM,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_filename="system_ref.png",
        gcs_uri="gs://b/system_ref.png",
        created_at=now,
    )
    m200_target = MediaItem(
        id=200,
        workspace_id=11,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        model="veo-3.1-generate-001",
        original_prompt="Animate in My Workspace",
        gcs_uris=["gs://b/m200.mp4"],
        thumbnail_uris=["gs://b/m200_thumb.jpg"],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )
    m300_foreign_deriv = MediaItem(
        id=300,
        workspace_id=22,
        mime_type=MimeTypeEnum.VIDEO_MP4,
        model="veo-3.1-generate-001",
        original_prompt="Foreign derivative",
        gcs_uris=["gs://b/m300.mp4"],
        status=JobStatusEnum.COMPLETED,
        created_at=now,
    )

    db.execute.side_effect = [
        _scalars_result([m200_target]),
        _scalars_result(
            [m20_shared, m30_forbidden, m200_target, m300_foreign_deriv]
        ),
        _scalars_result([a10_shared, a40_system]),
    ]

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    resp = await svc.get_item_lineage(
        item_type=LineageItemTypeEnum.MEDIA_ITEM,
        item_id=200,
        current_user=_make_user(is_admin=False),
    )

    # Readable shared ancestors resolve cleanly with signed URLs
    assert resp.spine[0].deleted is False
    assert resp.spine[0].prompt == "Uploaded: shared_photo.png"
    assert (
        resp.spine[0].thumbnail_url
        == "https://signed.example/b/shared_photo.png"
    )
    assert resp.spine[1].deleted is False
    assert (
        resp.spine[1].thumbnail_url == "https://signed.example/b/shared_m20.png"
    )

    # Unauthorized foreign ancestor fails closed as a redacted tombstone
    assert resp.spine[2].deleted is True
    assert resp.spine[2].thumbnail_url is None
    assert resp.spine[2].preview_url is None
    assert resp.spine[2].mime_type is None
    assert resp.spine[2].model is None
    assert resp.spine[2].created_at is None
    assert resp.spine[2].prompt is None
    assert resp.spine[2].role is None

    # SYSTEM SourceAsset in unauthorized ws 88 stays visible, but incoming private
    # edge summary/role from ws 88 is redacted to its own asset label
    assert resp.spine[3].deleted is False
    assert resp.spine[3].prompt == "Uploaded: system_ref.png"
    assert resp.spine[3].role is None
    assert (
        resp.spine[3].thumbnail_url == "https://signed.example/b/system_ref.png"
    )

    # Target node resolves normally
    assert resp.spine[4].id == 200
    assert resp.spine[4].deleted is False

    # Derivatives remain strictly scoped to the target workspace
    assert resp.derivatives == []

    # Every distinct foreign workspace is authorized once each (including ws 88)
    authorized_ws_calls = [
        call.kwargs["workspace_id"]
        for call in workspace_auth.authorize.await_args_list
    ]
    assert authorized_ws_calls == [11, 22, 88, 99]


@pytest.mark.anyio
async def test_get_item_lineage_admin_cannot_see_unauthorized_personal_root():
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_repo.get_by_id.return_value = MagicMock(id=11)
    workspace_auth = AsyncMock()

    async def _auth_side_effect(*, workspace_id: int, **_kwargs):
        if workspace_id == 11:
            return MagicMock(id=11)
        raise HTTPException(status_code=403, detail="Personal workspace denied")

    workspace_auth.authorize.side_effect = _auth_side_effect
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.side_effect = _fake_sign_gcs_uri
    db = AsyncMock()

    lineage_repo.get_primary_ancestor_chain.return_value = [
        AncestorChainRow(
            id=1,
            child_type="media_item",
            child_id=201,
            child_index=0,
            parent_type="media_item",
            parent_id=90,
            parent_index=0,
            role="image_edit_source",
            action_summary="Derived edit",
            depth=1,
        )
    ]
    lineage_repo.get_direct_derivative_edges.return_value = []

    other_personal_root = MediaItem(
        id=90,
        workspace_id=77,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model="gemini-2.5-flash-image",
        original_prompt="Private personal prompt",
        gcs_uris=["gs://b/private_90.png"],
        status=JobStatusEnum.COMPLETED,
    )
    target = MediaItem(
        id=201,
        workspace_id=11,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model="gemini-2.5-flash-image",
        original_prompt="Derived edit",
        gcs_uris=["gs://b/m201.png"],
        status=JobStatusEnum.COMPLETED,
    )
    db.execute.side_effect = [
        _scalars_result([target]),
        _scalars_result([other_personal_root, target]),
        _scalars_result([]),
    ]

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    resp = await svc.get_item_lineage(
        item_type=LineageItemTypeEnum.MEDIA_ITEM,
        item_id=201,
        current_user=_make_user(is_admin=True),
    )

    # Even global ADMIN gets a redacted tombstone for foreign personal roots
    assert resp.spine[0].deleted is True
    assert resp.spine[0].prompt == "Original source removed"
    assert resp.spine[0].thumbnail_url is None
    assert resp.spine[0].mime_type is None


@pytest.mark.anyio
async def test_get_item_lineage_system_asset_in_unauthorized_workspace_redacts():
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_auth = AsyncMock()
    workspace_auth.authorize.side_effect = HTTPException(
        status_code=403, detail="Workspace access denied"
    )
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.side_effect = _fake_sign_gcs_uri
    db = AsyncMock()

    sys_target = SourceAsset(
        id=99,
        workspace_id=77,
        scope=AssetScopeEnum.SYSTEM,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_filename="public_garment.png",
        gcs_uri="gs://b/system_garment.png",
    )
    private_ancestor = MediaItem(
        id=11,
        workspace_id=77,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model="gemini-2.5-flash-image",
        original_prompt="Confidential personal root prompt",
        gcs_uris=["gs://b/private_root.png"],
        status=JobStatusEnum.COMPLETED,
    )
    private_derivative = MediaItem(
        id=55,
        workspace_id=77,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        model="gemini-2.5-flash-image",
        original_prompt="Confidential personal VTO output",
        gcs_uris=["gs://b/private_vto.png"],
        status=JobStatusEnum.COMPLETED,
    )

    lineage_repo.get_primary_ancestor_chain.return_value = [
        AncestorChainRow(
            id=1,
            child_type="source_asset",
            child_id=99,
            child_index=0,
            parent_type="media_item",
            parent_id=11,
            parent_index=0,
            role="crop_source",
            action_summary="Private crop note",
            depth=1,
        )
    ]
    lineage_repo.get_direct_derivative_edges.return_value = [
        ItemLineage(
            id=2,
            workspace_id=77,
            child_type="media_item",
            child_id=55,
            child_index=0,
            parent_type="source_asset",
            parent_id=99,
            parent_index=0,
            role="vto_top",
            is_primary_parent=False,
            action_summary="Confidential personal VTO output",
        )
    ]

    db.execute.side_effect = [
        _scalars_result([sys_target]),
        _scalars_result([private_ancestor, private_derivative]),
        _scalars_result([sys_target]),
    ]

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    resp = await svc.get_item_lineage(
        item_type=LineageItemTypeEnum.SOURCE_ASSET,
        item_id=99,
        current_user=_make_user(is_admin=False),
    )

    assert len(resp.spine) == 2
    # Private ancestor in ws 77 must fail closed as a redacted tombstone
    assert resp.spine[0].deleted is True
    assert resp.spine[0].prompt == "Original source removed"
    assert resp.spine[0].mime_type is None
    assert resp.spine[0].model is None
    assert resp.spine[0].thumbnail_url is None
    assert resp.spine[0].preview_url is None
    # Active SYSTEM target itself stays visible, but private incoming edge metadata is stripped
    assert resp.spine[1].id == 99
    assert resp.spine[1].deleted is False
    assert resp.spine[1].prompt == "Uploaded: public_garment.png"
    assert resp.spine[1].role is None
    assert (
        resp.spine[1].thumbnail_url
        == "https://signed.example/b/system_garment.png"
    )
    # Derivatives in unauthorized ws 77 must be omitted entirely
    assert resp.derivatives == []
    workspace_auth.authorize.assert_awaited_once()
    lineage_repo.get_direct_derivative_edges.assert_not_awaited()


@pytest.mark.anyio
async def test_get_item_lineage_system_asset_missing_workspace_404_redacts():
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_auth = AsyncMock()
    workspace_auth.authorize.side_effect = HTTPException(
        status_code=404, detail="Workspace not found"
    )
    iam_signer = MagicMock()
    iam_signer.generate_presigned_url.side_effect = _fake_sign_gcs_uri
    db = AsyncMock()

    sys_target = SourceAsset(
        id=101,
        workspace_id=808,
        scope=AssetScopeEnum.SYSTEM,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_filename="orphan_system.png",
        gcs_uri="gs://b/orphan_system.png",
    )
    orphan_ancestor = MediaItem(
        id=100,
        workspace_id=808,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_prompt="Orphaned workspace prompt",
        gcs_uris=["gs://b/orphan_parent.png"],
        status=JobStatusEnum.COMPLETED,
    )
    lineage_repo.get_primary_ancestor_chain.return_value = [
        AncestorChainRow(
            id=1,
            child_type="source_asset",
            child_id=101,
            child_index=0,
            parent_type="media_item",
            parent_id=100,
            parent_index=0,
            role="crop_source",
            action_summary="Orphan crop",
            depth=1,
        )
    ]
    db.execute.side_effect = [
        _scalars_result([sys_target]),
        _scalars_result([orphan_ancestor]),
        _scalars_result([sys_target]),
    ]

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    resp = await svc.get_item_lineage(
        item_type=LineageItemTypeEnum.SOURCE_ASSET,
        item_id=101,
        current_user=_make_user(is_admin=False),
    )

    assert resp.spine[0].deleted is True
    assert resp.spine[0].prompt == "Original source removed"
    assert resp.spine[0].thumbnail_url is None
    assert resp.spine[1].id == 101
    assert resp.spine[1].deleted is False
    assert resp.spine[1].prompt == "Uploaded: orphan_system.png"
    assert resp.spine[1].role is None
    assert resp.derivatives == []
    lineage_repo.get_direct_derivative_edges.assert_not_awaited()


@pytest.mark.anyio
async def test_get_item_lineage_deleted_system_asset_unreadable_ws_404_admin():
    lineage_repo = AsyncMock()
    workspace_repo = AsyncMock()
    workspace_auth = AsyncMock()
    workspace_auth.authorize.side_effect = HTTPException(
        status_code=403, detail="Personal workspace denied"
    )
    iam_signer = MagicMock()
    db = AsyncMock()

    deleted_sys_target = SourceAsset(
        id=102,
        workspace_id=909,
        scope=AssetScopeEnum.SYSTEM,
        asset_type=AssetTypeEnum.GENERIC_IMAGE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
        original_filename="deleted_personal_sys.png",
        gcs_uri="gs://b/deleted_personal_sys.png",
        deleted_at=datetime.datetime.now(datetime.UTC),
    )
    db.execute.return_value = _scalars_result([deleted_sys_target])

    svc = LineageService(
        lineage_repo=lineage_repo,
        workspace_repo=workspace_repo,
        workspace_auth=workspace_auth,
        iam_signer_credentials=iam_signer,
        db=db,
    )
    with pytest.raises(HTTPException) as exc_info:
        await svc.get_item_lineage(
            item_type=LineageItemTypeEnum.SOURCE_ASSET,
            item_id=102,
            current_user=_make_user(is_admin=True),
        )
    assert exc_info.value.status_code == 404
    lineage_repo.get_primary_ancestor_chain.assert_not_awaited()
    lineage_repo.get_direct_derivative_edges.assert_not_awaited()
