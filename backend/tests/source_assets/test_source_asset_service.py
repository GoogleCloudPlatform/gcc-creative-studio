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
"""Tests for Source Asset Service."""


import io
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from PIL import Image as PILImage

from src.common.base_dto import AspectRatioEnum, MimeTypeEnum
from src.common.storage_service import validate_app_gcs_uri
from src.config.config_service import config_service
from src.source_assets.dto.finalize_upload_dto import (
    FinalizeSourceAssetUploadDto,
)
from src.source_assets.schema.source_asset_model import (
    AssetScopeEnum,
    AssetTypeEnum,
    SourceAssetModel,
)
from src.source_assets.source_asset_service import (
    MAX_INLINE_THUMBNAIL_BYTES,
    SourceAssetService,
    _resolve_safe_temp_path,
    _sanitize_filename,
)
from src.users.user_model import UserModel


def get_dummy_image_bytes():
    img = PILImage.new("RGB", (160, 90), color="blue")  # 16:9 ratio dummy
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture(name="mock_dependencies")
def fixture_mock_dependencies():
    return {
        "repo": AsyncMock(),
        "user_repo": AsyncMock(),
        "gcs_service": MagicMock(bucket_name="bucket"),
        "iam_signer": MagicMock(),
        "imagen_service": AsyncMock(),
        "tags_repo": AsyncMock(),
    }


@pytest.fixture(name="service")
def fixture_service(mock_dependencies):
    return SourceAssetService(
        repo=mock_dependencies["repo"],
        user_repo=mock_dependencies["user_repo"],
        gcs_service=mock_dependencies["gcs_service"],
        iam_signer=mock_dependencies["iam_signer"],
        imagen_service=mock_dependencies["imagen_service"],
        tags_repo=mock_dependencies["tags_repo"],
    )


@pytest.fixture(name="sample_user")
def fixture_sample_user():
    return UserModel(
        id=1, email="test@example.com", name="Test User", roles=["user"]
    )


@pytest.mark.anyio
async def test_get_and_validate_aspect_ratio_image_deduced(service):
    contents = get_dummy_image_bytes()
    # 160x90 is 16:9
    ratio = await service._get_and_validate_aspect_ratio(
        contents=contents,
        is_video=False,
    )
    assert ratio == AspectRatioEnum.RATIO_16_9


@pytest.mark.anyio
async def test_get_and_validate_aspect_ratio_image_provided_valid(service):
    contents = b"irrelevant_bytes"
    ratio = await service._get_and_validate_aspect_ratio(
        contents=contents,
        is_video=False,
        provided_aspect_ratio="9:16",
    )
    assert ratio == AspectRatioEnum.RATIO_9_16


@pytest.mark.anyio
async def test_get_and_validate_aspect_ratio_image_provided_invalid(service):
    contents = b"irrelevant_bytes"
    with pytest.raises(HTTPException) as exc_info:
        await service._get_and_validate_aspect_ratio(
            contents=contents,
            is_video=False,
            provided_aspect_ratio="invalid_ratio",
        )
    assert exc_info.value.status_code == 400


@pytest.mark.anyio
async def test_upload_asset_success_image(
    service, mock_dependencies, sample_user
):
    # Setup Mocks
    mock_dependencies["repo"].find_by_hash.return_value = None  # No duplicate
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/asset.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    # Setup create returns saved object
    saved_asset = SourceAssetModel(
        id=10,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].create.return_value = saved_asset

    contents = get_dummy_image_bytes()

    response = await service.upload_asset(
        user=sample_user,
        file_bytes=contents,
        filename="test.png",
        workspace_id=1,
        mime_type="image/png",
    )

    assert response.id == 10
    assert response.presigned_url == "https://signed.url"
    import hashlib

    expected_hash = hashlib.sha256(contents).hexdigest()
    mock_dependencies["repo"].find_by_hash.assert_called_once_with(
        sample_user.id, expected_hash, 1
    )
    mock_dependencies["repo"].create.assert_called_once()
    assert mock_dependencies["gcs_service"].store_to_gcs.call_count == 2
    thumb_call = mock_dependencies["gcs_service"].store_to_gcs.call_args_list[1]
    assert thumb_call.kwargs["file_name"] == "thumbnail.webp"
    assert thumb_call.kwargs["mime_type"] == "image/webp"


@pytest.mark.anyio
async def test_upload_asset_duplicate(service, mock_dependencies, sample_user):
    # Setup duplicate found
    existing = SourceAssetModel(
        id=5,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].find_by_hash.return_value = existing
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    contents = get_dummy_image_bytes()

    response = await service.upload_asset(
        user=sample_user,
        file_bytes=contents,
        filename="test.png",
        workspace_id=1,
        mime_type="image/png",
    )

    assert response.id == 5
    import hashlib

    expected_hash = hashlib.sha256(contents).hexdigest()
    mock_dependencies["repo"].find_by_hash.assert_called_once_with(
        sample_user.id, expected_hash, 1
    )
    mock_dependencies["repo"].create.assert_not_called()  # Did not save new
    mock_dependencies[
        "gcs_service"
    ].store_to_gcs.assert_not_called()  # Did not upload


@pytest.mark.anyio
async def test_delete_asset(service, mock_dependencies):
    # Setup
    asset = SourceAssetModel(
        id=1,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].get_by_id.return_value = asset
    mock_dependencies["repo"].soft_delete.return_value = True
    deleter = UserModel(
        id=2, email="deleter@test.com", name="Deleter", roles=[]
    )

    with patch(
        "src.source_assets.source_asset_service.WorkspaceAuth.authorize_write",
        new=AsyncMock(),
    ) as mock_auth_write:
        result = await service.delete_asset(asset_id=1, current_user=deleter)

    assert result is True
    mock_auth_write.assert_awaited_once_with(1, deleter)
    mock_dependencies["repo"].soft_delete.assert_called_once_with(
        1, deleted_by=2
    )


@pytest.mark.anyio
async def test_delete_asset_not_found(service, mock_dependencies, sample_user):
    mock_dependencies["repo"].get_by_id.return_value = None

    result = await service.delete_asset(asset_id=1, current_user=sample_user)

    assert result is False
    mock_dependencies["repo"].soft_delete.assert_not_called()


