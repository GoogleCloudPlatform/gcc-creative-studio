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
"""Unit tests for NanoBanana3Adapter and NB3 model/config resolution."""

import base64
import io
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from PIL import Image as PILImage
from pydantic import ValidationError
import pytest

from src.common.base_dto import (
    AspectRatioEnum,
    GenerationModelEnum,
    is_nano_banana_3_model,
    resolve_nano_banana_3_vertex_model,
)
from src.config.config_service import ConfigService
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.images.nano_banana_3_adapter import (
    NanoBanana3Adapter,
    NanoBanana3ApiError,
    Nb3GenerateResult,
    Nb3OutputImage,
    _BearerRedactionFilter,
    build_generate_payload,
    build_upscale_payload,
    build_vertex_generate_url,
    logger as adapter_logger,
    parse_generate_response,
    parse_upscale_response,
    register_redact_token,
    scrub_auth_secrets,
)
from src.images.nb3_generation_handlers import _persist_nb3_outputs_sync


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def test_url_config_and_model_resolution() -> None:
    assert ConfigService.model_fields["NANO_BANANA_3_MODEL_ID"].default == (
        "gemini-nano-banana-3"
    )
    assert ConfigService.model_fields["NANO_BANANA_3_LOCATION"].default == (
        "global"
    )
    assert is_nano_banana_3_model(GenerationModelEnum.GEMINI_NANO_BANANA_3)
    assert is_nano_banana_3_model("  GEMINI-NANO-BANANA-3  ")
    assert not is_nano_banana_3_model("imagen-3.0-generate-002")
    assert not is_nano_banana_3_model(None)
    assert GenerationModelEnum.GEMINI_NANO_BANANA_3.is_gemini_image_model
    assert GenerationModelEnum.GEMINI_NANO_BANANA_3.supported_resolutions == [
        "1K",
        "2K",
        "4K",
        "8K",
    ]
    assert GenerationModelEnum.GEMINI_NANO_BANANA_3.max_total_inputs == 14

    assert resolve_nano_banana_3_vertex_model(None) == "gemini-nano-banana-3"
    assert resolve_nano_banana_3_vertex_model("") == "gemini-nano-banana-3"
    assert (
        resolve_nano_banana_3_vertex_model("  gemini-nano-banana-3  ")
        == "gemini-nano-banana-3"
    )

    assert build_vertex_generate_url("demo-proj") == (
        "https://aiplatform.googleapis.com/v1beta1/projects/demo-proj/"
        "locations/global/publishers/google/models/gemini-nano-banana-3:"
        "generateContent"
    )
    assert build_vertex_generate_url("demo-proj", location="   ") == (
        "https://aiplatform.googleapis.com/v1beta1/projects/demo-proj/"
        "locations/global/publishers/google/models/gemini-nano-banana-3:"
        "generateContent"
    )
    assert (
        build_vertex_generate_url(
            "demo-proj", "gemini-nano-banana-3", location="us-central1"
        )
        == "https://us-central1-aiplatform.googleapis.com/v1beta1/projects/"
        "demo-proj/locations/us-central1/publishers/google/models/"
        "gemini-nano-banana-3:generateContent"
    )
    regional_adapter = NanoBanana3Adapter(
        project_id="demo-proj",
        model_id="gemini-nano-banana-3",
        location="US-CENTRAL1",
    )
    assert regional_adapter.location == "us-central1"
    assert regional_adapter._url == (
        "https://us-central1-aiplatform.googleapis.com/v1beta1/projects/"
        "demo-proj/locations/us-central1/publishers/google/models/"
        "gemini-nano-banana-3:generateContent"
    )
    for bad_loc in ("us-central1.evil.com", "global/foo", "-bad"):
        with pytest.raises(ValueError, match="Invalid Vertex AI location"):
            build_vertex_generate_url("demo-proj", location=bad_loc)


