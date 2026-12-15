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
"""Tests for Storage Service."""


from unittest.mock import MagicMock, patch

import pytest
from google.api_core import exceptions
from pydantic import TypeAdapter, ValidationError

from src.common.storage_service import (
    AppGcsUri,
    GcsService,
    parse_gcs_uri_for_bucket,
    validate_app_gcs_uri,
)
from src.config.config_service import config_service


@pytest.fixture(name="gcs_service")
def fixture_gcs_service():
    with patch("src.common.storage_service.storage.Client") as mock_client_cls:
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        service = GcsService(bucket_name="test-bucket")
        service.mock_client = mock_client
        yield service


def test_download_from_gcs_success(gcs_service):
    mock_blob = MagicMock()
    gcs_service.bucket.blob.return_value = mock_blob

    with patch("src.common.storage_service.os.makedirs"):
        res = gcs_service.download_from_gcs("path/file.txt", "/tmp/local.txt")

        assert res == "/tmp/local.txt"
        mock_blob.download_to_filename.assert_called_once_with("/tmp/local.txt")


def test_download_from_gcs_not_found(gcs_service):
    mock_blob = MagicMock()
    mock_blob.download_to_filename.side_effect = exceptions.NotFound(
        "Not found"
    )
    gcs_service.bucket.blob.return_value = mock_blob

    with patch("src.common.storage_service.os.makedirs"):
        res = gcs_service.download_from_gcs("path/file.txt", "/tmp/local.txt")
        assert res is None


def test_download_bytes_from_gcs_success(gcs_service):
    # Setup mock blob download_as_bytes
    mock_blob = MagicMock()
    mock_blob.download_as_bytes.return_value = b"somebytes"

    # Mock return value of self.client.bucket()
    mock_bucket = MagicMock()
    mock_bucket.blob.return_value = mock_blob
    gcs_service.client.bucket.return_value = mock_bucket

    res = gcs_service.download_bytes_from_gcs("gs://test-bucket/file.txt")

    assert res == b"somebytes"
    gcs_service.client.bucket.assert_called_with("test-bucket")
    mock_bucket.blob.assert_called_once_with("file.txt")


def test_download_bytes_from_gcs_invalid_uri(gcs_service):
    res = gcs_service.download_bytes_from_gcs("http://example.com")
    assert res is None


@pytest.mark.parametrize(
    "uri",
    [
        "gs://another-bucket/file.txt",
        "gs://test-bucket-other/file.txt",
        "gs://test-bucket/",
        "gs://test-bucket",
        "gs:///file.txt",
    ],
)
def test_download_bytes_from_gcs_rejects_disallowed_or_malformed_uri(
    gcs_service, uri
):
    gcs_service.client.bucket.reset_mock()

    res = gcs_service.download_bytes_from_gcs(uri)

    assert res is None
    gcs_service.client.bucket.assert_not_called()


def test_download_bytes_from_gcs_not_found(gcs_service):
    mock_blob = MagicMock()
    mock_blob.download_as_bytes.side_effect = exceptions.NotFound("Not found")

    mock_bucket = MagicMock()
    mock_bucket.blob.return_value = mock_blob
    gcs_service.client.bucket.return_value = mock_bucket

    res = gcs_service.download_bytes_from_gcs("gs://test-bucket/file.txt")
    assert res is None


def test_download_stream_from_gcs_success(gcs_service):
    mock_file = MagicMock()
    mock_file.read.side_effect = [b"chunk1", b"chunk2", b""]
    mock_blob = MagicMock()
    mock_blob.open.return_value.__enter__.return_value = mock_file

    mock_bucket = MagicMock()
    mock_bucket.blob.return_value = mock_blob
    gcs_service.client.bucket.return_value = mock_bucket

    chunks = list(
        gcs_service.download_stream_from_gcs("gs://test-bucket/video.mp4")
    )

    assert chunks == [b"chunk1", b"chunk2"]
    gcs_service.client.bucket.assert_called_with("test-bucket")
    mock_bucket.blob.assert_called_once_with("video.mp4")