@pytest.mark.anyio
@patch("src.source_assets.source_asset_service.get_video_dimensions")
@patch("src.source_assets.source_asset_service.generate_thumbnail")
async def test_upload_asset_video(
    mock_generate_thumbnail,
    mock_get_dimensions,
    service,
    mock_dependencies,
    sample_user,
):
    # Setup Mocks
    mock_get_dimensions.return_value = (1920, 1080)  # 16:9
    mock_generate_thumbnail.return_value = "/tmp/thumb.png"
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].upload_file_to_gcs.return_value = (
        "gs://bucket/vid.mp4"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    saved_asset = SourceAssetModel(
        id=20,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="v",
        file_hash="h2",
        mime_type=MimeTypeEnum.VIDEO_MP4,
    )
    mock_dependencies["repo"].create.return_value = saved_asset

    response = await service.upload_asset(
        user=sample_user,
        file_bytes=b"fake_video_bytes",
        filename="test.mp4",
        workspace_id=1,
        mime_type="video/mp4",
    )

    assert response.id == 20
    mock_dependencies["gcs_service"].upload_file_to_gcs.assert_called()
    mock_generate_thumbnail.assert_called_once()


@pytest.mark.anyio
async def test_upload_asset_with_upscale(
    service, mock_dependencies, sample_user
):
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        f"gs://{bucket}/orig.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    # Mock Upscale Result
    mock_upscaled = MagicMock()
    mock_upscaled.image.gcs_uri = f"gs://{bucket}/upscaled.png"
    mock_dependencies["imagen_service"].upscale_image.return_value = (
        mock_upscaled
    )

    saved_asset = SourceAssetModel(
        id=30,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="u",
        file_hash="h3",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].create.return_value = saved_asset

    contents = get_dummy_image_bytes()

    response = await service.upload_asset(
        user=sample_user,
        file_bytes=contents,
        filename="test.png",
        workspace_id=1,
        mime_type="image/png",
        upscale_factor="x2",
        enhance_input_image=True,
        image_preservation_factor=0.8,
    )

    assert response.id == 30
    mock_dependencies["imagen_service"].upscale_image.assert_called_once()
    called_dto = mock_dependencies[
        "imagen_service"
    ].upscale_image.call_args.args[0]
    assert called_dto.enhance_input_image is True
    assert called_dto.image_preservation_factor == 0.8


@pytest.mark.anyio
async def test_get_all_vto_assets(service, mock_dependencies, sample_user):

    mock_asset1 = SourceAssetModel(
        id=1,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b/1",
        original_filename="m",
        file_hash="h1",
        mime_type=MimeTypeEnum.IMAGE_PNG,
        asset_type=AssetTypeEnum.VTO_PERSON_MALE,
    )
    mock_asset2 = SourceAssetModel(
        id=2,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b/2",
        original_filename="f",
        file_hash="h2",
        mime_type=MimeTypeEnum.IMAGE_PNG,
        asset_type=AssetTypeEnum.VTO_PERSON_FEMALE,
    )

    mock_dependencies[
        "repo"
    ].find_system_and_private_assets_by_types.return_value = [
        mock_asset1,
        mock_asset2,
    ]
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    result = await service.get_all_vto_assets(user=sample_user)

    assert len(result.male_models) == 1
    assert len(result.female_models) == 1
    mock_dependencies[
        "repo"
    ].find_system_and_private_assets_by_types.assert_called_once()


@pytest.mark.anyio
async def test_convert_to_png_success(service):
    # Setup mock UploadFile
    mock_file = AsyncMock()
    mock_file.filename = "image.png"
    mock_file.content_type = "image/png"
    mock_file.read.return_value = get_dummy_image_bytes()

    png_bytes = await service.convert_to_png(mock_file)
    assert png_bytes is not None
    assert len(png_bytes) > 0


@pytest.mark.anyio
async def test_get_asset_by_id_authorized_owner(
    service,
    mock_dependencies,
    sample_user,
):
    asset = SourceAssetModel(
        id=40,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h4",
        scope=AssetScopeEnum.PRIVATE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].get_by_id.return_value = asset
    mock_dependencies["user_repo"].get_by_id.return_value = sample_user
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    with patch(
        "src.source_assets.source_asset_service.WorkspaceAuth.authorize",
        new=AsyncMock(),
    ) as mock_auth:
        response = await service.get_asset_by_id(asset_id=40, user=sample_user)

    assert response is not None
    mock_auth.assert_awaited_once_with(1, sample_user)
    assert response.id == 40
    assert response.user_email == "test@example.com"


@pytest.mark.anyio
async def test_get_asset_by_id_unauthorized_returns_none_for_404(
    service,
    mock_dependencies,
    sample_user,
):
    from fastapi import HTTPException

    asset = SourceAssetModel(
        id=41,
        workspace_id=9,
        user_id=2,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h5",
        scope=AssetScopeEnum.PRIVATE,
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].get_by_id.return_value = asset

    with patch(
        "src.source_assets.source_asset_service.WorkspaceAuth.authorize",
        new=AsyncMock(side_effect=HTTPException(status_code=403)),
    ) as mock_auth:
        response = await service.get_asset_by_id(asset_id=41, user=sample_user)

    assert response is None
    mock_auth.assert_awaited_once_with(9, sample_user)


@pytest.mark.anyio
async def test_create_from_gcs_uri_success(
    service, mock_dependencies, sample_user
):
    # Mock download_bytes_from_gcs returning real image bytes
    mock_dependencies["gcs_service"].bucket_name = (
        config_service.GENMEDIA_BUCKET
    )
    mock_dependencies["gcs_service"].download_bytes_from_gcs.return_value = (
        get_dummy_image_bytes()
    )
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/out.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    saved_asset = SourceAssetModel(
        id=50,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h5",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].create.return_value = saved_asset

    response = await service.create_from_gcs_uri(
        user=sample_user,
        workspace_id=1,
        gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/{sample_user.id}/in.png",
    )

    assert response.id == 50
    mock_dependencies[
        "gcs_service"
    ].download_bytes_from_gcs.assert_called_once_with(
        f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/{sample_user.id}/in.png",
    )
    assert mock_dependencies["gcs_service"].store_to_gcs.call_count == 2
    thumb_call = mock_dependencies["gcs_service"].store_to_gcs.call_args_list[1]
    assert thumb_call.kwargs["file_name"] == "thumbnail.webp"
    assert thumb_call.kwargs["mime_type"] == "image/webp"
    mock_dependencies["repo"].create.assert_called_once()


@pytest.mark.anyio
@patch("src.source_assets.source_asset_service.generate_thumbnail")
async def test_create_from_gcs_uri_video(
    mock_thumb,
    service,
    mock_dependencies,
    sample_user,
):
    # Mock download_bytes_from_gcs returning dummy video bytes
    mock_dependencies["gcs_service"].bucket_name = (
        config_service.GENMEDIA_BUCKET
    )
    mock_dependencies["gcs_service"].download_bytes_from_gcs.return_value = (
        b"dummy_video_bytes"
    )
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].upload_file_to_gcs.return_value = (
        "gs://bucket/out.mp4"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    mock_thumb.return_value = "/tmp/thumbnails/thumb.png"

    saved_asset = SourceAssetModel(
        id=55,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://bucket/out.mp4",
        original_filename="a.mp4",
        file_hash="h55",
        mime_type=MimeTypeEnum.VIDEO_MP4,
    )
    mock_dependencies["repo"].create.return_value = saved_asset

    # Mock _get_and_validate_aspect_ratio to avoid slow calls
    with patch.object(service, "_get_and_validate_aspect_ratio") as mock_aspect:
        mock_aspect.return_value = AspectRatioEnum.RATIO_16_9

        response = await service.create_from_gcs_uri(
            user=sample_user,
            workspace_id=1,
            gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/{sample_user.id}/in.mp4",
        )

    assert response.id == 55
    mock_dependencies[
        "gcs_service"
    ].download_bytes_from_gcs.assert_called_once_with(
        f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/{sample_user.id}/in.mp4",
    )
    assert mock_dependencies["gcs_service"].upload_file_to_gcs.call_count >= 1
    mock_dependencies["repo"].create.assert_called_once()


@pytest.mark.anyio
async def test_upload_asset_non_png(service, mock_dependencies, sample_user):
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/asset.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    saved_asset = SourceAssetModel(
        id=60,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h6",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )

    mock_dependencies["repo"].create.return_value = saved_asset

    img = PILImage.new("RGB", (100, 100), color="red")
    img_byte_arr = io.BytesIO()
    img.save(img_byte_arr, format="JPEG")
    contents = img_byte_arr.getvalue()

    response = await service.upload_asset(
        user=sample_user,
        file_bytes=contents,
        filename="test.jpg",
        workspace_id=1,
        mime_type="image/jpeg",
    )

    assert response.id == 60
    assert mock_dependencies["gcs_service"].store_to_gcs.call_count == 2
    thumb_call = mock_dependencies["gcs_service"].store_to_gcs.call_args_list[1]
    assert thumb_call.kwargs["file_name"] == "thumbnail.webp"
    assert thumb_call.kwargs["mime_type"] == "image/webp"


@pytest.mark.anyio
async def test_upload_asset_audio(service, mock_dependencies, sample_user):
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/audio.mp3"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    saved_asset = SourceAssetModel(
        id=70,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b/audio.mp3",
        original_filename="s.mp3",
        file_hash="h7",
        mime_type=MimeTypeEnum.AUDIO_MPEG,
    )

    mock_dependencies["repo"].create.return_value = saved_asset

    contents = b"fake_mp3_data"

    response = await service.upload_asset(
        user=sample_user,
        file_bytes=contents,
        filename="song.mp3",
        workspace_id=1,
        mime_type="audio/mpeg",
    )

    assert response.id == 70


@pytest.mark.anyio
async def test_upload_asset_upscale_failure(
    service, mock_dependencies, sample_user
):
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/asset.png"
    )
    mock_dependencies["imagen_service"].upscale_image.side_effect = Exception(
        "Upscale failed",
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    saved_asset = SourceAssetModel(
        id=80,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://b",
        original_filename="a",
        file_hash="h8",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )

    mock_dependencies["repo"].create.return_value = saved_asset

    contents = get_dummy_image_bytes()

    response = await service.upload_asset(
        user=sample_user,
        file_bytes=contents,
        filename="test.png",
        workspace_id=1,
        mime_type="image/png",
        upscale_factor="x4",
    )

    assert response.id == 80


@pytest.mark.anyio
async def test_generate_signed_upload_url_success(
    service, mock_dependencies, sample_user
):
    from src.source_assets.dto.generate_upload_url_dto import (
        GenerateSourceAssetUploadUrlDto,
    )

    mock_dependencies[
        "iam_signer"
    ].generate_v4_upload_signed_url.return_value = (
        "https://signed.gcs/upload",
        "gs://bucket/source_assets/1/uploads/uuid/test.png",
    )
    mock_dependencies["gcs_service"].bucket_name = "bucket"

    dto = GenerateSourceAssetUploadUrlDto(
        workspace_id=1,
        filename="test.png",
        content_type="image/png",
        size=1024,
    )
    result = await service.generate_signed_upload_url(dto, sample_user)

    assert result.upload_url == "https://signed.gcs/upload"
    assert result.gcs_uri == "gs://bucket/source_assets/1/uploads/uuid/test.png"
    assert result.file_uuid is not None


@pytest.mark.anyio
async def test_generate_signed_upload_url_error(
    service, mock_dependencies, sample_user
):
    from src.source_assets.dto.generate_upload_url_dto import (
        GenerateSourceAssetUploadUrlDto,
    )

    mock_dependencies[
        "iam_signer"
    ].generate_v4_upload_signed_url.return_value = (
        None,
        None,
    )
    mock_dependencies["gcs_service"].bucket_name = "bucket"

    dto = GenerateSourceAssetUploadUrlDto(
        workspace_id=1,
        filename="test.png",
        content_type="image/png",
        size=1024,
    )
    with pytest.raises(HTTPException) as exc_info:
        await service.generate_signed_upload_url(dto, sample_user)
    assert exc_info.value.status_code == 500


@pytest.mark.anyio
async def test_finalize_direct_upload_success_image(
    service, mock_dependencies, sample_user
):
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    bucket = config_service.GENMEDIA_BUCKET
    saved_asset = SourceAssetModel(
        id=101,
        workspace_id=1,
        user_id=sample_user.id,
        gcs_uri=f"gs://{bucket}/source_assets/1/uploads/uuid/image.png",
        original_filename="image.png",
        file_hash="hash101",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )
    mock_dependencies["repo"].create.return_value = saved_asset

    mock_dependencies["gcs_service"].bucket_name = bucket
    dto = FinalizeSourceAssetUploadDto(
        workspace_id=1,
        gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/1/uploads/uuid/image.png",
        filename="image.png",
        mime_type="image/png",
        size=2048,
        folder_id=12,
    )
    with patch(
        "src.source_assets.source_asset_service.ensure_folder_in_workspace",
        new=AsyncMock(return_value=12),
    ) as ensure_folder:
        response = await service.finalize_direct_upload(dto, sample_user)

    ensure_folder.assert_awaited_once_with(mock_dependencies["repo"].db, 1, 12)
    assert response.id == 101
    assert response.original_filename == "image.png"
    mock_dependencies["repo"].create.assert_called_once()
    assert mock_dependencies["repo"].create.call_args.args[0].folder_id == 12


@pytest.mark.anyio
async def test_finalize_direct_upload_video_and_audio(
    service, mock_dependencies, sample_user
):
    mock_dependencies["gcs_service"].bucket_name = (
        config_service.GENMEDIA_BUCKET
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )

    saved_video = SourceAssetModel(
        id=102,
        workspace_id=1,
        user_id=sample_user.id,
        gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/1/uploads/uuid/video.mp4",
        original_filename="video.mp4",
        file_hash="hash102",
        mime_type=MimeTypeEnum.VIDEO_MP4,
        asset_type=AssetTypeEnum.GENERIC_VIDEO,
    )
    mock_dependencies["repo"].create.return_value = saved_video

    video_dto = FinalizeSourceAssetUploadDto(
        workspace_id=1,
        gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/1/uploads/uuid/video.mp4",
        filename="video.mp4",
        mime_type="video/mp4",
        size=50000,
    )
    res_video = await service.finalize_direct_upload(video_dto, sample_user)
    assert res_video.id == 102

    saved_audio = SourceAssetModel(
        id=103,
        workspace_id=1,
        user_id=sample_user.id,
        gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/1/uploads/uuid/audio.mp3",
        original_filename="audio.mp3",
        file_hash="hash103",
        mime_type=MimeTypeEnum.AUDIO_MPEG,
    )
    mock_dependencies["repo"].create.return_value = saved_audio

    audio_dto = FinalizeSourceAssetUploadDto(
        workspace_id=1,
        gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/1/uploads/uuid/audio.mp3",
        filename="audio.mp3",
        mime_type="audio/mp3",
        size=30000,
    )
    res_audio = await service.finalize_direct_upload(audio_dto, sample_user)
    assert res_audio.id == 103


@pytest.mark.anyio
async def test_finalize_direct_upload_non_admin_scope_error(
    service, mock_dependencies, sample_user
):
    mock_dependencies["gcs_service"].bucket_name = (
        config_service.GENMEDIA_BUCKET
    )

    dto = FinalizeSourceAssetUploadDto(
        workspace_id=1,
        gcs_uri=f"gs://{config_service.GENMEDIA_BUCKET}/source_assets/1/file.png",
        filename="file.png",
        mime_type="image/png",
        size=100,
        scope=AssetScopeEnum.SYSTEM,
    )
    with pytest.raises(HTTPException) as exc_info:
        await service.finalize_direct_upload(dto, sample_user)
    assert exc_info.value.status_code == 403


@pytest.mark.anyio
async def test_convert_to_png_heic_heif_success(service, monkeypatch):
    from fastapi import UploadFile

    class MockHEIC2PNG:
        def __init__(self, path, quality=None, overwrite=False):
            self.path = path
            self.overwrite = overwrite

        def save(self, output_path):
            img = PILImage.new("RGB", (20, 20), color="green")
            img.save(output_path, format="PNG")

    monkeypatch.setattr("heic2png.HEIC2PNG", MockHEIC2PNG)

    buf = io.BytesIO(b"fake_heic_bytes")
    upload_file = UploadFile(file=buf, filename="test.heic")
    png_bytes = await service.convert_to_png(upload_file)
    assert png_bytes is not None
    out_img = PILImage.open(io.BytesIO(png_bytes))
    assert out_img.format == "PNG"
    assert out_img.size == (20, 20)


@pytest.mark.anyio
async def test_convert_to_png_standard_image_success(service):
    from fastapi import UploadFile

    img = PILImage.new("RGB", (20, 20), color="blue")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    upload_file = UploadFile(file=buf, filename="test.jpg")
    png_bytes = await service.convert_to_png(upload_file)
    assert png_bytes is not None
    out_img = PILImage.open(io.BytesIO(png_bytes))
    assert out_img.format == "PNG"
    assert out_img.size == (20, 20)


@pytest.mark.anyio
async def test_create_asset_response_youtube(service):
    asset = SourceAssetModel(
        id=90,
        workspace_id=1,
        user_id=1,
        external_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        asset_type=AssetTypeEnum.YOUTUBE_VIDEO,
    )

    res = await service._create_asset_response(
        asset, user_email="test@example.com"
    )

    assert res.presigned_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert (
        res.presigned_thumbnail_url
        == "https://img.youtube.com/vi/dQw4w9WgXcQ/mqdefault.jpg"
    )
    assert res.user_email == "test@example.com"


@pytest.mark.anyio
async def test_finalize_direct_upload_generates_image_and_video_thumbnails(
    service, mock_dependencies, sample_user
):
    mock_dependencies["iam_signer"].generate_presigned_url.side_effect = (
        lambda u: f"https://signed/{u}"
    )
    mock_dependencies["gcs_service"].bucket_name = (
        config_service.GENMEDIA_BUCKET
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 91})
    )

    thumb_fn = (
        "src.source_assets.source_asset_service."
        "generate_image_thumbnail_from_gcs"
    )
    bucket = config_service.GENMEDIA_BUCKET
    expected_img_thumb = (
        f"gs://{bucket}/source_assets/1/uploads/pic_thumbnail.webp"
    )
    with patch(thumb_fn, return_value=expected_img_thumb) as mock_img_thumb:
        img_res = await service.finalize_direct_upload(
            FinalizeSourceAssetUploadDto(
                workspace_id=1,
                gcs_uri=f"gs://{bucket}/source_assets/1/uploads/pic.png",
                filename="pic.png",
                mime_type="image/png",
                size=1024,
            ),
            sample_user,
        )
    mock_img_thumb.assert_called_once_with(
        mock_dependencies["gcs_service"],
        f"gs://{bucket}/source_assets/1/uploads/pic.png",
    )
    assert img_res.thumbnail_gcs_uri == expected_img_thumb

    vid_thumb_fn = (
        "src.source_assets.source_asset_service."
        "generate_video_thumbnail_from_gcs"
    )
    expected_vid_thumb = (
        f"gs://{bucket}/source_assets/1/uploads/vid_thumbnail.jpg"
    )
    with patch(vid_thumb_fn, return_value=expected_vid_thumb) as mock_vid_thumb:
        vid_res = await service.finalize_direct_upload(
            FinalizeSourceAssetUploadDto(
                workspace_id=1,
                gcs_uri=f"gs://{bucket}/source_assets/1/uploads/vid.mp4",
                filename="vid.mp4",
                mime_type="video/mp4",
                size=2048,
            ),
            sample_user,
        )
    mock_vid_thumb.assert_called_once_with(
        mock_dependencies["gcs_service"],
        f"gs://{bucket}/source_assets/1/uploads/vid.mp4",
    )
    assert vid_res.thumbnail_gcs_uri == expected_vid_thumb


