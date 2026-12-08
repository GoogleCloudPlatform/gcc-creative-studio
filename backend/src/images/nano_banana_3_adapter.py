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
"""Isolated Vertex v1beta1 httpx REST adapter for Gemini Nano Banana 3."""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Callable
from dataclasses import dataclass, field
import logging
import re
from typing import Any, Literal

import google.auth
from google.auth.transport.requests import Request as GoogleAuthRequest
import httpx

from src.common.base_dto import resolve_nano_banana_3_vertex_model
from src.common.secret_redaction import (
    redact_secrets,
    register_redact_token,
)
from src.images.nb3_validation import UpscaleTier

logger = logging.getLogger(__name__)

CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
NB3_GLOBAL_HOST = "https://aiplatform.googleapis.com"
NB3_GLOBAL_LOCATION = "global"
MAX_DIRECT_UPSCALE_IMAGES = 14

BackgroundMode = Literal["AUTO", "OPAQUE", "TRANSPARENT"]
ThinkingLevel = Literal["MINIMAL", "LOW", "MEDIUM", "HIGH"]
OutputMimeType = Literal["image/png", "image/jpeg"]

_STANDARD_THINKING_LEVELS = frozenset({"MINIMAL", "LOW", "MEDIUM", "HIGH"})
_RETRYABLE_STATUS_CODES = frozenset({429, 503})
_LOCATION_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_BEARER_TOKEN_RE = re.compile(
    r"(?i)\b(bearer)\s+[A-Za-z0-9\-_~+/]+(?:\.[A-Za-z0-9\-_~+/]+)*=*"
)
_YA29_TOKEN_RE = re.compile(
    r"\bya29\.[A-Za-z0-9\-_~+/]+(?:\.[A-Za-z0-9\-_~+/]+)*=*"
)
_EXC_FORMATTER = logging.Formatter()


class _BearerRedactionFilter(logging.Filter):
    """Scrubs bearer tokens and secrets from log messages and traces."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pylint: disable=broad-exception-caught
            if isinstance(record.msg, str):
                record.msg = scrub_auth_secrets(record.msg)
            if isinstance(record.args, tuple):
                record.args = tuple(
                    scrub_auth_secrets(a) if isinstance(a, str) else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: scrub_auth_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        else:
            scrubbed = scrub_auth_secrets(message)
            has_obj = isinstance(record.args, dict) or (
                isinstance(record.args, tuple)
                and any(
                    not isinstance(a, (str, int, float, bool, type(None)))
                    for a in record.args
                )
            )
            if scrubbed != message or has_obj:
                record.msg = scrubbed
                record.args = None

        exc_info = record.exc_info
        if isinstance(exc_info, BaseException):
            exc_info = (type(exc_info), exc_info, exc_info.__traceback__)
        elif not (
            isinstance(exc_info, tuple)
            and len(exc_info) == 3
            and exc_info[0] is not None
        ):
            if isinstance(exc_info, tuple):
                record.exc_info = None
            exc_info = None

        if exc_info is not None:
            tb = record.exc_text or _EXC_FORMATTER.formatException(exc_info)
            record.exc_text = scrub_auth_secrets(tb)
            record.exc_info = None
        elif isinstance(record.exc_text, str):
            record.exc_text = scrub_auth_secrets(record.exc_text)
        if isinstance(record.stack_info, str):
            record.stack_info = scrub_auth_secrets(record.stack_info)
        return True


if not any(isinstance(f, _BearerRedactionFilter) for f in logger.filters):
    logger.addFilter(_BearerRedactionFilter())


class NanoBanana3ApiError(RuntimeError):
    """Sanitized Vertex v1beta1 error raised by NanoBanana3Adapter."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = scrub_auth_secrets(message)
        super().__init__(
            f"Nano Banana 3 API error ({status_code}): {self.message}"
        )


@dataclass(frozen=True)
class Nb3OutputImage:
    """Decoded non-thought output raster image."""

    data: bytes
    mime_type: str