@pytest.mark.parametrize(
    "uri",
    [
        "http://example.com/video.mp4",
        "gs://another-bucket/video.mp4",
        "gs://test-bucket-other/video.mp4",
        "gs://test-bucket/",
        "gs://test-bucket",
        "gs:///video.mp4",
    ],
)
def test_download_stream_from_gcs_rejects_disallowed_or_malformed_uri(
    gcs_service, uri
):
    gcs_service.client.bucket.reset_mock()
    mock_file = MagicMock()
    mock_file.read.side_effect = [b"leaked", b""]
    mock_blob = MagicMock()
    mock_blob.open.return_value.__enter__.return_value = mock_file
    mock_bucket = MagicMock()
    mock_bucket.blob.return_value = mock_blob
    gcs_service.client.bucket.return_value = mock_bucket

    chunks = list(gcs_service.download_stream_from_gcs(uri))

    assert not chunks
    gcs_service.client.bucket.assert_not_called()


def test_upload_file_to_gcs_success(gcs_service):
    mock_blob = MagicMock()
    gcs_service.bucket.blob.return_value = mock_blob

    with patch("src.common.storage_service.pathlib.Path") as mock_path:
        mock_path.return_value.is_file.return_value = True

        res = gcs_service.upload_file_to_gcs(
            "/tmp/local.txt",
            "remote.txt",
            "text/plain",
        )

        assert res == "gs://test-bucket/remote.txt"
        mock_blob.upload_from_filename.assert_called_once_with(
            "/tmp/local.txt",
            content_type="text/plain",
        )


def test_upload_file_to_gcs_not_found(gcs_service):
    mock_blob = MagicMock()
    mock_blob.upload_from_filename.side_effect = exceptions.NotFound(
        "Not found"
    )
    gcs_service.bucket.blob.return_value = mock_blob

    with patch("src.common.storage_service.pathlib.Path") as mock_path:
        mock_path.return_value.is_file.return_value = True

        res = gcs_service.upload_file_to_gcs(
            "/tmp/local.txt",
            "remote.txt",
            "text/plain",
        )
        assert res is None


def test_upload_bytes_to_gcs_success(gcs_service):
    mock_blob = MagicMock()
    gcs_service.bucket.blob.return_value = mock_blob

    res = gcs_service.upload_bytes_to_gcs(b"hello", "remote.txt", "text/plain")

    assert res == "gs://test-bucket/remote.txt"
    mock_blob.upload_from_string.assert_called_once_with(
        b"hello",
        content_type="text/plain",
    )


def test_delete_blob_from_uri_success(gcs_service):
    mock_blob = MagicMock()
    gcs_service.bucket.blob.return_value = mock_blob

    res = gcs_service.delete_blob_from_uri("gs://test-bucket/file.txt")

    assert res is True
    mock_blob.delete.assert_called_once()


@pytest.mark.parametrize(
    "uri",
    [
        "gs://other-bucket/file.txt",
        "gs://test-bucket-other/file.txt",
        "gs://test-bucket/",
        "gs://test-bucket",
        "gs:///file.txt",
        "http://example.com/file.txt",
    ],
)
def test_delete_blob_from_uri_invalid_bucket(gcs_service, uri):
    gcs_service.bucket.blob.reset_mock()
    res = gcs_service.delete_blob_from_uri(uri)
    assert res is False
    gcs_service.bucket.blob.assert_not_called()


def test_parse_gcs_uri_for_bucket_edge_cases():
    assert parse_gcs_uri_for_bucket("gs://test-bucket/file.txt", "") is None
    assert (
        parse_gcs_uri_for_bucket(
            "gs://test-bucket/gs://other-bucket/file.txt", "test-bucket"
        )
        == "gs://other-bucket/file.txt"
    )


def test_upload_file_to_gcs_no_bucket(gcs_service):
    gcs_service.bucket_name = None
    res = gcs_service.upload_file_to_gcs(
        "/tmp/local.txt", "remote.txt", "text/plain"
    )
    assert res is None


def test_upload_file_to_gcs_file_not_found_raise(gcs_service):
    with patch("src.common.storage_service.pathlib.Path") as mock_path:
        mock_path.return_value.is_file.return_value = False
        with pytest.raises(FileNotFoundError):
            gcs_service.upload_file_to_gcs(
                "/tmp/local.txt", "remote.txt", "text/plain"
            )