def test_build_generate_payload_standard_and_constraints() -> None:
    payload = build_generate_payload(
        prompt="Studio sneaker render",
        aspect_ratio="16:9",
        image_size="4K",
        background="TRANSPARENT",
        output_mime_type="image/png",
        thinking_level="HIGH",
    )
    gen_cfg = payload["generationConfig"]
    assert gen_cfg["responseModalities"] == ["TEXT", "IMAGE"]
    assert gen_cfg["thinkingConfig"] == {"thinkingLevel": "HIGH"}
    assert gen_cfg["imageConfig"] == {
        "imageOutputOptions": {"mimeType": "image/png"},
        "imageSize": "4K",
        "aspectRatio": "16:9",
        "background": "TRANSPARENT",
    }
    assert payload["contents"] == [
        {"role": "user", "parts": [{"text": "Studio sneaker render"}]}
    ]

    with pytest.raises(ValueError, match="Prompt cannot be empty"):
        build_generate_payload(prompt="   ")
    with pytest.raises(ValueError, match="Invalid thinking_level"):
        build_generate_payload(
            prompt="Standard",
            thinking_level="XHIGH",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="image/png"):
        build_generate_payload(
            prompt="Bad bg",
            background="TRANSPARENT",
            output_mime_type="image/jpeg",
        )


def test_build_generate_payload_grounding_and_ultra_high() -> None:
    payload = build_generate_payload(
        prompt="Replace watch face using ref",
        reference_images=[(b"ref1", "image/jpeg")],
        reference_videos=[(b"vid1", "video/mp4")],
        image_size="2K",
        google_search=True,
        image_search=True,
        url_context=True,
        ultra_high_reference_detail=True,
    )
    parts = payload["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == "image/jpeg"
    assert parts[0]["mediaResolution"] == {
        "level": "MEDIA_RESOLUTION_ULTRA_HIGH"
    }
    assert parts[1]["inlineData"]["mimeType"] == "video/mp4"
    assert "mediaResolution" not in parts[1]
    assert parts[2] == {"text": "Replace watch face using ref"}

    assert payload["tools"] == [
        {"googleSearch": {"searchTypes": {"webSearch": {}, "imageSearch": {}}}},
        {"urlContext": {}},
    ]

    # Independent grounding toggles: webSearch-only, imageSearch-only, both.
    web_only = build_generate_payload(prompt="News", google_search=True)
    assert web_only["tools"] == [
        {"googleSearch": {"searchTypes": {"webSearch": {}}}}
    ]
    img_only = build_generate_payload(prompt="Refs", image_search=True)
    assert img_only["tools"] == [
        {"googleSearch": {"searchTypes": {"imageSearch": {}}}}
    ]
    both_search = build_generate_payload(
        prompt="Both", google_search=True, image_search=True
    )
    assert both_search["tools"] == [
        {"googleSearch": {"searchTypes": {"webSearch": {}, "imageSearch": {}}}}
    ]


def test_parse_generate_response_skips_thoughts_and_caps_part_summary() -> None:
    resp = {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [
                        {"thought": True, "text": "internal thought"},
                        {
                            "thought": True,
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": _b64(b"thought-img"),
                            },
                        },
                        {
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": _b64(b"hero-png"),
                            }
                        },
                        {"text": "Rendered studio hero."},
                    ],
                },
                "groundingMetadata": {"webSearchQueries": ["sneaker"]},
            }
        ]
    }
    parsed = parse_generate_response(resp)
    assert len(parsed.images) == 1
    assert parsed.images[0].data == b"hero-png"
    assert parsed.images[0].mime_type == "image/png"
    assert parsed.text_parts == ["Rendered studio hero."]
    assert parsed.grounding_metadata == {"webSearchQueries": ["sneaker"]}
    assert parsed.part_summary == [
        "thought:text(len=16)",
        "thought:inlineData:image/png",
        "inlineData:image/png",
        "text(len=21)",
    ]

    many_parts_resp = {
        "candidates": [
            {"content": {"parts": [{"text": f"line {i}"} for i in range(25)]}}
        ]
    }
    res_many = parse_generate_response(many_parts_resp)
    assert len(res_many.part_summary) == 20

    # Empty, whitespace-only, or missing inlineData.data must not emit 0-byte images.
    empty_inline_resp = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"inlineData": {"mimeType": "image/png", "data": ""}},
                        {"inlineData": {"mimeType": "image/png"}},
                        {
                            "inlineData": {
                                "mimeType": "image/jpeg",
                                "data": "   \n ",
                            }
                        },
                        {
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": _b64(b"non-empty"),
                            }
                        },
                    ]
                }
            }
        ]
    }
    res_empty = parse_generate_response(empty_inline_resp)
    assert len(res_empty.images) == 1
    assert res_empty.images[0].data == b"non-empty"
    with pytest.raises(NanoBanana3ApiError, match="Expected 2.*got 1"):
        parse_upscale_response(empty_inline_resp, expected_count=2)


