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
"""Google Cloud Storage interface service."""


import base64
import logging
import os
import pathlib
from typing import Annotated

from google.api_core import exceptions
from google.cloud import storage
from pydantic import AfterValidator

from src.config.config_service import config_service

logger = logging.getLogger(__name__)


def _has_bucket_forbidden_chars(value: str) -> bool:
    """Returns True if bucket name contains whitespace or C0/C1 control chars."""
    return any(
        ch.isspace() or ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in value
    )


def _has_blob_read_forbidden_chars(value: str) -> bool:
    """Returns True if stored blob name contains C0 control chars or DEL."""
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _has_blob_strict_forbidden_chars(value: str) -> bool:
    """Returns True if API-input blob name has disallowed spaces/controls/delims."""
    return any(
        ord(ch) < 32
        or 127 <= ord(ch) <= 159
        or (ch.isspace() and ch != " ")
        or ch in {"?", "#"}
        for ch in value
    )


def parse_gcs_uri_for_bucket(gcs_uri: str, expected_bucket: str) -> str | None:
    """Validates that gcs_uri targets expected_bucket and returns blob name."""
    if (
        not isinstance(expected_bucket, str)
        or not expected_bucket
        or _has_bucket_forbidden_chars(expected_bucket)
    ):
        logger.error("GCS bucket name is not configured.")
        return None
    if (
        not isinstance(gcs_uri, str)
        or not gcs_uri
        or gcs_uri != gcs_uri.strip(" \t\r\n")
        or not gcs_uri.startswith("gs://")
    ):
        logger.error("Invalid GCS URI provided: %r", gcs_uri)
        return None

    parts = gcs_uri.removeprefix("gs://").split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        logger.error("Invalid GCS URI provided: %r", gcs_uri)
        return None

    bucket_name, blob_name = parts
    if _has_bucket_forbidden_chars(
        bucket_name
    ) or _has_blob_read_forbidden_chars(blob_name):
        logger.error("Invalid characters in GCS URI: %r", gcs_uri)
        return None

    if bucket_name != expected_bucket:
        logger.error(
            "GCS URI %r does not belong to bucket %r.",
            gcs_uri,
            expected_bucket,
        )
        return None

    if "\\" in blob_name or any(
        seg in (".", "..") for seg in blob_name.split("/")
    ):
        logger.error("Unsafe path segment in GCS URI: %r", gcs_uri)
        return None

    return blob_name


def validate_app_gcs_uri(
    gcs_uri: str,
    expected_bucket: str | None = None,
    *,
    strict: bool = True,
) -> str:
    """Validates that gcs_uri is a safe gs:// URI within the app bucket."""
    target_bucket = (
        expected_bucket
        if expected_bucket is not None
        else config_service.GENMEDIA_BUCKET
    )
    if not isinstance(target_bucket, str) or not target_bucket:
        raise ValueError("Storage bucket is not configured.")
    blob_name = parse_gcs_uri_for_bucket(gcs_uri, target_bucket)
    if blob_name is None or any(seg == "" for seg in blob_name.split("/")):
        raise ValueError("Invalid or disallowed GCS URI.")
    if strict and _has_blob_strict_forbidden_chars(blob_name):
        raise ValueError("Invalid or disallowed GCS URI.")
    return gcs_uri


AppGcsUri = Annotated[str, AfterValidator(validate_app_gcs_uri)]