@dataclass(frozen=True)
class Nb3GenerateResult:
    """Parsed response from Vertex v1beta1 generateContent."""

    images: list[Nb3OutputImage] = field(default_factory=list)
    text_parts: list[str] = field(default_factory=list)
    grounding_metadata: dict[str, Any] | None = None
    part_summary: list[str] = field(default_factory=list)


def scrub_auth_secrets(text: str, token: str | None = None) -> str:
    """Redacts bearer tokens, active credentials, and auth headers."""
    cleaned = str(text)
    if token:
        cleaned = cleaned.replace(token, "[REDACTED]")
    cleaned = _BEARER_TOKEN_RE.sub(
        lambda m: f"{m.group(1)} [REDACTED]", cleaned
    )
    cleaned = _YA29_TOKEN_RE.sub("[REDACTED]", cleaned)
    return redact_secrets(cleaned)


def _normalize_location(location: str | None) -> str:
    clean = (
        location or NB3_GLOBAL_LOCATION
    ).strip().lower() or NB3_GLOBAL_LOCATION
    if not _LOCATION_RE.fullmatch(clean):
        raise ValueError(f"Invalid Vertex AI location: {location!r}")
    return clean


def build_vertex_generate_url(
    project_id: str,
    model_id: str | None = None,
    location: str = NB3_GLOBAL_LOCATION,
) -> str:
    """Builds the Vertex v1beta1 generateContent endpoint URL."""
    clean_project = (project_id or "").strip()
    if not clean_project:
        raise ValueError("project_id is required for Nano Banana 3 URL.")
    resolved_model = resolve_nano_banana_3_vertex_model(model_id)
    clean_location = _normalize_location(location)
    host = (
        NB3_GLOBAL_HOST
        if clean_location == NB3_GLOBAL_LOCATION
        else f"https://{clean_location}-aiplatform.googleapis.com"
    )
    return (
        f"{host}/v1beta1/projects/{clean_project}/"
        f"locations/{clean_location}/publishers/google/"
        f"models/{resolved_model}:generateContent"
    )


def default_access_token() -> str:
    """Fetches a fresh OAuth access token using Application Default Creds."""
    creds, _ = google.auth.default(scopes=[CLOUD_PLATFORM_SCOPE])
    if not getattr(creds, "valid", False) or not getattr(creds, "token", None):
        creds.refresh(GoogleAuthRequest())
    token = getattr(creds, "token", None)
    if not isinstance(token, str) or not token.strip():
        raise NanoBanana3ApiError(401, "Failed to obtain GCP access token.")
    return token.strip()


def _b64_encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _inline_part(
    data: bytes,
    mime_type: str,
    *,
    ultra_high_detail: bool = False,
) -> dict[str, Any]:
    part: dict[str, Any] = {
        "inlineData": {"mimeType": mime_type, "data": _b64_encode(data)}
    }
    if ultra_high_detail:
        part["mediaResolution"] = {"level": "MEDIA_RESOLUTION_ULTRA_HIGH"}
    return part