@pytest.mark.anyio
async def test_finalize_direct_upload_thumbnail_failure_is_nonfatal(
    service, mock_dependencies, sample_user
):
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["gcs_service"].bucket_name = bucket
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 92})
    )

    mock_dependencies["gcs_service"].download_bytes_from_gcs.side_effect = (
        RuntimeError("boom")
    )
    img_res = await service.finalize_direct_upload(
        FinalizeSourceAssetUploadDto(
            workspace_id=1,
            gcs_uri=f"gs://{bucket}/source_assets/1/uploads/pic.png",
            filename="pic.png",
            mime_type="image/png",
            size=1024,
        ),
        sample_user,
    )
    assert img_res.id == 92
    assert img_res.thumbnail_gcs_uri is None

    mock_dependencies["gcs_service"].download_stream_from_gcs.side_effect = (
        RuntimeError("stream boom")
    )
    vid_res = await service.finalize_direct_upload(
        FinalizeSourceAssetUploadDto(
            workspace_id=1,
            gcs_uri=f"gs://{bucket}/source_assets/1/uploads/clip.mp4",
            filename="clip.mp4",
            mime_type="video/mp4",
            size=4096,
        ),
        sample_user,
    )
    assert vid_res.id == 92
    assert vid_res.thumbnail_gcs_uri is None