class GcsService:
    """A service for interacting with Google Cloud Storage."""

    def __init__(self, bucket_name: str | None = None):
        """Initializes the GCS client and bucket."""
        self.cfg = config_service
        self.client = storage.Client(project=self.cfg.PROJECT_ID)
        self.bucket_name = bucket_name or self.cfg.GENMEDIA_BUCKET
        self.bucket = self.client.bucket(self.bucket_name)
        logger.info(
            "GcsService initialized for bucket: gs://%s", self.bucket_name
        )

    def download_from_gcs(
        self,
        gcs_uri_path: str,
        destination_file_path: str,
    ) -> str | None:
        """Downloads a blob from GCS and saves it to a local file path.

        Args:
            gcs_uri_path: The path to the file in the GCS bucket. Do not append
            the bucket name, just the folder and file path.
            Ex: '17025013387606323175/sample_0.mp4'

            destination_file_path: The local path to save the file to.

        Returns:
            The local path of the downloaded file, or None on failure.

        """
        os.makedirs(os.path.dirname(destination_file_path), exist_ok=True)
        blob = self.bucket.blob(gcs_uri_path)
        try:
            blob.download_to_filename(destination_file_path)
            return destination_file_path
        except exceptions.NotFound:
            logger.error(
                "Blob '%s' not found in bucket '%s'.",
                gcs_uri_path,
                self.bucket_name,
            )
            return None
        except exceptions.GoogleAPICallError as e:
            logger.error(
                "Failed to download '%s' from GCS: %s", gcs_uri_path, e
            )
            return None

    def download_bytes_from_gcs(self, gcs_uri: str) -> bytes | None:
        """Downloads a blob from GCS and returns its content as bytes.

        Args:
            gcs_uri: The full GCS URI (e.g., "gs://bucket-name/path/to/blob").

        Returns:
            The blob content as bytes, or None on failure.

        """
        blob_name = parse_gcs_uri_for_bucket(gcs_uri, self.bucket_name)
        if blob_name is None:
            return None

        try:
            bucket = self.client.bucket(self.bucket_name)
            blob = bucket.blob(blob_name)
            return blob.download_as_bytes()
        except exceptions.NotFound:
            logger.error("Blob '%s' not found.", gcs_uri)
            return None
        except (ValueError, exceptions.GoogleAPIError) as e:
            logger.error("Failed to download bytes from '%s': %s", gcs_uri, e)
            return None

    def download_stream_from_gcs(self, gcs_uri: str):
        """Yields chunks of bytes from a GCS blob.

        Args:
            gcs_uri: The full GCS URI (e.g., "gs://bucket-name/path/to/blob").

        """
        blob_name = parse_gcs_uri_for_bucket(gcs_uri, self.bucket_name)
        if blob_name is None:
            return

        try:
            bucket = self.client.bucket(self.bucket_name)
            blob = bucket.blob(blob_name)

            with blob.open("rb") as f:
                while chunk := f.read(8192):
                    yield chunk
        except Exception as e:
            logger.error("Failed to stream from '%s': %s", gcs_uri, e)
            raise e

    def upload_file_to_gcs(
        self,
        local_path: str,
        destination_blob_name: str,
        mime_type: str,
    ):
        """Checks if a local file exists and then uploads it to a GCS blob.

        Args:
            local_path: Path to the local file to upload.
            destination_blob_name: The name for the object in GCS.

        Raises:
            FileNotFoundError: If the file at local_path does not exist.

        """
        try:
            if not self.bucket_name:
                logger.error(
                    "GCS bucket name is not configured. Aborting upload."
                )
                return None

            if not pathlib.Path(local_path).is_file():
                raise FileNotFoundError(
                    f"Cannot upload file, not found at: {local_path}",
                )

            fresh_client = storage.Client(project=self.cfg.PROJECT_ID)
            bucket = fresh_client.bucket(self.bucket_name)
            blob = bucket.blob(destination_blob_name)
            blob.upload_from_filename(local_path, content_type=mime_type)
            return f"gs://{self.bucket_name}/{destination_blob_name}"
        except exceptions.NotFound:
            # This specific error usually means the BUCKET itself does not exist.
            logger.error(
                "Upload failed: The bucket 'gs://%s' was not found.",
                self.bucket_name,
            )
            return None
        except exceptions.GoogleAPICallError as e:
            logger.error("Failed to upload '%s': %s", destination_blob_name, e)
            return None

    def upload_bytes_to_gcs(
        self,
        content_bytes: bytes,
        destination_blob_name: str,
        mime_type: str,
    ):
        """Uploads bytes it to a GCS blob.

        Args:
            local_path: Path to the local file to upload.
            destination_blob_name: The name for the object in GCS.

        """
        try:
            fresh_client = storage.Client(project=self.cfg.PROJECT_ID)
            bucket = fresh_client.bucket(self.bucket_name)
            blob = bucket.blob(destination_blob_name)
            blob.upload_from_string(content_bytes, content_type=mime_type)
            return f"gs://{self.bucket_name}/{destination_blob_name}"
        except exceptions.NotFound:
            logger.error("Blob '%s' not found.", destination_blob_name)
            return None
        except exceptions.GoogleAPICallError as e:
            logger.error("Failed to upload '%s': %s", destination_blob_name, e)
            return None

    def delete_blob_from_uri(self, gcs_uri: str):
        """Deletes a blob from GCS using its full gs:// URI.

        Args:
            gcs_uri: The full GCS URI (e.g., "gs://bucket-name/path/to/blob").

        Returns:
            True if deletion was successful or blob didn't exist, False on error.

        """
        blob_name = parse_gcs_uri_for_bucket(gcs_uri, self.bucket_name)
        if blob_name is None:
            return False

        blob = self.bucket.blob(blob_name)
        try:
            blob.delete()
            logger.info("Successfully deleted blob: %s", gcs_uri)
            return True
        except exceptions.NotFound:
            logger.warning("Blob not found, could not delete: %s", gcs_uri)
            return True  # Treat as success if it's already gone
        except exceptions.GoogleAPICallError as e:
            logger.error("Failed to delete blob '%s': %s", gcs_uri, e)
            return False

    def store_to_gcs(
        self,
        folder: str,
        file_name: str,
        mime_type: str,
        contents: str | bytes,
        decode: bool = False,
        bucket_name: str | None = None,
    ):
        """Store contents to GCS"""
        actual_bucket_name = bucket_name if bucket_name else self.bucket_name
        logger.info(
            "Target project %s, target bucket %s",
            self.cfg.PROJECT_ID,
            actual_bucket_name,
        )
        destination_blob_name = f"{folder}/{file_name}"
        logger.info("Destination %s", destination_blob_name)
        try:
            blob = self.bucket.blob(destination_blob_name)

            # Upload the file decoding it first
            if decode:
                contents_bytes = base64.b64decode(contents)
                blob.upload_from_string(contents_bytes, content_type=mime_type)
            # Upload the file as bytes
            elif isinstance(contents, bytes):
                blob.upload_from_string(contents, content_type=mime_type)
            else:
                return ""

            return f"gs://{actual_bucket_name}/{destination_blob_name}"
        except exceptions.NotFound:
            logger.error(
                "Blob '%s' not found in bucket '%s'.",
                destination_blob_name,
                self.bucket_name,
            )
            return None
        except exceptions.GoogleAPICallError as e:
            logger.error(
                "Failed to download '%s' from GCS: %s", destination_blob_name, e
            )
            return None