def build_generate_payload(
    *,
    prompt: str,
    reference_images: list[tuple[bytes, str]] | None = None,
    reference_videos: list[tuple[bytes, str]] | None = None,
    aspect_ratio: str | None = None,
    image_size: str | None = "2K",
    output_mime_type: OutputMimeType = "image/png",
    background: BackgroundMode | None = None,
    thinking_level: ThinkingLevel | None = None,
    google_search: bool = False,
    image_search: bool = False,
    url_context: bool = False,
    ultra_high_reference_detail: bool = False,
) -> dict[str, Any]:
    """Builds a Vertex v1beta1 generateContent JSON payload for NB3."""
    if not (prompt or "").strip():
        raise ValueError("Prompt cannot be empty.")
    if (
        thinking_level is not None
        and thinking_level not in _STANDARD_THINKING_LEVELS
    ):
        raise ValueError(
            f"Invalid thinking_level {thinking_level!r}: "
            f"expected one of {sorted(_STANDARD_THINKING_LEVELS)}."
        )
    if background == "TRANSPARENT" and output_mime_type != "image/png":
        raise ValueError("TRANSPARENT background requires image/png.")

    parts: list[dict[str, Any]] = []
    for data, mime in reference_images or []:
        parts.append(
            _inline_part(
                data, mime, ultra_high_detail=ultra_high_reference_detail
            )
        )
    for data, mime in reference_videos or []:
        parts.append(_inline_part(data, mime))
    parts.append({"text": prompt})

    img_cfg: dict[str, Any] = {
        "imageOutputOptions": {"mimeType": output_mime_type}
    }
    if image_size:
        img_cfg["imageSize"] = image_size
    if aspect_ratio and aspect_ratio not in ("auto", "other"):
        img_cfg["aspectRatio"] = aspect_ratio
    if background is not None:
        img_cfg["background"] = background

    gen_cfg: dict[str, Any] = {
        "responseModalities": ["TEXT", "IMAGE"],
        "imageConfig": img_cfg,
    }
    if thinking_level is not None:
        gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level}

    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_cfg,
    }

    tools: list[dict[str, Any]] = []
    st = {
        **({"webSearch": {}} if google_search else {}),
        **({"imageSearch": {}} if image_search else {}),
    }
    if st:
        tools.append({"googleSearch": {"searchTypes": st}})
    if url_context:
        tools.append({"urlContext": {}})
    if tools:
        payload["tools"] = tools
    return payload


def build_upscale_payload(
    images: list[tuple[bytes, str]],
    target_resolution: UpscaleTier,
    output_mime_type: OutputMimeType = "image/png",
) -> dict[str, Any]:
    """Builds a direct NB3 UPSCALE payload (zero text, no background/AR)."""
    if not 1 <= len(images) <= MAX_DIRECT_UPSCALE_IMAGES:
        raise ValueError(
            f"Direct upscale requires 1..{MAX_DIRECT_UPSCALE_IMAGES} images."
        )
    if target_resolution not in ("2K", "4K", "8K"):
        raise ValueError(f"Unsupported upscale target: {target_resolution!r}")
    if output_mime_type not in ("image/png", "image/jpeg"):
        raise ValueError(f"Unsupported output mime type: {output_mime_type}")
    return {
        "contents": [
            {"role": "user", "parts": [_inline_part(d, m) for d, m in images]}
        ],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {
                "task": "UPSCALE",
                "imageSize": target_resolution,
                "imageOutputOptions": {"mimeType": output_mime_type},
            },
        },
    }


_MAX_PART_SUMMARY_ENTRIES = 20


def _first_non_empty_str(*candidates: Any) -> str | None:
    for val in candidates:
        if isinstance(val, str):
            stripped = val.strip()
            if stripped:
                return stripped
    return None


def _clean_summary_token(raw: Any, default: str = "unknown") -> str:
    if not isinstance(raw, str) or not raw.strip():
        return default
    return scrub_auth_secrets(raw.strip())[:80] or default