def test_upscale_payload_and_response_strict_order() -> None:
    imgs = [(b"img-one", "image/png"), (b"img-two", "image/jpeg")]
    payload = build_upscale_payload(imgs, target_resolution="8K")
    assert payload["generationConfig"] == {
        "responseModalities": ["IMAGE"],
        "imageConfig": {
            "task": "UPSCALE",
            "imageSize": "8K",
            "imageOutputOptions": {"mimeType": "image/png"},
        },
    }
    parts = payload["contents"][0]["parts"]
    assert len(parts) == 2
    assert all("text" not in p for p in parts)
    assert "background" not in payload["generationConfig"]["imageConfig"]
    assert "aspectRatio" not in payload["generationConfig"]["imageConfig"]

    with pytest.raises(ValueError, match=r"1\.\.14"):
        build_upscale_payload(
            [(b"x", "image/png")] * 15, target_resolution="2K"
        )

    raw_resp = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "thought": True,
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": _b64(b"ignored"),
                            },
                        },
                        {
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": _b64(b"up-one"),
                            }
                        },
                        {
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": _b64(b"up-two"),
                            }
                        },
                    ]
                }
            }
        ]
    }
    outputs = parse_upscale_response(raw_resp, expected_count=2)
    assert outputs == [(b"up-one", "image/png"), (b"up-two", "image/png")]

    with pytest.raises(NanoBanana3ApiError, match="Expected 3"):
        parse_upscale_response(raw_resp, expected_count=3)