@pytest.mark.anyio
async def test_upload_asset_image_thumbnail_failure_is_nonfatal(
    service, mock_dependencies, sample_user
):
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/asset.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 93})
    )

    with patch(
        "src.source_assets.source_asset_service.generate_image_thumbnail_bytes",
        side_effect=RuntimeError("webp boom"),
    ):
        res = await service.upload_asset(
            user=sample_user,
            file_bytes=get_dummy_image_bytes(),
            filename="test.png",
            workspace_id=1,
            mime_type="image/png",
        )
    assert res.id == 93
    assert res.thumbnail_gcs_uri is None


@pytest.mark.anyio
async def test_upload_asset_upscaled_image_generates_thumbnail_from_gcs(
    service, mock_dependencies, sample_user
):
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        f"gs://{bucket}/orig.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    mock_upscaled = MagicMock()
    mock_upscaled.image.gcs_uri = f"gs://{bucket}/upscaled.png"
    mock_dependencies["imagen_service"].upscale_image.return_value = (
        mock_upscaled
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 94})
    )

    thumb_fn = (
        "src.source_assets.source_asset_service."
        "generate_image_thumbnail_from_gcs"
    )
    with patch(
        thumb_fn,
        return_value=f"gs://{bucket}/upscaled_thumbnail.webp",
    ) as mock_thumb_from_gcs:
        res = await service.upload_asset(
            user=sample_user,
            file_bytes=get_dummy_image_bytes(),
            filename="test.png",
            workspace_id=1,
            mime_type="image/png",
            upscale_factor="x2",
        )

    assert res.id == 94
    assert res.thumbnail_gcs_uri == f"gs://{bucket}/upscaled_thumbnail.webp"
    mock_thumb_from_gcs.assert_called_once_with(
        mock_dependencies["gcs_service"],
        f"gs://{bucket}/upscaled.png",
    )
    mock_dependencies["gcs_service"].store_to_gcs.assert_called_once()


