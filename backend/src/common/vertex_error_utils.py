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
"""Helpers to format Vertex AI publisher model errors into user guidance."""

import re

_MODEL_PATH_RE = re.compile(
    r"(?:publishers/google/)?models/"
    r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)"
)
_VERTEX_RESOURCE_MODEL_RE = re.compile(
    r"(?:locations/[A-Za-z0-9-]+/|publishers/google/)models/"
    r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)"
)
_LOCATION_PATH_RE = re.compile(r"locations/([A-Za-z0-9-]+)")

_NOT_FOUND_MARKERS = (
    "not_found",
    "was not found",
    "not found",
)
_PERMISSION_MARKERS = (
    "permission_denied",
    "permission denied",
    "does not have access",
    "has not been enabled",
    "access denied",
)
_VERTEX_MODEL_MARKERS = (
    "publisher model",
    "publishers/google/models/",
    "aiplatform",
    "vertex",
)
_NON_MODEL_RESOURCE_MARKERS = (
    "gs://",
    "storage.googleapis.com",
    "storage.objects.",
    "texttospeech.googleapis.com",
    "youtube.com",
    "youtu.be",
)


def _extract_error_code(error: Exception) -> int | None:
    """Extracts an HTTP or gRPC integer status code from an exception."""
    for attr in ("code", "status_code"):
        val = getattr(error, attr, None)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    if error.args and isinstance(error.args[0], dict):
        dict_code = error.args[0].get("code")
        if isinstance(dict_code, int) and not isinstance(dict_code, bool):
            return dict_code
    return None


def _extract_error_text(error: Exception) -> str:
    """Combines str(error) with any HTTP response body payload text."""
    raw = str(error)
    raw_body = getattr(error, "body", None)
    if isinstance(raw_body, bytes):
        body_text = raw_body.decode("utf-8", errors="replace")
    elif isinstance(raw_body, str):
        body_text = raw_body
    else:
        body_text = ""
    if body_text.strip():
        return f"{raw}\n{body_text}" if raw else body_text
    return raw


def _is_vertex_sdk_exception(error: Exception) -> bool:
    module = getattr(type(error), "__module__", "") or ""
    return module.startswith("google.genai.") or module.startswith(
        "google.cloud.aiplatform"
    )


def format_vertex_model_error(
    error: Exception,
    *,
    model_name: str | None = None,
    location: str | None = None,
) -> str | None:
    """Returns actionable remediation copy for Vertex publisher 404/403 errors.

    Parses the actual ``models/<id>`` and ``locations/<loc>`` from the exception
    payload first so failures inside nested helper calls are attributed
    accurately, falling back to ``model_name`` / ``location`` when absent.
    Returns ``None`` for non-matching errors (including GCS/input-asset and
    Cloud Text-to-Speech errors) so callers keep existing handling.
    """
    code = _extract_error_code(error)
    if code is not None and code not in (404, 5, 403, 7):
        return None

    raw = _extract_error_text(error)
    lower = raw.lower()
    if any(marker in lower for marker in _NON_MODEL_RESOURCE_MARKERS):
        return None

    vertex_model_match = _VERTEX_RESOURCE_MODEL_RE.search(raw)
    model_match = vertex_model_match or _MODEL_PATH_RE.search(raw)
    loc_match = _LOCATION_PATH_RE.search(raw)

    has_vertex_context = (
        bool(vertex_model_match)
        or _is_vertex_sdk_exception(error)
        or any(marker in lower for marker in _VERTEX_MODEL_MARKERS)
        or (
            bool(error.args)
            and isinstance(error.args[0], dict)
            and code in (5, 7, 403, 404)
        )
    )
    if not has_vertex_context:
        return None

    if code in (404, 5):
        has_not_found, has_permission = True, False
    elif code in (403, 7):
        has_not_found, has_permission = False, True
    else:
        has_not_found = any(marker in lower for marker in _NOT_FOUND_MARKERS)
        has_permission = any(marker in lower for marker in _PERMISSION_MARKERS)

    if not has_not_found and not has_permission:
        return None

    resolved_model = model_match.group(1) if model_match else model_name
    resolved_location = loc_match.group(1) if loc_match else location
    subject = (
        f"Model '{resolved_model}'" if resolved_model else "The selected model"
    )
    loc_suffix = f" ({resolved_location})" if resolved_location else ""

    if has_not_found:
        return (
            f"{subject} is not available in this project or "
            f"region{loc_suffix}. "
            "Ask an admin to enable access to this model in Vertex AI Model "
            "Garden or verify the deployment region, or choose another model."
        )

    return (
        f"Access to {subject} was denied{loc_suffix}. Ask an admin to enable "
        "Vertex AI access and required IAM permissions for this model, or "
        "choose another model."
    )