def _summarize_part(raw_part: dict[str, Any]) -> str:
    """Builds a non-secret structural summary tag for one response part."""
    prefix = "thought:" if bool(raw_part.get("thought")) else ""
    if isinstance(inline := raw_part.get("inlineData"), dict):
        mime = _clean_summary_token(
            _first_non_empty_str(
                inline.get("mimeType"), inline.get("mime_type")
            )
        )
        dname = _first_non_empty_str(
            inline.get("displayName"),
            inline.get("display_name"),
            raw_part.get("displayName"),
            raw_part.get("display_name"),
        )
        suffix = (
            f"(displayName={scrub_auth_secrets(dname)[:80]})" if dname else ""
        )
        return f"{prefix}inlineData:{mime}{suffix}"
    for call_key in ("toolCall", "functionCall"):
        if isinstance(call := raw_part.get(call_key), dict):
            tname = _clean_summary_token(
                _first_non_empty_str(
                    call.get("toolType"),
                    call.get("tool_type"),
                    call.get("name"),
                )
            )
            args = call.get("args")
            arg_keys = (
                scrub_auth_secrets(",".join(str(k) for k in args.keys()))[:80]
                if isinstance(args, dict) and args
                else ""
            )
            suffix = f"(args={arg_keys})" if arg_keys else ""
            return f"{prefix}{call_key}:{tname}{suffix}"
    for resp_key in ("toolResponse", "functionResponse"):
        if isinstance(resp := raw_part.get(resp_key), dict):
            tname = _clean_summary_token(
                _first_non_empty_str(
                    resp.get("toolType"),
                    resp.get("tool_type"),
                    resp.get("name"),
                )
            )
            return f"{prefix}{resp_key}:{tname}"
    if isinstance(fdata := raw_part.get("fileData"), dict):
        mime = _clean_summary_token(
            _first_non_empty_str(fdata.get("mimeType"), fdata.get("mime_type"))
        )
        return f"{prefix}fileData:{mime}"
    if "text" in raw_part and raw_part["text"] is not None:
        return f"{prefix}text(len={len(str(raw_part['text']))})"
    keys = scrub_auth_secrets(
        ",".join(
            sorted(
                k for k in raw_part if k not in ("thought", "thoughtSignature")
            )
        )
    )[:80]
    return f"{prefix}{keys or 'empty'}"


def parse_generate_response(response_json: dict[str, Any]) -> Nb3GenerateResult:
    """Parses non-thought images, text, grounding metadata, and part summary."""
    candidates = response_json.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        feedback = response_json.get("promptFeedback")
        block = (
            feedback.get("blockReason") if isinstance(feedback, dict) else None
        )
        suffix = f" (blocked: {block})" if block else ""
        raise NanoBanana3ApiError(
            502, f"Nano Banana 3 returned no candidates{suffix}."
        )

    candidate = candidates[0] if isinstance(candidates[0], dict) else {}
    content = candidate.get("content")
    raw_parts = (
        content.get("parts") if isinstance(content, dict) else None
    ) or []
    images: list[Nb3OutputImage] = []
    text_parts: list[str] = []
    part_summary: list[str] = []

    for raw_part in raw_parts:
        if not isinstance(raw_part, dict):
            continue
        if len(part_summary) < _MAX_PART_SUMMARY_ENTRIES:
            part_summary.append(_summarize_part(raw_part))
        if bool(raw_part.get("thought")):
            continue
        inline = raw_part.get("inlineData")
        if isinstance(inline, dict):
            mime = str(
                inline.get("mimeType") or inline.get("mime_type") or ""
            ).strip()
            base_mime = mime.split(";", 1)[0].strip().lower()
            raw_b64 = inline.get("data") or ""
            if isinstance(raw_b64, str) and raw_b64:
                try:
                    raw_bytes = base64.b64decode(
                        re.sub(r"\s+", "", raw_b64), validate=True
                    )
                except (binascii.Error, ValueError) as exc:
                    raise NanoBanana3ApiError(
                        502,
                        "Nano Banana 3 returned malformed base64 inline data.",
                    ) from exc
            else:
                raw_bytes = b""
            if base_mime.startswith("image/") and raw_bytes:
                out_mime = base_mime if ";" in mime else (mime or base_mime)
                images.append(Nb3OutputImage(raw_bytes, out_mime))
        elif raw_part.get("text"):
            text_parts.append(str(raw_part["text"]))

    return Nb3GenerateResult(
        images=images,
        text_parts=text_parts,
        grounding_metadata=candidate.get("groundingMetadata"),
        part_summary=part_summary,
    )


def parse_upscale_response(
    response_json: dict[str, Any], expected_count: int
) -> list[tuple[bytes, str]]:
    """Extracts upscaled image bytes strictly matching input order."""
    parsed = parse_generate_response(response_json)
    if len(parsed.images) != expected_count:
        raise NanoBanana3ApiError(
            502,
            f"Expected {expected_count} upscaled image(s), got {len(parsed.images)}.",
        )
    return [(img.data, img.mime_type) for img in parsed.images]