@pytest.mark.anyio
async def test_finalize_direct_upload_skips_oversize_thumbnail_and_reloads_blob(
    service, mock_dependencies, sample_user, caplog
):
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["gcs_service"].bucket_name = bucket
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 95})
    )

    mock_blob = MagicMock()
    mock_blob.size = None

    def _populate_size():
        mock_blob.size = MAX_INLINE_THUMBNAIL_BYTES + 1024

    mock_blob.reload.side_effect = _populate_size
    mock_dependencies[
        "gcs_service"
    ].client.bucket.return_value.blob.return_value = mock_blob

    with caplog.at_level("WARNING"):
        img_res = await service.finalize_direct_upload(
            FinalizeSourceAssetUploadDto(
                workspace_id=1,
                gcs_uri=f"gs://{bucket}/source_assets/1/uploads/huge.png",
                filename="huge.png",
                mime_type="image/png",
                size=1024,
            ),
            sample_user,
        )

    mock_blob.reload.assert_called_once()
    assert img_res.thumbnail_gcs_uri is None
    mock_dependencies["gcs_service"].download_bytes_from_gcs.assert_not_called()
    assert "exceeds" in caplog.text

    mock_vid_blob = MagicMock()
    mock_vid_blob.size = MAX_INLINE_THUMBNAIL_BYTES + 4096
    mock_dependencies[
        "gcs_service"
    ].client.bucket.return_value.blob.return_value = mock_vid_blob
    vid_res = await service.finalize_direct_upload(
        FinalizeSourceAssetUploadDto(
            workspace_id=1,
            gcs_uri=f"gs://{bucket}/source_assets/1/uploads/huge.mp4",
            filename="huge.mp4",
            mime_type="video/mp4",
            size=MAX_INLINE_THUMBNAIL_BYTES + 4096,
        ),
        sample_user,
    )
    assert vid_res.thumbnail_gcs_uri is None
    mock_dependencies[
        "gcs_service"
    ].download_stream_from_gcs.assert_not_called()

    assert service._get_gcs_blob_size("https://example.com/a.png") is None
    assert service._get_gcs_blob_size("gs://bucket-only") is None
    mock_dependencies["gcs_service"].client.bucket.reset_mock()
    assert service._get_gcs_blob_size("gs://wrong-bucket/secret.png") is None
    mock_dependencies["gcs_service"].client.bucket.assert_not_called()
    non_int_blob = MagicMock()
    non_int_blob.size = "not-an-int"
    mock_dependencies[
        "gcs_service"
    ].client.bucket.return_value.blob.return_value = non_int_blob
    assert (
        service._get_gcs_blob_size(
            f"gs://{config_service.GENMEDIA_BUCKET}/invalid.png"
        )
        is None
    )


@pytest.mark.anyio
async def test_upload_asset_persists_validated_folder_id_on_new_asset(
    service, mock_dependencies, sample_user
):
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/folder_asset.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 95})
    )

    with patch(
        "src.source_assets.source_asset_service.ensure_folder_in_workspace",
        new=AsyncMock(return_value=12),
    ) as mock_ensure:
        res = await service.upload_asset(
            user=sample_user,
            file_bytes=get_dummy_image_bytes(),
            filename="foldered.png",
            workspace_id=1,
            mime_type="image/png",
            folder_id=12,
        )

    mock_ensure.assert_awaited_once_with(mock_dependencies["repo"].db, 1, 12)
    created_asset = mock_dependencies["repo"].create.call_args.args[0]
    assert created_asset.folder_id == 12
    assert res.folder_id == 12