def test_upload_file_to_gcs_api_error(gcs_service):
    mock_blob = MagicMock()
    mock_blob.upload_from_filename.side_effect = exceptions.GoogleAPICallError(
        "API error",
    )
    gcs_service.bucket.blob.return_value = mock_blob

    with patch("src.common.storage_service.pathlib.Path") as mock_path:
        mock_path.return_value.is_file.return_value = True
        res = gcs_service.upload_file_to_gcs(
            "/tmp/local.txt",
            "remote.txt",
            "text/plain",
        )
        assert res is None


def test_upload_bytes_to_gcs_api_error(gcs_service):
    mock_blob = MagicMock()
    mock_blob.upload_from_string.side_effect = exceptions.GoogleAPICallError(
        "Error"
    )
    gcs_service.bucket.blob.return_value = mock_blob

    res = gcs_service.upload_bytes_to_gcs(b"hello", "remote.txt", "text/plain")
    assert res is None


def test_upload_bytes_to_gcs_not_found(gcs_service):
    mock_blob = MagicMock()
    mock_blob.upload_from_string.side_effect = exceptions.NotFound("Not found")
    gcs_service.bucket.blob.return_value = mock_blob
    res = gcs_service.upload_bytes_to_gcs(b"hello", "remote.txt", "text/plain")
    assert res is None


def test_delete_blob_from_uri_not_found_catch(gcs_service):
    mock_blob = MagicMock()
    mock_blob.delete.side_effect = exceptions.NotFound("Not found")
    gcs_service.bucket.blob.return_value = mock_blob
    res = gcs_service.delete_blob_from_uri("gs://test-bucket/file.txt")
    assert res is True


def test_delete_blob_from_uri_api_error(gcs_service):
    mock_blob = MagicMock()
    mock_blob.delete.side_effect = exceptions.GoogleAPICallError("Error")
    gcs_service.bucket.blob.return_value = mock_blob
    res = gcs_service.delete_blob_from_uri("gs://test-bucket/file.txt")
    assert res is False


def test_store_to_gcs_bytes_success(gcs_service):
    mock_blob = MagicMock()
    gcs_service.bucket.blob.return_value = mock_blob
    res = gcs_service.store_to_gcs("folder", "file.txt", "text/plain", b"bytes")
    assert res == "gs://test-bucket/folder/file.txt"
    mock_blob.upload_from_string.assert_called_once_with(
        b"bytes",
        content_type="text/plain",
    )


def test_store_to_gcs_decode_success(gcs_service):
    mock_blob = MagicMock()
    gcs_service.bucket.blob.return_value = mock_blob
    import base64

    encoded = base64.b64encode(b"hello").decode()
    res = gcs_service.store_to_gcs(
        "folder",
        "file.txt",
        "text/plain",
        encoded,
        decode=True,
    )
    assert res == "gs://test-bucket/folder/file.txt"
    mock_blob.upload_from_string.assert_called_once_with(
        b"hello",
        content_type="text/plain",
    )


def test_store_to_gcs_invalid_type(gcs_service):
    res = gcs_service.store_to_gcs("folder", "file.txt", "text/plain", 123)
    assert res == ""


@pytest.mark.parametrize(
    "bad_uri",
    [
        "gs://other-bucket/file.txt",
        "gs://test-bucket-evil/file.txt",
        "gs://test-bucket/../secret.txt",
        "gs://test-bucket/dir/../secret.txt",
        "gs://test-bucket/dir/..",
        "gs://test-bucket/dir/./secret.txt",
        "gs://test-bucket/dir\\..\\secret.txt",
        "gs://test-bucket/file\x00.txt",
        "gs://test-bucket/file\x1f.txt",
        "gs://test-bucket/file\x7f.txt",
        "gs://test-bucket/file\nname.txt",
        "gs://test-bucket/file\tname.txt",
        " gs://test-bucket/file.txt",
        "gs://test-bucket/file.txt ",
        "gs://test-bucket/",
        "gs://test-bucket",
        "gs:///file.txt",
        "gs://",
        "https://storage.googleapis.com/test-bucket/file.txt",
        "",
    ],
)
def test_parse_gcs_uri_for_bucket_rejects_malicious_inputs(bad_uri):
    assert parse_gcs_uri_for_bucket(bad_uri, "test-bucket") is None


def test_parse_gcs_uri_for_bucket_rejects_whitespace_bucket():
    assert (
        parse_gcs_uri_for_bucket("gs://test bucket/file.txt", "test bucket")
        is None
    )