class NanoBanana3Adapter:
    """Async Vertex v1beta1 REST client for Gemini Nano Banana 3."""

    def __init__(
        self,
        project_id: str,
        model_id: str = "gemini-nano-banana-3",
        location: str = NB3_GLOBAL_LOCATION,
        *,
        timeout_seconds: float = 180.0,
        max_retries: int = 2,
        token_provider: Callable[[], str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.project_id = project_id
        self.model_id = resolve_nano_banana_3_vertex_model(model_id)
        self.location = _normalize_location(location)
        self._url = build_vertex_generate_url(
            project_id, model_id=self.model_id, location=self.location
        )
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self._token_provider = token_provider or default_access_token
        self._transport = transport

    async def _post_generate_content(
        self, payload: dict[str, Any]
    ) -> dict[str, Any]:
        token: str | None = None
        last_error: NanoBanana3ApiError | None = None
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self._transport
        ) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    raw_token = await asyncio.to_thread(self._token_provider)
                    if not isinstance(raw_token, str) or not raw_token.strip():
                        raise NanoBanana3ApiError(
                            401, "Failed to obtain GCP access token."
                        )
                    token = raw_token.strip()
                    register_redact_token(token)
                except NanoBanana3ApiError:
                    raise
                except Exception as exc:
                    raise NanoBanana3ApiError(
                        401, scrub_auth_secrets(str(exc), token)
                    ) from None
                try:
                    headers = {
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    }
                    resp = await client.post(
                        self._url, json=payload, headers=headers
                    )
                except httpx.TimeoutException as exc:
                    last_error = NanoBanana3ApiError(
                        504, f"Timed out: {scrub_auth_secrets(str(exc), token)}"
                    )
                    logger.warning(
                        "NB3 timeout (%d/%d): %s",
                        attempt + 1,
                        self.max_retries + 1,
                        last_error.message,
                    )
                except httpx.HTTPError as exc:
                    raise NanoBanana3ApiError(
                        502,
                        f"HTTP transport error: {scrub_auth_secrets(str(exc), token)}",
                    ) from None
                else:
                    if resp.status_code == 200:
                        try:
                            parsed = resp.json()
                            if not isinstance(parsed, dict):
                                raise ValueError(
                                    f"Expected JSON object, got {type(parsed).__name__}"
                                )
                            return parsed
                        except ValueError as exc:
                            bad = scrub_auth_secrets(
                                f"Invalid JSON ({exc}): {resp.text[:4096]}",
                                token,
                            )[:500]
                            raise NanoBanana3ApiError(502, bad) from None
                    snippet = scrub_auth_secrets(resp.text[:4096], token)[:500]
                    last_error = NanoBanana3ApiError(resp.status_code, snippet)
                    if resp.status_code not in _RETRYABLE_STATUS_CODES:
                        raise last_error
                    logger.warning(
                        "NB3 status %d (%d/%d)",
                        resp.status_code,
                        attempt + 1,
                        self.max_retries + 1,
                    )
                if attempt < self.max_retries:
                    await asyncio.sleep(0.5 * (2**attempt))
        assert last_error is not None
        raise last_error

    async def generate_content(self, **kwargs: Any) -> Nb3GenerateResult:
        """Executes a standard or grounded NB3 generateContent request."""
        raw = await self._post_generate_content(
            build_generate_payload(**kwargs)
        )
        return parse_generate_response(raw)

    async def upscale_images(
        self,
        images: list[tuple[bytes, str]],
        target_resolution: UpscaleTier,
        output_mime_type: OutputMimeType = "image/png",
    ) -> list[tuple[bytes, str]]:
        """Executes direct NB3 upscaling for 1..14 images."""
        payload = build_upscale_payload(
            images, target_resolution, output_mime_type
        )
        return parse_upscale_response(
            await self._post_generate_content(payload), len(images)
        )