@pytest.mark.anyio
async def test_finalize_direct_upload_persists_validated_folder_id(
    service, mock_dependencies, sample_user
):
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["gcs_service"].bucket_name = bucket
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 96})
    )
    mock_blob = MagicMock()
    mock_blob.size = 1024
    mock_dependencies[
        "gcs_service"
    ].client.bucket.return_value.blob.return_value = mock_blob

    with patch(
        "src.source_assets.source_asset_service.ensure_folder_in_workspace",
        new=AsyncMock(return_value=14),
    ) as mock_ensure:
        res = await service.finalize_direct_upload(
            FinalizeSourceAssetUploadDto(
                workspace_id=1,
                gcs_uri=f"gs://{bucket}/source_assets/1/uploads/foldered.png",
                filename="foldered.png",
                mime_type="image/png",
                size=1024,
                folder_id=14,
            ),
            sample_user,
        )

    mock_ensure.assert_awaited_once_with(mock_dependencies["repo"].db, 1, 14)
    created_asset = mock_dependencies["repo"].create.call_args.args[0]
    assert created_asset.folder_id == 14
    assert res.folder_id == 14


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw_filename", "expected_basename"),
    [
        ("../../../escaped.mp4", "escaped.mp4"),
        ("/abs_escaped.mp4", "abs_escaped.mp4"),
        ("..\\..\\backslash_escaped.mp4", "backslash_escaped.mp4"),
        ("..", "asset"),
        (".", "asset"),
        ("subdir/", "asset"),
        ("evil\x00.mp4", "evil.mp4"),
    ],
)
@patch("src.source_assets.source_asset_service.get_video_dimensions")
@patch("src.source_assets.source_asset_service.generate_thumbnail")
async def test_upload_asset_video_sanitizes_traversal_filename(
    mock_generate_thumbnail,
    mock_get_dimensions,
    service,
    mock_dependencies,
    sample_user,
    tmp_path,
    monkeypatch,
    raw_filename,
    expected_basename,
):
    escape_dir = tmp_path / "escape_root"
    escape_dir.mkdir()
    monkeypatch.chdir(escape_dir)

    filename = (
        str(tmp_path / "abs_escaped.mp4")
        if raw_filename == "/abs_escaped.mp4"
        else raw_filename
    )

    mock_get_dimensions.return_value = (1920, 1080)
    mock_generate_thumbnail.return_value = None
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].upload_file_to_gcs.return_value = (
        "gs://bucket/vid.mp4"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 201})
    )

    res = await service.upload_asset(
        user=sample_user,
        file_bytes=b"fake_video_bytes",
        filename=filename,
        workspace_id=1,
        mime_type="video/mp4",
    )

    assert res.id == 201
    assert not (tmp_path / "abs_escaped.mp4").exists()
    assert not (tmp_path / "escaped.mp4").exists()
    assert not (escape_dir / "escaped.mp4").exists()
    assert not (escape_dir / "temp" / "escaped.mp4").exists()
    assert not (escape_dir / "temp" / "source_assets" / "escaped.mp4").exists()

    upload_call = mock_dependencies["gcs_service"].upload_file_to_gcs.call_args
    local_path = Path(upload_call.kwargs["local_path"])
    temp_root = (escape_dir / "temp" / "source_assets").resolve()
    assert local_path.name == expected_basename
    assert temp_root in local_path.resolve().parents

    blob_name = upload_call.kwargs["destination_blob_name"]
    assert blob_name.endswith(f"/{expected_basename}")
    assert ".." not in blob_name
    assert "\\" not in blob_name

    created_asset = mock_dependencies["repo"].create.call_args.args[0]
    assert "/" not in created_asset.original_filename
    assert "\\" not in created_asset.original_filename
    assert ".." not in created_asset.original_filename


@pytest.mark.anyio
@patch("src.source_assets.source_asset_service.generate_thumbnail")
async def test_create_from_gcs_uri_video_sanitizes_filename(
    mock_thumb,
    service,
    mock_dependencies,
    sample_user,
    tmp_path,
    monkeypatch,
):
    monkeypatch.chdir(tmp_path)
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["gcs_service"].bucket_name = bucket
    mock_dependencies["gcs_service"].download_bytes_from_gcs.return_value = (
        b"dummy_video_bytes"
    )
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].upload_file_to_gcs.return_value = (
        f"gs://{bucket}/out.mp4"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 202})
    )
    mock_thumb.return_value = None

    # Traversal attempts (forward & backslash) are rejected before DB or GCS calls
    mock_dependencies["repo"].db.execute = AsyncMock()
    for traversal_uri in (
        f"gs://{bucket}/source_assets/{sample_user.id}/sub/../evil.mp4",
        f"gs://{bucket}/source_assets/{sample_user.id}/sub\\..\\evil.mp4",
    ):
        with pytest.raises(HTTPException) as exc:
            await service.create_from_gcs_uri(
                user=sample_user,
                workspace_id=1,
                gcs_uri=traversal_uri,
            )
        assert exc.value.status_code == 403
    mock_dependencies["repo"].db.execute.assert_not_called()
    mock_dependencies["gcs_service"].download_bytes_from_gcs.assert_not_called()

    # Valid authorized URI sanitizes/isolates filename strictly inside temp/source_assets
    with patch.object(
        service,
        "_get_and_validate_aspect_ratio",
        return_value=AspectRatioEnum.RATIO_16_9,
    ):
        res = await service.create_from_gcs_uri(
            user=sample_user,
            workspace_id=1,
            gcs_uri=f"gs://{bucket}/source_assets/{sample_user.id}/uploads/clip.mp4",
        )

    assert res.id == 202
    upload_call = mock_dependencies["gcs_service"].upload_file_to_gcs.call_args
    local_path = Path(upload_call.kwargs["local_path"])
    assert local_path.name == "clip.mp4"
    assert (tmp_path / "temp" / "source_assets").resolve() in (
        local_path.resolve().parents
    )
    assert upload_call.kwargs["destination_blob_name"].endswith("/clip.mp4")
    created_asset = mock_dependencies["repo"].create.call_args.args[0]
    assert created_asset.original_filename == "clip.mp4"