@pytest.mark.anyio
async def test_adapter_retries_503_and_scrubs_bearer_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    oauth_prefix = "ya" + "29."
    secret_tok = f"{oauth_prefix}super-secret-oauth-token-123"
    attempts = 0
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        seen_urls.append(str(request.url))
        if attempts < 3:
            return httpx.Response(503, text="upstream busy")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": _b64(b"final-png"),
                                    },
                                }
                            ]
                        }
                    }
                ]
            },
        )

    adapter = NanoBanana3Adapter(
        project_id="my-proj",
        model_id="gemini-nano-banana-3",
        max_retries=2,
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(handler),
    )
    with patch(
        "src.images.nano_banana_3_adapter.asyncio.sleep",
        new_callable=AsyncMock,
    ):
        res = await adapter.generate_content(prompt="Test render")

    assert attempts == 3
    assert seen_urls[0] == (
        "https://aiplatform.googleapis.com/v1beta1/projects/my-proj/"
        "locations/global/publishers/google/models/gemini-nano-banana-3:"
        "generateContent"
    )
    assert res.images[0].data == b"final-png"

    # Secret echoed in 400 / timeout error must be scrubbed in exception & logs.
    def leak_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(
            400, text=f"bad Authorization: Bearer {secret_tok} rejected"
        )

    leak_adapter = NanoBanana3Adapter(
        project_id="my-proj",
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(leak_handler),
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(NanoBanana3ApiError) as exc_info:
            await leak_adapter.generate_content(prompt="Fail safely")

    assert secret_tok not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)
    assert secret_tok not in caplog.text

    # Exact equality scrubbing around punctuation and 500-char boundary.
    exact_raw = f'err ["Bearer {secret_tok}"] ({secret_tok})'
    assert scrub_auth_secrets(exact_raw, secret_tok) == (
        'err ["Bearer [REDACTED]"] ([REDACTED])'
    )

    boundary_body = ("A" * 490) + f"Bearer {secret_tok}" + " tail"
    boundary_adapter = NanoBanana3Adapter(
        project_id="my-proj",
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(
            lambda r: httpx.Response(500, text=boundary_body)
        ),
    )
    with pytest.raises(NanoBanana3ApiError) as boundary_exc:
        await boundary_adapter.generate_content(prompt="boundary")
    assert secret_tok not in str(boundary_exc.value)
    assert "ya29." not in str(boundary_exc.value)

    # Filter scrubs logger.error(..., exc_info=True) tracebacks & args.
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger=adapter_logger.name):
        try:
            raise RuntimeError(f"boom Bearer {secret_tok}")
        except RuntimeError:
            adapter_logger.error(
                "failed arg=%s", f"raw={secret_tok}", exc_info=True
            )
    assert secret_tok not in caplog.text
    assert caplog.records[-1].exc_text is not None
    assert secret_tok not in caplog.records[-1].exc_text
    assert "Bearer [REDACTED]" in caplog.records[-1].exc_text

    # Invalid JSON 200, 429 retry, HTTP transport error, and token failure.
    bad_json_adapter = NanoBanana3Adapter(
        project_id="my-proj",
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text=f"not-json {secret_tok}")
        ),
    )
    with pytest.raises(NanoBanana3ApiError) as json_exc:
        await bad_json_adapter.generate_content(prompt="bad json")
    assert json_exc.value.status_code == 502
    assert secret_tok not in str(json_exc.value)

    seen_429 = 0

    def retry_429_handler(req: httpx.Request) -> httpx.Response:
        nonlocal seen_429
        seen_429 += 1
        if seen_429 == 1:
            return httpx.Response(429, text="rate limit")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": _b64(b"ok-429"),
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    adapter_429 = NanoBanana3Adapter(
        project_id="my-proj",
        max_retries=1,
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(retry_429_handler),
    )
    with patch(
        "src.images.nano_banana_3_adapter.asyncio.sleep",
        new_callable=AsyncMock,
    ):
        res_429 = await adapter_429.generate_content(prompt="retry 429")
    assert seen_429 == 2
    assert res_429.images[0].data == b"ok-429"

    connect_adapter = NanoBanana3Adapter(
        project_id="my-proj",
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(
            lambda r: (_ for _ in ()).throw(
                httpx.ConnectError(f"conn Bearer {secret_tok}", request=r)
            )
        ),
    )
    with pytest.raises(NanoBanana3ApiError) as conn_exc:
        await connect_adapter.generate_content(prompt="conn err")
    assert conn_exc.value.status_code == 502
    assert secret_tok not in str(conn_exc.value)

    tok_fail_adapter = NanoBanana3Adapter(
        project_id="my-proj",
        token_provider=lambda: (_ for _ in ()).throw(
            RuntimeError(f"auth failed Bearer {secret_tok}")
        ),
    )
    with pytest.raises(NanoBanana3ApiError) as tok_exc:
        await tok_fail_adapter.generate_content(prompt="tok err")
    assert tok_exc.value.status_code == 401
    assert secret_tok not in str(tok_exc.value)

    # Empty/whitespace tokens fail with 401; NanoBanana3ApiError preserves status.
    for blank_tok in ("", "   "):
        blank_adapter = NanoBanana3Adapter(
            project_id="my-proj", token_provider=lambda t=blank_tok: t
        )
        with pytest.raises(NanoBanana3ApiError) as blank_exc:
            await blank_adapter.generate_content(prompt="blank tok")
        assert blank_exc.value.status_code == 401

    custom_err_adapter = NanoBanana3Adapter(
        project_id="my-proj",
        token_provider=lambda: (_ for _ in ()).throw(
            NanoBanana3ApiError(403, "explicit forbidden")
        ),
    )
    with pytest.raises(NanoBanana3ApiError) as forbidden_exc:
        await custom_err_adapter.generate_content(prompt="forbidden")
    assert forbidden_exc.value.status_code == 403
    assert "explicit forbidden" in forbidden_exc.value.message

    # Non-dict JSON 200 roots fail closed with scrubbed 502 error.
    for bad_root in ('["not-dict"]', "null", '"ok"', "123"):
        non_dict_adapter = NanoBanana3Adapter(
            project_id="my-proj",
            token_provider=lambda: secret_tok,
            transport=httpx.MockTransport(
                lambda r, body=bad_root: httpx.Response(200, text=body)
            ),
        )
        with pytest.raises(NanoBanana3ApiError) as root_exc:
            await non_dict_adapter.generate_content(prompt="non-dict root")
        assert root_exc.value.status_code == 502

    # Null promptFeedback / content sub-objects parse safely without AttributeError.
    with pytest.raises(NanoBanana3ApiError, match="returned no candidates"):
        parse_generate_response({"candidates": [], "promptFeedback": None})
    null_content_res = parse_generate_response(
        {"candidates": [{"content": None}]}
    )
    assert null_content_res.images == []

    # Fresh unregistered tokens, trailing period, LRU eviction, short tokens,
    # nested log containers, non-str record.msg, and exc_info=(None, None, None).
    unreg_ya_tok = ("ya" + "29.") + "fresh_unreg_abc"
    assert (
        scrub_auth_secrets(f"Failed with Bearer {unreg_ya_tok}.")
        == "Failed with Bearer [REDACTED]."
    )
    assert (
        scrub_auth_secrets('{"tok": "a$b+c=."}', "a$b+c=.")
        == '{"tok": "[REDACTED]"}'
    )
    register_redact_token("short7")
    assert scrub_auth_secrets("keep short7 here") == "keep short7 here"
    assert scrub_auth_secrets("keep short7", "short7") == "keep [REDACTED]"

    oldest_lru = "opaque-lru-evict-token-0000"
    keep_lru = "opaque-lru-keep-token-0001"
    register_redact_token(oldest_lru)
    register_redact_token(keep_lru)
    for idx in range(63):
        register_redact_token(f"opaque-lru-filler-tok-{idx:04d}")
    register_redact_token(keep_lru)
    register_redact_token("opaque-lru-final-token-9999")
    assert oldest_lru in scrub_auth_secrets(f"raw {oldest_lru}")
    assert scrub_auth_secrets(f"raw {keep_lru}") == "raw [REDACTED]"

    fresh_unreg = "fresh-unregistered-token-xyz987"
    caplog.clear()

    class _SecretMsg:
        def __str__(self) -> str:
            return f"Msg Bearer {fresh_unreg}."

    with caplog.at_level(logging.WARNING, logger=adapter_logger.name):
        adapter_logger.warning("Bearer %s", fresh_unreg)
        adapter_logger.warning("dict=%s", {"auth": f"Bearer {fresh_unreg}"})
        adapter_logger.warning("hdr=%(a)s", {"a": f"Bearer {fresh_unreg}"})
        adapter_logger.warning("list=%s", [f"Bearer {fresh_unreg}"])
        adapter_logger.warning(_SecretMsg())
        adapter_logger.warning("no exc", exc_info=(None, None, None))
        adapter_logger.error(
            "logged exc", exc_info=RuntimeError(f"Bearer {fresh_unreg}")
        )

    assert fresh_unreg not in caplog.text
    assert "NoneType: None" not in caplog.text
    assert caplog.records[-2].exc_text is None
    assert caplog.records[-1].exc_text is not None
    assert "Bearer [REDACTED]" in caplog.records[-1].exc_text
    assert caplog.records[-1].exc_info is None

    direct_rec = logging.LogRecord(
        adapter_logger.name,
        logging.ERROR,
        __file__,
        1,
        "direct exc",
        (),
        None,
    )
    direct_rec.exc_info = RuntimeError(f"Bearer {fresh_unreg}")  # type: ignore[assignment]
    assert _BearerRedactionFilter().filter(direct_rec) is True
    assert direct_rec.exc_text is not None
    assert fresh_unreg not in direct_rec.exc_text
    assert "Bearer [REDACTED]" in direct_rec.exc_text
    assert direct_rec.exc_info is None