def test_parse_gcs_uri_for_bucket_allows_valid_consecutive_dots_and_legacy_names():
    assert (
        parse_gcs_uri_for_bucket(
            "gs://test-bucket/brand-guidelines/5/Acme..Brand.pdf",
            "test-bucket",
        )
        == "brand-guidelines/5/Acme..Brand.pdf"
    )
    assert (
        parse_gcs_uri_for_bucket(
            "gs://test-bucket/source_assets/1/uploads/Screenshot 2026-04-15 at 10.30.00\u202fAM.png",
            "test-bucket",
        )
        == "source_assets/1/uploads/Screenshot 2026-04-15 at 10.30.00\u202fAM.png"
    )
    assert (
        parse_gcs_uri_for_bucket(
            "gs://test-bucket/source_assets/1/Logo #2.png",
            "test-bucket",
        )
        == "source_assets/1/Logo #2.png"
    )


def test_validate_app_gcs_uri_strict_vs_legacy(monkeypatch):
    bucket = config_service.GENMEDIA_BUCKET
    macos_uri = f"gs://{bucket}/source_assets/1/uploads/Screenshot 2026 at 10.30.00\u202fAM.png"
    hash_uri = f"gs://{bucket}/source_assets/1/Logo #2.png"
    query_uri = f"gs://{bucket}/source_assets/1/img?v=1.png"

    for legacy_uri in (macos_uri, hash_uri, query_uri):
        assert validate_app_gcs_uri(legacy_uri, strict=False) == legacy_uri
        with pytest.raises(ValueError):
            validate_app_gcs_uri(legacy_uri, strict=True)


def test_validate_app_gcs_uri_and_annotated_type(monkeypatch):
    bucket = config_service.GENMEDIA_BUCKET
    valid_uri = f"gs://{bucket}/source_assets/1/uploads/uuid/photo.png"
    assert validate_app_gcs_uri(valid_uri) == valid_uri
    space_uri = (
        f"gs://{bucket}/source_assets/1/uploads/uuid/Screenshot 2026.png"
    )
    assert validate_app_gcs_uri(space_uri) == space_uri
    assert (
        validate_app_gcs_uri(
            "gs://custom-bucket/dir/file.png", expected_bucket="custom-bucket"
        )
        == "gs://custom-bucket/dir/file.png"
    )

    adapter = TypeAdapter(AppGcsUri)
    assert adapter.validate_python(valid_uri) == valid_uri
    assert adapter.validate_python(space_uri) == space_uri

    invalid_uris = [
        "gs://other-bucket/a.png",
        f"gs://{bucket}-evil/a.png",
        f"gs://{bucket}/dir/../secret.png",
        f"gs://{bucket}/dir/./secret.png",
        f"gs://{bucket}/dir\\secret.png",
        f"gs://{bucket}/a\x00.png",
        f"gs://{bucket}/a\x1f.png",
        f"gs://{bucket}/a\x7f.png",
        f"gs://{bucket}/a\x85.png",
        f"gs://{bucket}/a\u00a0b.png",
        f"gs://{bucket}/a\tb.png",
        f"gs://{bucket}/a\nb.png",
        f" gs://{bucket}/a.png",
        f"gs://{bucket}/a.png ",
        f"gs://{bucket}/dir//img.png",
        f"gs://{bucket}/dir/",
        f"gs://{bucket}/img.png?alt=media",
        f"gs://{bucket}/img.png#frag",
        f"gs://{bucket}/",
        f"gs://{bucket}",
        "gs:///a.png",
        "https://example.com/a.png",
        f"GS://{bucket}/a.png",
        "",
    ]
    for bad in invalid_uris:
        with pytest.raises(ValueError):
            validate_app_gcs_uri(bad)
        with pytest.raises(ValidationError):
            adapter.validate_python(bad)

    with pytest.raises(ValueError):
        validate_app_gcs_uri("gs://any/a.png", expected_bucket="")
    with pytest.raises(ValueError):
        validate_app_gcs_uri(
            "gs://test bucket/a.png", expected_bucket="test bucket"
        )
    monkeypatch.setattr(config_service, "GENMEDIA_BUCKET", "")
    with pytest.raises(ValueError):
        validate_app_gcs_uri(valid_uri)