def test_resolve_safe_temp_path_rejects_symlink_escape(tmp_path):
    temp_dir = tmp_path / "sandbox"
    temp_dir.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"secret")
    (temp_dir / "link.mp4").symlink_to(outside)

    with pytest.raises(HTTPException) as exc_info:
        _resolve_safe_temp_path(str(temp_dir), "link.mp4")
    assert exc_info.value.status_code == 400


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw_filename", "expected_basename"),
    [
        ("../../../evil.png", "evil.png"),
        ("..\\..\\evil.png", "evil.png"),
        ("..", "asset"),
        ("subdir/", "asset"),
        ("evil\x00.png", "evil.png"),
    ],
)
async def test_generate_signed_upload_url_sanitizes_filename(
    service, mock_dependencies, sample_user, raw_filename, expected_basename
):
    from src.source_assets.dto.generate_upload_url_dto import (
        GenerateSourceAssetUploadUrlDto,
    )

    mock_dependencies["gcs_service"].bucket_name = "bucket"
    mock_dependencies[
        "iam_signer"
    ].generate_v4_upload_signed_url.return_value = (
        "https://signed.gcs/upload",
        f"gs://bucket/source_assets/1/uploads/uuid/{expected_basename}",
    )

    dto = GenerateSourceAssetUploadUrlDto(
        workspace_id=1,
        filename=raw_filename,
        content_type="image/png",
        size=1024,
    )
    await service.generate_signed_upload_url(dto, sample_user)

    blob_name = mock_dependencies[
        "iam_signer"
    ].generate_v4_upload_signed_url.call_args.args[0]
    assert blob_name.endswith(f"/{expected_basename}")
    assert ".." not in blob_name
    assert "\\" not in blob_name
    assert "\x00" not in blob_name


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw_filename", "expected_original"),
    [
        ("../../../evil.png", "evil.png"),
        ("..\\..\\evil.png", "evil.png"),
        ("..", "untitled"),
        ("subdir/", "untitled"),
        ("evil\x00.png", "evil.png"),
    ],
)
async def test_finalize_direct_upload_sanitizes_original_filename(
    service, mock_dependencies, sample_user, raw_filename, expected_original
):
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["gcs_service"].bucket_name = bucket
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 203})
    )
    mock_blob = MagicMock()
    mock_blob.size = 1024
    mock_dependencies[
        "gcs_service"
    ].client.bucket.return_value.blob.return_value = mock_blob

    res = await service.finalize_direct_upload(
        FinalizeSourceAssetUploadDto(
            workspace_id=1,
            gcs_uri=f"gs://{bucket}/source_assets/1/uploads/uuid/evil.png",
            filename=raw_filename,
            mime_type="image/png",
            size=1024,
        ),
        sample_user,
    )

    created_asset = mock_dependencies["repo"].create.call_args.args[0]
    assert created_asset.original_filename == expected_original
    assert res.original_filename == expected_original


@pytest.mark.anyio
@pytest.mark.parametrize(
    (
        "raw_filename",
        "mime_type",
        "file_bytes",
        "expected_original",
        "expected_ext",
    ),
    [
        ("../../../evil.wav", "audio/wav", b"fake_wav", "evil.wav", ".wav"),
        ("..", "audio/mpeg", b"fake_mp3", "untitled", ".mp3"),
        ("subdir/", "audio/mpeg", b"fake_mp3", "untitled", ".mp3"),
        ("../../../evil.png", "image/png", None, "evil.png", None),
    ],
)
async def test_upload_asset_audio_and_image_sanitize_filename(
    service,
    mock_dependencies,
    sample_user,
    raw_filename,
    mime_type,
    file_bytes,
    expected_original,
    expected_ext,
):
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/stored"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url"
    )
    mock_dependencies["repo"].create.side_effect = (
        lambda model: model.model_copy(update={"id": 204})
    )

    payload = file_bytes if file_bytes is not None else get_dummy_image_bytes()
    res = await service.upload_asset(
        user=sample_user,
        file_bytes=payload,
        filename=raw_filename,
        workspace_id=1,
        mime_type=mime_type,
    )

    created_asset = mock_dependencies["repo"].create.call_args.args[0]
    assert created_asset.original_filename == expected_original
    assert res.original_filename == expected_original
    if expected_ext is not None:
        stored_name = mock_dependencies[
            "gcs_service"
        ].store_to_gcs.call_args.kwargs["file_name"]
        assert stored_name.endswith(expected_ext)
        assert "/" not in stored_name
        assert "\\" not in stored_name


@pytest.mark.anyio
@patch("src.source_assets.source_asset_service.record_lineage_safely")
@patch("src.source_assets.source_asset_service.MediaRepository")
async def test_upload_asset_records_crop_lineage_for_same_workspace_parent(
    mock_media_repo_cls,
    mock_record_lineage,
    service,
    mock_dependencies,
    sample_user,
):
    mock_dependencies["repo"].db = AsyncMock()
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/cropped.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url/cropped.png"
    )
    mock_dependencies["repo"].create.return_value = SourceAssetModel(
        id=77,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://bucket/cropped.png",
        original_filename="cropped.png",
        file_hash="hash77",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )

    parent_media = MagicMock(id=44, workspace_id=1)
    mock_media_repo_inst = AsyncMock()
    mock_media_repo_inst.get_by_id.return_value = parent_media
    mock_media_repo_cls.return_value = mock_media_repo_inst

    await service.upload_asset(
        user=sample_user,
        file_bytes=get_dummy_image_bytes(),
        filename="cropped.png",
        workspace_id=1,
        mime_type="image/png",
        parent_media_item_id=44,
        parent_media_index=2,
        action_summary="Cropped & annotated",
    )

    mock_record_lineage.assert_awaited_once()
    kwargs = mock_record_lineage.await_args.kwargs
    assert kwargs["child_id"] == 77
    assert kwargs["explicit_primary"].parent_id == 44
    assert kwargs["explicit_primary"].parent_index == 2
    assert kwargs["explicit_primary"].action_summary == "Cropped & annotated"


@pytest.mark.anyio
@patch("src.source_assets.source_asset_service.ensure_can_reference_inputs")
@patch("src.source_assets.source_asset_service.record_lineage_safely")
@patch("src.source_assets.source_asset_service.MediaRepository")
async def test_upload_asset_skips_crop_lineage_for_foreign_workspace_parent(
    mock_media_repo_cls,
    mock_record_lineage,
    mock_ensure_inputs,
    service,
    mock_dependencies,
    sample_user,
):
    mock_dependencies["repo"].db = AsyncMock()
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/cropped.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url/cropped.png"
    )
    mock_dependencies["repo"].create.return_value = SourceAssetModel(
        id=78,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://bucket/cropped.png",
        original_filename="cropped.png",
        file_hash="hash78",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )

    foreign_parent = MagicMock(id=44, workspace_id=999)
    mock_media_repo_inst = AsyncMock()
    mock_media_repo_inst.get_by_id.return_value = foreign_parent
    mock_media_repo_cls.return_value = mock_media_repo_inst
    mock_ensure_inputs.side_effect = HTTPException(
        status_code=403, detail="Forbidden"
    )

    await service.upload_asset(
        user=sample_user,
        file_bytes=get_dummy_image_bytes(),
        filename="cropped.png",
        workspace_id=1,
        mime_type="image/png",
        parent_media_item_id=44,
    )

    mock_ensure_inputs.assert_awaited_once_with(
        mock_dependencies["repo"].db, sample_user, media_item_ids=[44]
    )
    mock_record_lineage.assert_not_called()