@pytest.mark.anyio
async def test_adapter_timeout_retry_and_upscale_images() -> None:
    secret_tok = ("ya" + "29.") + "timeout-secret-xyz"
    timeout_calls = 0

    def timeout_then_ok(request: httpx.Request) -> httpx.Response:
        nonlocal timeout_calls
        timeout_calls += 1
        if timeout_calls == 1:
            raise httpx.ReadTimeout(
                f"timed out with Bearer {secret_tok}", request=request
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": _b64(b"up-4k"),
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    adapter = NanoBanana3Adapter(
        project_id="my-proj",
        max_retries=1,
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(timeout_then_ok),
    )
    with patch(
        "src.images.nano_banana_3_adapter.asyncio.sleep",
        new_callable=AsyncMock,
    ):
        upscaled = await adapter.upscale_images(
            [(b"small", "image/png")], target_resolution="4K"
        )
    assert timeout_calls == 2
    assert upscaled == [(b"up-4k", "image/png")]

    def always_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"Bearer {secret_tok} lost", request=request)

    fail_adapter = NanoBanana3Adapter(
        project_id="my-proj",
        max_retries=0,
        token_provider=lambda: secret_tok,
        transport=httpx.MockTransport(always_timeout),
    )
    with pytest.raises(NanoBanana3ApiError) as exc_info:
        await fail_adapter.generate_content(prompt="timeout")
    assert exc_info.value.status_code == 504
    assert secret_tok not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_dto_defaults_and_nb3_cross_field_validation() -> None:
    default_img = CreateImagenDto(workspace_id=1, prompt="Studio shot")
    assert (
        default_img.generation_model == GenerationModelEnum.GEMINI_NANO_BANANA_3
    )
    assert default_img.resolution == "1K"
    assert default_img.number_of_media == 1

    nb3 = GenerationModelEnum.GEMINI_NANO_BANANA_3

    # Remix mixed-case/whitespace model string normalizes to GEMINI_NANO_BANANA_3.
    remix_dto = CreateImagenDto(
        workspace_id=1,
        prompt="Remix",
        generation_model="  GEMINI-NANO-BANANA-3  ",
    )
    assert remix_dto.generation_model == nb3

    # AspectRatioEnum.OTHER is rejected on standard NB3 generation.
    with pytest.raises(ValidationError, match="Aspect ratio"):
        CreateImagenDto(
            workspace_id=1,
            prompt="No AR",
            generation_model=nb3,
            aspect_ratio=AspectRatioEnum.OTHER,
        )

    # 8K allows number_of_media=1 only; rejects >1.
    ok_8k = CreateImagenDto(
        workspace_id=1,
        prompt="8K poster",
        generation_model=nb3,
        resolution="8K",
    )
    assert ok_8k.resolution == "8K"
    with pytest.raises(ValidationError, match="only 1 image"):
        CreateImagenDto(
            workspace_id=1,
            prompt="8K poster",
            generation_model=nb3,
            resolution="8K",
            number_of_media=2,
        )

    # Reject TRANSPARENT + JPEG and unsupported XHIGH thinking level.
    with pytest.raises(ValidationError, match="incompatible with JPEG"):
        CreateImagenDto(
            workspace_id=1,
            prompt="Sticker",
            generation_model=nb3,
            background="TRANSPARENT",
            output_format="JPEG",
        )
    with pytest.raises(ValidationError):
        CreateImagenDto(
            workspace_id=1,
            prompt="Deep",
            generation_model=nb3,
            thinking_level="XHIGH",  # type: ignore[arg-type]
        )

    # NB3-only fields rejected on legacy and Flash Lite models, accepted on default NB3.
    with pytest.raises(ValidationError, match="gemini-nano-banana-3"):
        CreateImagenDto(
            workspace_id=1,
            prompt="Legacy",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_IMAGE_PREVIEW,
            background="TRANSPARENT",
        )
    with pytest.raises(ValidationError, match="gemini-nano-banana-3"):
        CreateImagenDto(
            workspace_id=1,
            prompt="Explicit Lite",
            generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
            background="TRANSPARENT",
        )
    default_transparent = CreateImagenDto(
        workspace_id=1,
        prompt="Default NB3",
        background="TRANSPARENT",
    )
    assert default_transparent.generation_model == nb3
    assert default_transparent.background == "TRANSPARENT"