@pytest.mark.anyio
@patch("src.source_assets.source_asset_service.ensure_can_reference_inputs")
@patch("src.source_assets.source_asset_service.record_lineage_safely")
@patch("src.source_assets.source_asset_service.MediaRepository")
async def test_upload_asset_records_crop_lineage_for_authorized_shared_parent(
    mock_media_repo_cls,
    mock_record_lineage,
    mock_ensure_inputs,
    service,
    mock_dependencies,
    sample_user,
):
    mock_dependencies["repo"].db = AsyncMock()
    mock_dependencies["repo"].find_by_hash.return_value = None
    mock_dependencies["gcs_service"].store_to_gcs.return_value = (
        "gs://bucket/cropped_shared.png"
    )
    mock_dependencies["iam_signer"].generate_presigned_url.return_value = (
        "https://signed.url/cropped_shared.png"
    )
    mock_dependencies["repo"].create.return_value = SourceAssetModel(
        id=79,
        workspace_id=1,
        user_id=1,
        gcs_uri="gs://bucket/cropped_shared.png",
        original_filename="cropped_shared.png",
        file_hash="hash79",
        mime_type=MimeTypeEnum.IMAGE_PNG,
    )

    # 1. Shared-workspace MediaItem parent (ws 22) -> saved to personal ws 1
    shared_parent = MagicMock(id=45, workspace_id=22)
    mock_media_repo_inst = AsyncMock()
    mock_media_repo_inst.get_by_id.return_value = shared_parent
    mock_media_repo_cls.return_value = mock_media_repo_inst
    mock_ensure_inputs.return_value = {22}

    await service.upload_asset(
        user=sample_user,
        file_bytes=get_dummy_image_bytes(),
        filename="cropped_shared.png",
        workspace_id=1,
        mime_type="image/png",
        parent_media_item_id=45,
        parent_media_index=1,
        action_summary="Cropped shared hero",
    )

    mock_ensure_inputs.assert_awaited_once_with(
        mock_dependencies["repo"].db, sample_user, media_item_ids=[45]
    )
    mock_record_lineage.assert_awaited_once()
    media_kwargs = mock_record_lineage.await_args.kwargs
    assert media_kwargs["workspace_id"] == 1
    assert media_kwargs["child_id"] == 79
    assert media_kwargs["explicit_primary"].parent_id == 45
    assert media_kwargs["explicit_primary"].parent_index == 1

    # 2. Shared-workspace SourceAsset parent (ws 22) -> saved to personal ws 1
    mock_ensure_inputs.reset_mock()
    mock_record_lineage.reset_mock()
    mock_dependencies["repo"].get_by_id.return_value = MagicMock(
        id=55, workspace_id=22, scope=AssetScopeEnum.PRIVATE
    )
    mock_ensure_inputs.return_value = {22}

    await service.upload_asset(
        user=sample_user,
        file_bytes=get_dummy_image_bytes(),
        filename="cropped_shared_asset.png",
        workspace_id=1,
        mime_type="image/png",
        parent_source_asset_id=55,
    )

    mock_ensure_inputs.assert_awaited_once_with(
        mock_dependencies["repo"].db, sample_user, source_asset_ids=[55]
    )
    mock_record_lineage.assert_awaited_once()
    asset_kwargs = mock_record_lineage.await_args.kwargs
    assert asset_kwargs["explicit_primary"].parent_id == 55
    assert asset_kwargs["explicit_primary"].parent_index == 0

    # 3. Unauthorized foreign SourceAsset parent (ws 999) -> fail closed
    mock_ensure_inputs.reset_mock()
    mock_record_lineage.reset_mock()
    mock_dependencies["repo"].get_by_id.return_value = MagicMock(
        id=56, workspace_id=999, scope=AssetScopeEnum.PRIVATE
    )
    mock_ensure_inputs.side_effect = HTTPException(
        status_code=403, detail="Forbidden"
    )

    await service.upload_asset(
        user=sample_user,
        file_bytes=get_dummy_image_bytes(),
        filename="cropped_forbidden_asset.png",
        workspace_id=1,
        mime_type="image/png",
        parent_source_asset_id=56,
    )

    mock_ensure_inputs.assert_awaited_once_with(
        mock_dependencies["repo"].db, sample_user, source_asset_ids=[56]
    )
    mock_record_lineage.assert_not_called()


@pytest.mark.anyio
async def test_finalize_direct_upload_service_defense_in_depth_rejects_bad_uris(
    service, mock_dependencies, sample_user
):
    bucket = config_service.GENMEDIA_BUCKET
    mock_dependencies["gcs_service"].bucket_name = bucket

    bad_uris = [
        f"gs://wrong-bucket/source_assets/{sample_user.id}/uploads/u/a.png",
        f"gs://{bucket}-evil/source_assets/{sample_user.id}/uploads/u/a.png",
        f"gs://{bucket}/source_assets/{sample_user.id}/uploads/../evil.png",
        f"gs://{bucket}/source_assets/{sample_user.id}/uploads/u\\evil.png",
        f"gs://{bucket}/source_assets/{sample_user.id}/uploads/u/a\x00.png",
        f"gs://{bucket}/source_assets/{sample_user.id}/uploads/u/a\x7f.png",
        f"gs://{bucket}/source_assets/{sample_user.id}/uploads/u/a?x=1.png",
        f"gs://{bucket}/source_assets/{sample_user.id}/uploads/u/a#frag.png",
        f"gs://{bucket}/source_assets/2/uploads/u/other.png",
        f"gs://{bucket}/source_assets/10/uploads/u/other.png",
    ]
    for bad_uri in bad_uris:
        dto = FinalizeSourceAssetUploadDto.model_construct(
            workspace_id=1,
            gcs_uri=bad_uri,
            filename="a.png",
            mime_type="image/png",
            size=1024,
        )
        with pytest.raises(HTTPException) as exc:
            await service.finalize_direct_upload(dto, sample_user)
        assert exc.value.status_code == 400
        assert exc.value.detail == "Invalid GCS URI path."

    mock_dependencies["repo"].create.assert_not_called()


def test_sanitize_filename_strips_uri_breaking_chars_and_keeps_spaces():
    bucket = config_service.GENMEDIA_BUCKET
    cleaned = _sanitize_filename("../../Screenshot 2026?v=1#top\x7f\t.png")
    assert "?" not in cleaned
    assert "#" not in cleaned
    assert "\x7f" not in cleaned
    assert "\t" not in cleaned
    minted = f"gs://{bucket}/source_assets/1/uploads/uuid/{cleaned}"
    assert validate_app_gcs_uri(minted, bucket) == minted