def test_persist_nb3_outputs_sync_alpha_jpeg_and_text_fail_closed() -> None:
    buf_rgba = io.BytesIO()
    PILImage.new("RGBA", (16, 16), (10, 20, 30, 0)).save(buf_rgba, format="PNG")
    gcs = MagicMock()
    gcs.upload_bytes_to_gcs.side_effect = (
        lambda data, blob, mime: f"gs://test-bucket/{blob}"
    )

    with patch(
        "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
        return_value="gs://test-bucket/thumb.webp",
    ):
        uris, thumbs, alpha = _persist_nb3_outputs_sync(
            gcs,
            Nb3GenerateResult(
                images=[Nb3OutputImage(buf_rgba.getvalue(), "image/png")]
            ),
            "OPAQUE",
        )
    assert len(uris) == 1
    assert uris[0].endswith(".png")
    assert thumbs == ["gs://test-bucket/thumb.webp"]
    assert alpha is True

    buf_rgb = io.BytesIO()
    PILImage.new("RGB", (16, 16), (10, 20, 30)).save(buf_rgb, format="JPEG")
    with patch(
        "src.images.nb3_generation_handlers.generate_image_thumbnail_from_gcs",
        return_value=None,
    ):
        j_uris, j_thumbs, j_alpha = _persist_nb3_outputs_sync(
            gcs,
            Nb3GenerateResult(
                images=[Nb3OutputImage(buf_rgb.getvalue(), "image/jpeg")]
            ),
            None,
        )
    assert j_uris[0].endswith(".jpg")
    assert j_thumbs == j_uris
    assert j_alpha is False

    with pytest.raises(ValueError, match="Safety refusal"):
        _persist_nb3_outputs_sync(
            gcs,
            Nb3GenerateResult(images=[], text_parts=["Safety refusal"]),
            None,
        )
