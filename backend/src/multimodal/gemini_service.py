# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may
# obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Gemini Service for multimodal content generation."""

import asyncio
from dataclasses import dataclass
import json
import logging
import re
from enum import Enum
from typing import Any

from fastapi import Depends, HTTPException
from google.genai import Client, types
from pydantic import BaseModel, Field
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from src.brand_guidelines.dto.brand_guideline_search_dto import (
    BrandGuidelineSearchDto,
)
from src.brand_guidelines.inheritance import (
    resolve_effective_brand_guideline,
    resolve_effective_visual_assets,
)
from src.brand_guidelines.repository.brand_guideline_repository import (
    BrandGuidelineRepository,
)
from src.brand_guidelines.schema.brand_guideline_model import (
    BrandAssetRoleEnum,
    BrandGuidelineAssetModel,
    BrandGuidelineModel,
)
from src.common.base_dto import (
    BaseDto,
    GenerationModelEnum,
    normalize_retired_text_model,
)
from src.common.retry import is_transient_or_quota
from src.common.schema.media_item_model import JobStatusEnum
from src.config.config_service import config_service
from src.audios.dto.create_audio_dto import CreateAudioDto
from src.images.dto.create_imagen_dto import CreateImagenDto
from src.multimodal.dto.create_prompt_imagen_dto import CreatePromptImageDto
from src.multimodal.dto.create_prompt_video_dto import CreatePromptVideoDto
from src.multimodal.dto.gemini_prompt_enhancer_dto import (
    GenerateAudioMediaMetadataResponseDto,
    GenerateMediaMetadataResponseDto,
    MusicalProfileDto,
    PromptTargetEnum,
)
from src.multimodal.rewriters import (
    ITERATE_AUDIO_TEXT_PROMPT_TEMPLATE,
    RANDOM_AUDIO_PROMPT_TEMPLATE,
    RANDOM_IMAGE_PROMPT_TEMPLATE,
    RANDOM_VIDEO_PROMPT_TEMPLATE,
    REWRITE_AUDIO_TEXT_PROMPT_TEMPLATE,
    REWRITE_IMAGE_JSON_PROMPT_TEMPLATE,
    REWRITE_IMAGE_TEXT_PROMPT_TEMPLATE,
    REWRITE_VIDEO_JSON_PROMPT_TEMPLATE,
    REWRITE_VIDEO_TEXT_PROMPT_TEMPLATE,
)
from src.multimodal.schema.gemini_model_setup import GeminiModelSetup
from src.videos.dto.create_veo_dto import CreateVeoDto
from src.images.repository.media_item_repository import MediaRepository
from src.source_assets.repository.source_asset_repository import (
    SourceAssetRepository,
)
from src.multimodal.dto.multimodal_generation_request_dto import (
    MultimodalGenerationRequestDto,
)
from src.users.user_model import UserModel
from src.workspaces.generation_workspace import ensure_can_reference_inputs

logger = logging.getLogger(__name__)

GEMINI_I2I_TEXT_PRESERVATION_HEADER = "**Text & Label Fidelity:**"
GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE = (
    f"{GEMINI_I2I_TEXT_PRESERVATION_HEADER} Reproduce every visible word, "
    "brand name, logo, number, and packaging label from the reference "
    "image(s) verbatim, matching exact spelling, casing, punctuation, font "
    "style, and placement. Do not invent, paraphrase, substitute, distort, "
    "or misspell characters, and do not add extra text unless the user "
    "explicitly asks to edit, replace, or add specific text."
)


class ResponseMimeTypeEnum(str, Enum):
    JSON = "application/json"
    TEXT = "text/plain"


_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_MAX_PROMPT_PALETTE_COLORS = 10
_MAX_EXTRACTED_PALETTE_COLORS = 32
_MAX_BRAND_DONTS = 30
_MAX_BRAND_DONT_CHARS = 120
_MAX_MEDIUM_GUIDANCE_CHARS = 2500
_LEGACY_FALLBACK_DIRECT_CHARS = 1500
_LEGACY_FALLBACK_REWRITE_CHARS = 3000
_MERGED_NEGATIVE_PROMPT_MAX_CHARS = 1000


@dataclass(frozen=True)
class BrandPromptContext:
    """Structured prompt and negative prompt context derived from a brand kit."""

    prompt: str
    negative_prompt: str


class ExtractedBrandPayload(BaseDto):
    """Dedicated Gemini response schema for structured brand PDF extraction."""

    color_palette: list[str] = Field(default_factory=list)
    tone_of_voice_summary: str | None = None
    visual_style_summary: str | None = None
    brand_donts: list[str] = Field(default_factory=list)
    image_guidance: str | None = None
    video_guidance: str | None = None
    audio_guidance: str | None = None
    copy_guidance: str | None = None


def _sanitize_extracted_colors(
    colors: Any, *, max_items: int = _MAX_EXTRACTED_PALETTE_COLORS
) -> list[str]:
    if not isinstance(colors, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in colors:
        if not isinstance(raw, str):
            continue
        cleaned = raw.replace("\x00", "").strip()
        if not cleaned or not _HEX_COLOR_RE.match(cleaned):
            continue
        if len(cleaned) == 4:
            cleaned = f"#{cleaned[1]*2}{cleaned[2]*2}{cleaned[3]*2}"
        upper = cleaned.upper()
        if upper not in seen:
            seen.add(upper)
            normalized.append(upper)
            if len(normalized) >= max_items:
                break
    return normalized


def _sanitize_extracted_donts(
    items: Any, *, max_items: int = _MAX_BRAND_DONTS
) -> list[str]:
    if not isinstance(items, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        cleaned = " ".join(raw.replace("\x00", "").split())
        if not cleaned:
            continue
        if len(cleaned) > _MAX_BRAND_DONT_CHARS:
            cleaned = _trim_text_cleanly(cleaned, _MAX_BRAND_DONT_CHARS)
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            normalized.append(cleaned)
            if len(normalized) >= max_items:
                break
    return normalized


def _clean_optional_str(
    value: Any, *, max_chars: int | None = None
) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.replace("\x00", "").strip()
    if not cleaned:
        return None
    if max_chars is not None and len(cleaned) > max_chars:
        return _trim_text_cleanly(cleaned, max_chars)
    return cleaned


def _trim_text_cleanly(text: str, max_chars: int) -> str:
    """Trims text to at most max_chars on a clean sentence or word boundary."""
    stripped = text.strip()
    if len(stripped) <= max_chars:
        return stripped
    if max_chars <= 3:
        return stripped[:max_chars]
    budget = max_chars - 3
    window = stripped[:budget]
    # Prefer ending on a sentence boundary within the last 35% of the window.
    min_sentence_idx = int(budget * 0.65)
    for sep in (". ", "! ", "? ", "\n"):
        idx = window.rfind(sep)
        if idx >= min_sentence_idx:
            end = idx + (1 if sep != "\n" else 0)
            return window[:end].rstrip() + "..."
    space_idx = window.rfind(" ")
    if space_idx > 0:
        return window[:space_idx].rstrip(" ,;:-") + "..."
    return window.rstrip() + "..."


def _merge_negative_prompt(
    user_negative: str | None,
    brand_donts: list[str],
    *,
    max_chars: int = _MERGED_NEGATIVE_PROMPT_MAX_CHARS,
) -> str:
    """Merges user negative_prompt (preserved first) with deduplicated brand_donts."""
    base = (
        (user_negative or "").strip() if isinstance(user_negative, str) else ""
    )
    if not brand_donts:
        return base

    seen: set[str] = set()
    if base:
        for part in base.split(","):
            token = " ".join(part.split()).lower()
            if token:
                seen.add(token)

    additions: list[str] = []
    current_len = len(base)
    for item in brand_donts:
        cleaned = " ".join(item.split())
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        sep_len = 2 if (current_len > 0 or additions) else 0
        if current_len + sep_len + len(cleaned) > max_chars:
            if not base and not additions:
                # Never return empty when a single brand_dont exceeds max_chars.
                additions.append(_trim_text_cleanly(cleaned, max_chars))
            break
        seen.add(key)
        additions.append(cleaned)
        current_len += sep_len + len(cleaned)

    if not additions:
        return base
    if base:
        return f"{base}, {', '.join(additions)}"
    return ", ".join(additions)


class GeminiService:
    """A dedicated service for interactions with Google's Gemini models.
    Handles client initialization, prompt rewriting, and error handling.
    """

    def __init__(
        self,
        brand_guideline_repo: BrandGuidelineRepository = Depends(),
        media_item_repo: MediaRepository = Depends(),
        source_asset_repo: SourceAssetRepository = Depends(),
    ):
        """Initializes the Gemini client and configuration."""
        self.client: Client = GeminiModelSetup.init()
        self.cfg = config_service
        self.rewriter_model = self.cfg.GEMINI_MODEL_ID
        self.audio_rewriter_model = self.cfg.GEMINI_AUDIO_REWRITER_MODEL_ID
        self.brand_guideline_repo = brand_guideline_repo
        self.media_item_repo = media_item_repo
        self.source_asset_repo = source_asset_repo

    @classmethod
    def create_stateless(cls) -> "GeminiService":
        """Instantiates GeminiService without opening DB sessions for stateless routes."""
        return cls(
            brand_guideline_repo=None,  # type: ignore[arg-type]
            media_item_repo=None,  # type: ignore[arg-type]
            source_asset_repo=None,  # type: ignore[arg-type]
        )

    def _get_response_schema(self, target: PromptTargetEnum) -> type[BaseModel]:
        """Dynamically gets the Pydantic schema based on the target type."""
        if target is PromptTargetEnum.IMAGE:
            return CreatePromptImageDto
        if target is PromptTargetEnum.VIDEO:
            return CreatePromptVideoDto
        raise ValueError(f"No response schema defined for target: {target}")

    @retry(
        wait=wait_exponential(multiplier=1, min=2, max=10),
        stop=stop_after_attempt(3),
        # Only quota / 503 / network errors (Q10); never safety or 4xx.
        retry=retry_if_exception(is_transient_or_quota),
        reraise=True,
    )
    def generate_structured_prompt(
        self,
        original_prompt: str,
        target_type: PromptTargetEnum,
        prompt_template: str,
        response_mime_type: ResponseMimeTypeEnum = ResponseMimeTypeEnum.JSON,
        response_schema: type[BaseModel] | None = None,
        extra_parts: list[types.Part] | None = None,
    ) -> str:
        """Rewrites a user prompt using Gemini into a structured JSON format.

        Args:
            original_prompt: The initial, unstructured prompt from the user.
            target_type: The target output type (IMAGE or VIDEO).
            prompt_template: The instruction template for the Gemini model.

        Returns:
            A dictionary parsed from Gemini's JSON response.

        """
        full_prompt = f"{prompt_template} {original_prompt}"
        contents: Any = (
            [*extra_parts, full_prompt] if extra_parts else full_prompt
        )
        mime_val = response_mime_type.value
        if mime_val not in (
            ResponseMimeTypeEnum.JSON.value,
            ResponseMimeTypeEnum.TEXT.value,
        ):
            return ""
        try:
            schema = (
                response_schema or self._get_response_schema(target_type)
                if mime_val == ResponseMimeTypeEnum.JSON.value
                else None
            )
            target_model = normalize_retired_text_model(
                self.audio_rewriter_model
                if target_type == PromptTargetEnum.AUDIO
                else self.rewriter_model
            )
            response = self.client.models.generate_content(
                model=target_model,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type=mime_val,
                    response_schema=schema,
                ),
            )
            return response.text or ""
        except Exception as e:
            logger.error(
                "Failed to generate structured prompt for '%s': %s",
                original_prompt,
                e,
            )
            raise

    def generate_random_or_rewrite_prompt(
        self,
        target_type: PromptTargetEnum,
        original_prompt: str = "",
    ) -> str:
        """Generates a completely new, random, and creative text prompt."""
        try:
            templates = (
                {
                    PromptTargetEnum.IMAGE: REWRITE_IMAGE_TEXT_PROMPT_TEMPLATE,
                    PromptTargetEnum.AUDIO: REWRITE_AUDIO_TEXT_PROMPT_TEMPLATE,
                }
                if original_prompt
                else {
                    PromptTargetEnum.IMAGE: RANDOM_IMAGE_PROMPT_TEMPLATE,
                    PromptTargetEnum.AUDIO: RANDOM_AUDIO_PROMPT_TEMPLATE,
                }
            )
            default_tpl = (
                REWRITE_VIDEO_TEXT_PROMPT_TEMPLATE
                if original_prompt
                else RANDOM_VIDEO_PROMPT_TEMPLATE
            )
            return self.generate_structured_prompt(
                original_prompt=original_prompt,
                target_type=target_type,
                prompt_template=templates.get(target_type, default_tpl),
                response_mime_type=ResponseMimeTypeEnum.TEXT,
            )
        except Exception as e:
            logger.error("Failed to generate random prompt: %s", e)
            raise

    def _convert_dto_to_string(self, dto: BaseModel) -> str:
        """Private helper to convert DTO into a string for prompting.

        This consolidates the repetitive logic from the original file.
        """
        # Use model_dump_json and reload it to ensure all values, especially
        # enums, are converted to primitive string/number/etc. values
        # instead of their Python object representation.
        json_string = dto.model_dump_json(exclude_unset=True)
        fields = json.loads(json_string)

        # Ensure style parameters are included as empty strings if not provided
        for param in ["style", "color_and_tone", "lighting", "composition"]:
            if param not in fields:
                fields[param] = ""

        # The main 'prompt' field is the base, others are attributes
        prompt_base = fields.pop("prompt", "")

        attributes = [prompt_base]
        for key, value in fields.items():
            if value:  # Ensure value is not None or empty
                formatted_key = key.replace("_", " ").title()
                if key == "aspect_ratio":
                    ratio_labels = {
                        "9:16": "9:16 (Portrait / Vertical format)",
                        "16:9": "16:9 (Landscape / Widescreen format)",
                    }
                    formatted_value = ratio_labels.get(value, str(value))
                else:
                    formatted_value = str(value)
                attributes.append(f"- {formatted_key}: {formatted_value}")
        return "\n".join(filter(None, attributes))

    _AUDIO_ITERATION_MODEL_HINTS = {
        GenerationModelEnum.LYRIA_002: (
            "Target model constraint: Lyria 2 (instrumental only — write a "
            "cohesive ~30-second instrumental prose prompt; do NOT include "
            "vocals, a Lyrics: block, or [m:ss - m:ss] section brackets; "
            "translate any vocal melody from the reference audio into an "
            "expressive lead instrument)."
        ),
        GenerationModelEnum.LYRIA_3_CLIP_PREVIEW: (
            "Target model format: Lyria 3 Clip (~30-second clip — anchor "
            "the [m:ss - m:ss] section timeline within 0:00 to 0:30)."
        ),
        GenerationModelEnum.LYRIA_3_PRO_PREVIEW: (
            "Target model format: Lyria 3 Pro (full-length structured "
            "track up to ~3:00 — explicit [m:ss - m:ss] section timestamps "
            "control exact section timing and total song duration; "
            "preserve the reference track's total duration unless the user "
            "asks to extend, shorten, or add sections)."
        ),
    }

    @staticmethod
    def _format_audio_iteration_prompt(
        dto: CreateImagenDto | CreateVeoDto | CreateAudioDto,
        reference_audio_context: dict[str, Any],
    ) -> str:
        """Builds the structured user/context payload for iterative audio progression."""
        sections: list[str] = []
        hint = GeminiService._AUDIO_ITERATION_MODEL_HINTS.get(
            getattr(dto, "model", None)
        )
        if hint:
            sections.append(hint)

        prior_prompt = (
            reference_audio_context.get("prior_prompt") or ""
        ).strip()
        if prior_prompt:
            sections.append(f"Reference track prior prompt: {prior_prompt}")

        raw_steps = reference_audio_context.get("iteration_steps")
        if isinstance(raw_steps, list):
            clean_steps = [
                s.strip() for s in raw_steps if isinstance(s, str) and s.strip()
            ]
            if clean_steps:
                numbered = "\n".join(
                    f"{i}. {step}" for i, step in enumerate(clean_steps, 1)
                )
                sections.append(
                    "Cumulative iteration history (chronological user requests "
                    f"leading to the reference track):\n{numbered}"
                )

        musical_profile = reference_audio_context.get("musical_profile")
        structure = reference_audio_context.get("structure")
        for label, payload in (
            (
                "Reference track acoustic / musical profile (BPM, key, "
                "harmony, instrumentation)",
                musical_profile,
            ),
            ("Reference track structure and metadata", structure),
        ):
            if payload:
                serialized = (
                    json.dumps(payload, ensure_ascii=False)
                    if isinstance(payload, (dict, list))
                    else str(payload)
                )
                sections.append(f"{label}: {serialized}")

        lyrics = (reference_audio_context.get("lyrics") or "").strip()
        raw_text = (reference_audio_context.get("raw_text") or "").strip()
        if lyrics:
            sections.append(f"Reference track lyrics:\n{lyrics}")
        elif raw_text and not structure and not musical_profile:
            sections.append(f"Reference track notes:\n{raw_text}")

        sections.append(
            "User's iterative progression / modification instructions:\n"
            f"{dto.prompt}"
        )
        negative = (getattr(dto, "negative_prompt", None) or "").strip()
        if negative:
            sections.append(f"Elements to avoid: {negative}")
        return "\n\n".join(sections)

    @staticmethod
    def _is_gemini_i2i(
        dto: CreateImagenDto | CreateVeoDto | CreateAudioDto,
    ) -> bool:
        return bool(
            isinstance(dto, CreateImagenDto)
            and dto.generation_model.is_gemini_image_model
            and (dto.source_asset_ids or dto.source_media_items)
        )

    async def enhance_prompt_from_dto(
        self,
        dto: CreateImagenDto | CreateVeoDto | CreateAudioDto,
        target_type: PromptTargetEnum,
        response_mime_type: ResponseMimeTypeEnum = ResponseMimeTypeEnum.JSON,
        extra_parts: list[types.Part] | None = None,
        reference_audio_context: dict[str, Any] | None = None,
        brand_ctx: BrandPromptContext | None = None,
    ) -> str:
        """Enhances a partially filled DTO by converting it to a string.

        Then, asks Gemini to generate a complete, structured prompt.
        This single method replaces the four repetitive `rewrite_for_*` methods.

        Args:
            dto: The input DTO, which can be for an image, video, or audio.
            target_type: The target output type (IMAGE, VIDEO, or AUDIO).

        Returns:
            A dictionary or text prompt string from Gemini.

        """
        if target_type == PromptTargetEnum.AUDIO:
            if brand_ctx is None and getattr(
                dto, "use_brand_guidelines", False
            ):
                brand_ctx = await self.apply_brand_guidelines(
                    dto,
                    target_type=PromptTargetEnum.AUDIO,
                    for_rewrite=True,
                )

            raw_negative = (getattr(dto, "negative_prompt", None) or "").strip()
            effective_negative = (
                brand_ctx.negative_prompt
                if brand_ctx is not None
                else raw_negative
            )
            if reference_audio_context is not None:
                iter_dto = (
                    dto.model_copy(
                        update={"negative_prompt": effective_negative or None}
                    )
                    if brand_ctx is not None
                    and effective_negative != raw_negative
                    else dto
                )
                prompt_text = self._format_audio_iteration_prompt(
                    iter_dto, reference_audio_context
                )
                if brand_ctx is not None and brand_ctx.prompt != dto.prompt:
                    prompt_text = (
                        brand_ctx.prompt.removesuffix(dto.prompt) + prompt_text
                    )
                prompt_template = ITERATE_AUDIO_TEXT_PROMPT_TEMPLATE
            else:
                prompt_text = (
                    brand_ctx.prompt if brand_ctx is not None else dto.prompt
                )
                if effective_negative:
                    prompt_text = f"{prompt_text}\nElements to avoid: {effective_negative}"
                prompt_template = REWRITE_AUDIO_TEXT_PROMPT_TEMPLATE
            return await asyncio.to_thread(
                self.generate_structured_prompt,
                original_prompt=prompt_text,
                target_type=PromptTargetEnum.AUDIO,
                prompt_template=prompt_template,
                response_mime_type=ResponseMimeTypeEnum.TEXT,
                extra_parts=extra_parts,
            )

        if target_type not in [PromptTargetEnum.IMAGE, PromptTargetEnum.VIDEO]:
            raise ValueError(
                "Invalid target_type. Must be IMAGE, VIDEO, or AUDIO."
            )

        if not isinstance(dto, (CreateImagenDto, CreateVeoDto)):
            return dto.prompt

        # --- Prompt Enhancement for Gemini Image-to-Image ---
        # This logic is placed here to ensure that any call to enhance a prompt
        # for Gemini Flash i2i will automatically include these critical
        # instructions, making the behavior consistent across the application.
        is_gemini_i2i = self._is_gemini_i2i(dto)

        if is_gemini_i2i:
            if dto.use_brand_guidelines and getattr(
                dto, "apply_brand_style_on_edit", False
            ):
                brand_ctx = await self.apply_brand_guidelines(
                    dto,
                    target_type=PromptTargetEnum.IMAGE,
                    for_rewrite=False,
                )
                if brand_ctx.prompt != dto.prompt:
                    dto.prompt = brand_ctx.prompt
                    return dto.prompt

            dto.prompt = (
                "**Objective:** Perform a targeted edit on the source image "
                "based on the user's request.\n"
                "**Guiding Principle:** Your primary goal is to follow the "
                "user's instructions precisely. Preserve all aspects of the "
                "original image (subject identity, embedded text, product "
                "labels, logos, background, lighting, composition) unless the "
                "user's request explicitly requires a change.\n"
                f"{GEMINI_I2I_TEXT_PRESERVATION_GUIDANCE}\n\n"
                "**Execution Flow:** Analyze the user's request and match it "
                "to one of the following scenarios. If no scenario fits "
                "perfectly, use the 'General Instruction' as a fallback.\n\n"
                "--- Scenarios ---\n\n"
                "**1. Garment/Accessory Edit** (e.g., 'change the shirt to "
                "blue', 'add sunglasses')\n"
                "   - **Action:** Isolate and modify only the specified "
                "clothing or accessory item.\n"
                "   - **Constraint:** You **MUST NOT** change the subject's "
                "identity, face, pose, or the background.\n\n"
                "**2. Background Replacement** (e.g., 'change the background "
                "to a beach', 'put them in Paris')\n"
                "   - **Action:** Replace the entire background with the new "
                "scene described.\n"
                "   - **Constraint:** You **MUST** preserve the foreground "
                "subject's identity, pose, clothing, and any product "
                "packaging, logos, and label text verbatim. Adjust lighting on "
                "the subject only as needed to blend them realistically into "
                "the new background.\n\n"
                "**3. Pose Adjustment** (e.g., 'make them wave', 'change "
                "the pose to sitting')\n"
                "   - **Action:** Adjust the subject's body to the new "
                "pose.\n"
                "   - **Constraint:** You **MUST** preserve the subject's "
                "identity, clothing, and the background environment.\n\n"
                "**4. Outpainting / Zoom Out** (e.g., 'zoom out', 'show "
                "more of the scene', 'make it a wide-angle shot')\n"
                "   - **Action:** Extend the image outwards by generating "
                "new content that seamlessly matches the existing style "
                "(outpainting).\n"
                "   - **Default:** If the user just says 'zoom out', "
                "interpret it as 'zoom out by at least 2x'. If they specify "
                "a different amount, follow their instruction.\n\n"
                "**5. General Instruction (Fallback):**\n"
                "   - **Action:** If the request does not fit the scenarios "
                "above, follow the user's instructions as literally as "
                "possible.\n"
                "   - **Constraint:** Make the minimum necessary changes to "
                "fulfill the request, preserving as much of the original "
                "image as you can.\n\n"
                "--- End of Scenarios ---\n\n"
                f"**User's Request:** {dto.prompt}"
            )

            # For Gemini image-to-image, we do NOT want to rewrite the prompt
            # into a complex JSON structure. The detailed instructions above
            # are designed to be sent directly to the model to ensure it makes
            # minimal, targeted changes. Bypassing the structured prompt
            # generation prevents the model from deforming or completely
            # changing the original image.
            # We also set the response mime type to TEXT to reflect this.
            return dto.prompt

        # --- Prepend Brand Guidelines & merge negative guardrails if available ---
        brand_ctx = await self.apply_brand_guidelines(
            dto, target_type=target_type, for_rewrite=True
        )
        dto.prompt = brand_ctx.prompt
        if brand_ctx.negative_prompt != (
            getattr(dto, "negative_prompt", "") or ""
        ):
            dto.negative_prompt = brand_ctx.negative_prompt

        prompt_template = (
            REWRITE_IMAGE_JSON_PROMPT_TEMPLATE
            if target_type == PromptTargetEnum.IMAGE
            else REWRITE_VIDEO_JSON_PROMPT_TEMPLATE
        )
        prompt_string = self._convert_dto_to_string(dto)

        return await asyncio.to_thread(
            self.generate_structured_prompt,
            original_prompt=prompt_string,
            target_type=target_type,
            prompt_template=prompt_template,
            response_mime_type=response_mime_type,
        )

    @staticmethod
    async def resolve_brand_guideline_for_workspace(
        brand_guideline_repo: BrandGuidelineRepository,
        workspace_id: int | None,
        guideline_id: int | None = None,
    ) -> BrandGuidelineModel | None:
        """Resolves an explicit or default COMPLETED brand guideline in a workspace.

        When the resolved guideline is a sub-guideline (``parent_guideline_id`` set),
        live parent-child inheritance is resolved transparently so every generation
        modality receives the merged effective rules.
        """
        if not workspace_id:
            return None

        resolved: BrandGuidelineModel | None = None
        if guideline_id is not None:
            candidate = await brand_guideline_repo.get_by_id(guideline_id)
            if candidate is not None:
                status_val = (
                    candidate.status.value
                    if isinstance(candidate.status, JobStatusEnum)
                    else str(candidate.status)
                )
                if (
                    candidate.workspace_id == workspace_id
                    and status_val
                    not in (
                        JobStatusEnum.PROCESSING.value,
                        JobStatusEnum.FAILED.value,
                    )
                ):
                    resolved = candidate
        else:
            search_dto = BrandGuidelineSearchDto(
                workspace_id=workspace_id,
                limit=1,
                status=JobStatusEnum.COMPLETED,
            )
            guideline_response = await brand_guideline_repo.query(
                search_dto,
                workspace_id=workspace_id,
            )
            if guideline_response and guideline_response.data:
                resolved = guideline_response.data[0]

        if resolved is None:
            logger.info(
                "No brand guidelines found for workspace '%s' (guideline_id=%s).",
                workspace_id,
                guideline_id,
            )
            return None

        parent_id = getattr(resolved, "parent_guideline_id", None)
        if isinstance(parent_id, int):
            parent = await brand_guideline_repo.get_by_id(parent_id)
            if isinstance(parent, BrandGuidelineModel):
                parent_status = (
                    parent.status.value
                    if isinstance(parent.status, JobStatusEnum)
                    else str(parent.status)
                )
                if (
                    parent.workspace_id == workspace_id
                    and parent_status
                    not in (
                        JobStatusEnum.PROCESSING.value,
                        JobStatusEnum.FAILED.value,
                    )
                ):
                    return resolve_effective_brand_guideline(resolved, parent)

        return resolved

    @staticmethod
    async def resolve_brand_visual_assets_for_workspace(
        brand_guideline_repo: BrandGuidelineRepository,
        workspace_id: int | None,
        guideline_id: int | None = None,
        *,
        brand_asset_ids: list[int] | None = None,
        max_assets: int | None = None,
    ) -> list[BrandGuidelineAssetModel]:
        """Resolves effective visual assets for an explicit or default brand kit."""
        if not workspace_id or (max_assets is not None and max_assets <= 0):
            return []

        resolved: BrandGuidelineModel | None = None
        if guideline_id is not None:
            candidate = await brand_guideline_repo.get_by_id(guideline_id)
            if candidate is not None:
                status_val = (
                    candidate.status.value
                    if isinstance(candidate.status, JobStatusEnum)
                    else str(candidate.status)
                )
                if (
                    candidate.workspace_id == workspace_id
                    and status_val
                    not in (
                        JobStatusEnum.PROCESSING.value,
                        JobStatusEnum.FAILED.value,
                    )
                ):
                    resolved = candidate
        else:
            search_dto = BrandGuidelineSearchDto(
                workspace_id=workspace_id,
                limit=1,
                status=JobStatusEnum.COMPLETED,
            )
            guideline_response = await brand_guideline_repo.query(
                search_dto,
                workspace_id=workspace_id,
            )
            if guideline_response and guideline_response.data:
                resolved = guideline_response.data[0]

        if resolved is None or resolved.id is None:
            return []

        parent_id = getattr(resolved, "parent_guideline_id", None)
        ids_to_load = [resolved.id]
        if isinstance(parent_id, int) and not isinstance(parent_id, bool):
            ids_to_load.append(parent_id)

        assets_map = await brand_guideline_repo.list_assets_for_guidelines(
            ids_to_load
        )
        if not isinstance(assets_map, dict):
            return []

        own_assets = list(assets_map.get(resolved.id, []))
        if isinstance(parent_id, int) and not isinstance(parent_id, bool):
            parent_assets = list(assets_map.get(parent_id, []))
            effective_pairs, _ = resolve_effective_visual_assets(
                own_assets,
                parent_assets,
                (resolved.inheritance_modes or {}).get("visual_assets"),
            )
            effective_assets = [asset for asset, _ in effective_pairs]
        else:
            effective_assets = sorted(
                own_assets,
                key=lambda a: (
                    0 if a.is_primary_logo else 1,
                    0 if a.is_pinned else 1,
                ),
            )

        if brand_asset_ids is not None:
            by_id = {int(a.id): a for a in effective_assets if a.id is not None}
            selected = [by_id[aid] for aid in brand_asset_ids if aid in by_id]
        else:
            selected = effective_assets

        if max_assets is not None:
            return selected[:max_assets]
        return selected

    @staticmethod
    def build_brand_assets_prompt_note(
        assets: list[BrandGuidelineAssetModel],
    ) -> str:
        """Builds a concise prompt note describing attached brand reference images."""
        if not assets:
            return ""
        role_labels = {
            BrandAssetRoleEnum.LOGO: "brand logo",
            BrandAssetRoleEnum.PRODUCT: "brand product",
            BrandAssetRoleEnum.STYLE_REFERENCE: "brand style reference",
        }
        parts: list[str] = []
        for asset in assets:
            role_enum = (
                asset.role
                if isinstance(asset.role, BrandAssetRoleEnum)
                else BrandAssetRoleEnum(str(asset.role))
            )
            label = (
                "primary brand logo"
                if asset.is_primary_logo
                else role_labels.get(role_enum, "brand reference")
            )
            note_suffix = (
                f" ({asset.notes.strip()[:120]})"
                if isinstance(asset.notes, str) and asset.notes.strip()
                else ""
            )
            parts.append(f"{label}: {asset.original_filename}{note_suffix}")
        return (
            "Attached official brand visual references — "
            + "; ".join(parts)
            + ". Incorporate logo/product details faithfully where relevant "
            "and align visual styling with the brand references."
        )

    async def _resolve_brand_guideline(
        self,
        dto: CreateImagenDto | CreateVeoDto | CreateAudioDto,
    ) -> BrandGuidelineModel | None:
        guideline_workspace_id = (
            dto.context_workspace_id
            if isinstance(dto, (CreateImagenDto, CreateVeoDto, CreateAudioDto))
            and dto.context_workspace_id
            else dto.workspace_id
        )
        explicit_id = getattr(dto, "brand_guideline_id", None)
        return await self.resolve_brand_guideline_for_workspace(
            self.brand_guideline_repo,
            guideline_workspace_id,
            explicit_id,
        )

    @staticmethod
    def _build_brand_guidance_block(
        guideline: BrandGuidelineModel,
        *,
        field_name: str,
        field_label: str,
        tone_label: str,
        avoid_label: str,
        header: str,
    ) -> str | None:
        primary = _clean_optional_str(getattr(guideline, field_name, None))
        tone = _clean_optional_str(
            getattr(guideline, "tone_of_voice_summary", None)
        )
        donts = _sanitize_extracted_donts(
            getattr(guideline, "brand_donts", None)
        )

        body_parts: list[str] = []
        if primary:
            body_parts.append(f"{field_label} {primary}")
        elif tone:
            body_parts.append(
                f"{tone_label} "
                f"{_trim_text_cleanly(tone, _LEGACY_FALLBACK_DIRECT_CHARS)}"
            )
        if donts:
            body_parts.append(f"{avoid_label} {', '.join(donts)}")

        return "\n".join([header, *body_parts]) if body_parts else None

    @classmethod
    def build_copy_system_instruction(
        cls,
        guideline: BrandGuidelineModel,
    ) -> str | None:
        """Builds a system instruction for workflow text/copy generation."""
        return cls._build_brand_guidance_block(
            guideline,
            field_name="copy_guidance",
            field_label="**Copy Guidelines:**",
            tone_label="**Tone of Voice:**",
            avoid_label="**Avoid:**",
            header="Follow these brand copywriting guidelines strictly when writing:",
        )

    @classmethod
    def build_tts_brand_direction(
        cls,
        guideline: BrandGuidelineModel,
    ) -> str | None:
        """Builds a concise vocal delivery direction for Gemini TTS (never spoken aloud)."""
        return cls._build_brand_guidance_block(
            guideline,
            field_name="audio_guidance",
            field_label="Sonic & Vocal Style:",
            tone_label="Tone of Voice:",
            avoid_label="Avoid:",
            header="Deliver the spoken performance following these brand voice guidelines:",
        )

    async def resolve_tts_brand_direction(
        self,
        dto: CreateAudioDto,
    ) -> str | None:
        """Resolves vocal delivery direction for a Gemini TTS request DTO."""
        if not getattr(dto, "use_brand_guidelines", False):
            return None
        guideline = await self._resolve_brand_guideline(dto)
        if guideline is None:
            return None
        return self.build_tts_brand_direction(guideline)

    @staticmethod
    def build_brand_prompt_context(
        dto: CreateImagenDto | CreateVeoDto | CreateAudioDto,
        guideline: BrandGuidelineModel,
        *,
        target_type: PromptTargetEnum | None = None,
        for_rewrite: bool = False,
        is_edit_style: bool = False,
    ) -> BrandPromptContext:
        """Composes a medium-aware prompt prefix and merged negative_prompt."""
        if target_type is not None:
            resolved_target = target_type
        elif isinstance(dto, CreateAudioDto):
            resolved_target = PromptTargetEnum.AUDIO
        elif isinstance(dto, CreateVeoDto):
            resolved_target = PromptTargetEnum.VIDEO
        else:
            resolved_target = PromptTargetEnum.IMAGE
        fallback_cap = (
            _LEGACY_FALLBACK_REWRITE_CHARS
            if for_rewrite
            else _LEGACY_FALLBACK_DIRECT_CHARS
        )

        image_guidance = _clean_optional_str(
            getattr(guideline, "image_guidance", None)
        )
        video_guidance = _clean_optional_str(
            getattr(guideline, "video_guidance", None)
        )
        audio_guidance = _clean_optional_str(
            getattr(guideline, "audio_guidance", None)
        )
        visual = _clean_optional_str(
            getattr(guideline, "visual_style_summary", None)
        )
        tone = _clean_optional_str(
            getattr(guideline, "tone_of_voice_summary", None)
        )
        colors = _sanitize_extracted_colors(
            getattr(guideline, "color_palette", None),
            max_items=_MAX_PROMPT_PALETTE_COLORS,
        )
        donts = _sanitize_extracted_donts(
            getattr(guideline, "brand_donts", None)
        )

        user_negative = getattr(dto, "negative_prompt", "") or ""
        merged_negative = _merge_negative_prompt(user_negative, donts)

        body_parts: list[str] = []
        if resolved_target == PromptTargetEnum.AUDIO:
            if audio_guidance:
                body_parts.append(f"**Audio & Sonic Style:** {audio_guidance}")
            elif tone:
                body_parts.append(
                    f"**Tone of Voice:** {_trim_text_cleanly(tone, fallback_cap)}"
                )
        elif resolved_target == PromptTargetEnum.IMAGE:
            if image_guidance:
                body_parts.append(f"**Image Style:** {image_guidance}")
            elif visual:
                body_parts.append(
                    f"**Visual Style:** {_trim_text_cleanly(visual, fallback_cap)}"
                )
            elif tone:
                body_parts.append(
                    f"**Tone of Voice:** {_trim_text_cleanly(tone, fallback_cap)}"
                )
        else:
            if video_guidance:
                body_parts.append(f"**Video Style:** {video_guidance}")
            else:
                if visual:
                    body_parts.append(
                        f"**Visual Style:** {_trim_text_cleanly(visual, fallback_cap)}"
                    )
                if tone:
                    body_parts.append(
                        f"**Tone of Voice:** {_trim_text_cleanly(tone, fallback_cap)}"
                    )

        if colors and resolved_target != PromptTargetEnum.AUDIO:
            body_parts.append(f"**Brand Colors:** {', '.join(colors)}")

        gen_model = getattr(dto, "generation_model", None)
        needs_positive_avoid = bool(
            donts
            and (
                for_rewrite
                or is_edit_style
                or bool(getattr(gen_model, "is_gemini_image_model", False))
                or bool(getattr(gen_model, "is_gemini_omni_model", False))
            )
        )
        if needs_positive_avoid:
            body_parts.append(f"**Avoid:** {', '.join(donts)}")

        if not body_parts:
            return BrandPromptContext(
                prompt=dto.prompt,
                negative_prompt=merged_negative,
            )

        if is_edit_style:
            header = (
                "Preserve the exact subject and identity from the reference "
                "image(s). Align lighting, backdrop, atmosphere, and color "
                "grading to these brand guidelines:"
            )
        elif for_rewrite:
            header = (
                "Based on the following brand guidelines, "
                "enhance the user's prompt."
            )
        else:
            header = "Follow these brand guidelines when generating:"

        prefix_parts = [header, *body_parts, "\n---"]
        brand_guideline_prefix = "\n".join(prefix_parts) + "\n\n"
        return BrandPromptContext(
            prompt=brand_guideline_prefix + dto.prompt,
            negative_prompt=merged_negative,
        )

    async def apply_brand_guidelines(
        self,
        dto: CreateImagenDto | CreateVeoDto | CreateAudioDto,
        *,
        target_type: PromptTargetEnum | None = None,
        for_rewrite: bool = False,
    ) -> BrandPromptContext:
        """Returns structured prompt prefix and merged negative_prompt for a DTO."""
        user_negative = getattr(dto, "negative_prompt", "") or ""
        if not dto.use_brand_guidelines:
            return BrandPromptContext(
                prompt=dto.prompt,
                negative_prompt=user_negative,
            )

        is_i2i = self._is_gemini_i2i(dto)
        apply_on_edit = bool(getattr(dto, "apply_brand_style_on_edit", False))
        if is_i2i and not apply_on_edit:
            return BrandPromptContext(
                prompt=dto.prompt,
                negative_prompt=user_negative,
            )

        guideline = await self._resolve_brand_guideline(dto)
        if guideline is None:
            return BrandPromptContext(
                prompt=dto.prompt,
                negative_prompt=user_negative,
            )

        return self.build_brand_prompt_context(
            dto,
            guideline,
            target_type=target_type,
            for_rewrite=for_rewrite,
            is_edit_style=is_i2i and apply_on_edit,
        )

    async def apply_brand_guidelines_to_dto(
        self,
        dto: CreateImagenDto | CreateVeoDto | CreateAudioDto,
        *,
        for_rewrite: bool = False,
        target_type: PromptTargetEnum | None = None,
    ) -> str:
        """Returns prompt prefixed with workspace brand guidelines when active."""
        context = await self.apply_brand_guidelines(
            dto,
            target_type=target_type,
            for_rewrite=for_rewrite,
        )
        return context.prompt

    @retry(
        wait=wait_exponential(multiplier=1, min=2, max=10),
        stop=stop_after_attempt(3),
        # Only quota / 503 / network errors (Q10); never safety or 4xx.
        retry=retry_if_exception(is_transient_or_quota),
        reraise=True,
    )
    def generate_text(self, prompt: str, model_id: str | None = None) -> str:
        """Generates plain text from a prompt using Gemini.

        General-purpose method for simple text-in, text-out.

        Args:
            prompt: The text prompt to send to the model.
            model_id: Optional. Gemini model ID to use, overriding default.

        Returns:
            A string containing the generated text from the model.

        Raises:
            Exception: Propagates exceptions from the API call.

        """
        # Use provided model_id or fall back to service's default rewriter model
        target_model = (
            normalize_retired_text_model(model_id)
            if model_id
            else self.rewriter_model
        )

        logger.info(
            "Sending text generation request to model: %s", target_model
        )
        try:
            response = self.client.models.generate_content(
                model=target_model,
                contents=prompt,
                # Configure for a simple text response without a schema
                config=types.GenerateContentConfig(
                    response_mime_type="text/plain"
                ),
            )
            logger.info("Successfully received text response from Gemini.")
            # Strip any leading/trailing whitespace from the response
            return response.text.strip() if response.text else ""
        except Exception as e:
            logger.error(
                "Gemini text generation failed for prompt '%s...': %s",
                prompt[:100],
                e,
            )
            raise

    def generate_title_and_summary(self, text: str) -> dict[str, Any]:
        """Generates a short title and a summary for a conversation starter.

        Args:
            text: The conversation starter text.

        Returns:
            A dictionary with 'title' and 'summary'.
        """
        prompt = (
            "Generate a short title and a summary for a conversation "
            f"that starts with the following message.\nMessage: {text}"
        )

        # Import inside to avoid circular imports if any
        # pylint: disable=import-outside-toplevel
        from src.multimodal.dto.gemini_prompt_enhancer_dto import (
            GenerateTitleResponseDto,
        )

        try:
            response = self.client.models.generate_content(
                model=self.rewriter_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=GenerateTitleResponseDto,
                ),
            )
            return json.loads(response.text or "{}")
        except Exception as e:
            logger.error("Failed to generate title and summary: %s", e)
            raise

    _MEDIA_EXT_MIMES = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".mp4": "video/mp4",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".webm": "audio/webm",
        ".mp3": "audio/mpeg",
    }

    @staticmethod
    def _compact_musical_profile(raw_profile: Any) -> dict[str, Any] | None:
        """Validates and compacts a raw musical profile dict into snake_case."""
        if not isinstance(raw_profile, dict) or not raw_profile:
            return None
        try:
            dumped = MusicalProfileDto.model_validate(raw_profile).model_dump(
                exclude_none=True
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.warning("Ignoring malformed musical_profile payload: %s", e)
            return None

        cleaned: dict[str, Any] = {}
        for key, val in dumped.items():
            if isinstance(val, str):
                if val.strip():
                    cleaned[key] = val.strip()
            elif isinstance(val, list):
                items = [
                    str(v).strip()
                    for v in val
                    if v is not None and str(v).strip()
                ]
                if items:
                    cleaned[key] = items
            elif val is not None:
                cleaned[key] = val
        return cleaned or None

    def generate_media_metadata(
        self,
        prompt: str,
        media_uris: list[str] | str | None,
        model_name: str,
        mime_type: str | None = None,
        include_audio_profile: bool = False,
    ) -> dict[str, Any]:
        """Generates titles and descriptions (and optional audio profiles) in batch."""
        uris_list = (
            [media_uris]
            if isinstance(media_uris, str)
            else (media_uris if isinstance(media_uris, list) else [])
        )

        contents: list[Any] = []
        for media_uri in uris_list:
            try:
                resolved_mime = mime_type
                if not resolved_mime:
                    uri_lower = media_uri.lower()
                    ext = (
                        f".{uri_lower.rsplit('.', 1)[-1]}"
                        if "." in uri_lower
                        else ""
                    )
                    resolved_mime = self._MEDIA_EXT_MIMES.get(ext) or (
                        "video/mp4"
                        if "video" in uri_lower
                        else (
                            "audio/mpeg"
                            if "audio" in uri_lower
                            else "image/png"
                        )
                    )
                contents.append(
                    types.Part.from_uri(
                        file_uri=media_uri, mime_type=resolved_mime
                    )
                )
            except Exception as e:
                logger.warning(
                    "Failed to create Part from URI %s: %s", media_uri, e
                )

        batch_prompt = (
            f"{prompt}\nGenerate a title and description for EACH of the"
            f" {len(uris_list)} media items provided, in exact sequential"
            " order."
        )
        if include_audio_profile:
            batch_prompt += (
                " Also analyze each audio item's musical characteristics to"
                " populate musicalProfile (bpm, keySignature, timeSignature,"
                " chordProgression, groove, instrumentation, vocalProfile)."
            )
        contents.append(batch_prompt)

        schema_cls = (
            GenerateAudioMediaMetadataResponseDto
            if include_audio_profile
            else GenerateMediaMetadataResponseDto
        )
        try:
            response = self.client.models.generate_content(
                model=normalize_retired_text_model(model_name),
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema_cls,
                ),
            )
            raw_items = json.loads(response.text or "{}").get("items") or []
            dict_items = [i for i in raw_items if isinstance(i, dict)]
            result: dict[str, Any] = {
                "titles": [i.get("title", "") for i in dict_items],
                "descriptions": [i.get("description", "") for i in dict_items],
            }
            if include_audio_profile:
                result["musical_profiles"] = [
                    self._compact_musical_profile(
                        i["musicalProfile"]
                        if "musicalProfile" in i
                        else i.get("musical_profile")
                    )
                    for i in dict_items
                ]
            return result
        except Exception as e:
            logger.error("Failed to generate media metadata: %s", e)
            raise

    def extract_brand_info_from_pdf(self, pdf_gcs_uri: str) -> dict[str, Any]:
        """Extracts structured brand info from a PDF in GCS using Gemini.

        Args:
            pdf_gcs_uri: The full GCS URI (gs://bucket/...) of the PDF.

        Returns:
            A dictionary containing the extracted brand information.

        """
        logger.info("Starting brand info extraction for PDF: %s", pdf_gcs_uri)

        pdf_file = types.Part.from_uri(
            file_uri=pdf_gcs_uri,
            mime_type="application/pdf",
        )

        prompt = """
        Analyze the provided brand guidelines PDF and extract a clean, structured JSON object:
        1. "colorPalette": Curated list of primary and accent brand hex color codes (e.g., ["#RRGGBB", ...]). Include only real hex codes stated or sampled from the brand palette.
        2. "toneOfVoiceSummary": A concise, human-readable Markdown summary of the brand's tone of voice (~200-250 words) capturing personality, vocabulary, and messaging attitude.
        3. "visualStyleSummary": A crisp, readable Markdown overview (~400-600 words) of the brand's visual identity, photography, lighting, composition, graphic language, and typography.
        4. "brandDonts": Up to 30 short, concrete negative rules extracted from "Don't", "Incorrect Usage", "Avoid", and "Restrictions" sections (e.g., "neon gradients", "tilted logo", "harsh flash photography", "cartoon outlines"). Keep each rule concise (under 120 characters).
        5. "imageGuidance": Concise (~120-250 words), imperative, prompt-ready directives specifically for still image generation (lighting, framing, camera style, textures, materials, color usage). Omit print margins, legal history, and licensing prose.
        6. "videoGuidance": Concise (~120-250 words), imperative, prompt-ready directives specifically for video generation (camera motion, pacing, lighting transitions, cinematic mood, visual continuity).
        7. "audioGuidance": Concise (~80-150 words) sonic identity rules (musical mood, tempo, instrumentation, narrator persona). Return null if the PDF contains no audio or sonic guidance—do NOT hallucinate.
        8. "copyGuidance": Concise (~100-200 words) copywriting rules (brand vocabulary, phrasing, mandatory disclaimers or safety notices). Return null if the PDF contains no copywriting guidance.

        Your response MUST be a single, valid JSON object matching the schema and nothing else.
        """

        try:
            response = self.client.models.generate_content(
                model=self.cfg.GEMINI_MODEL_ID,
                contents=[pdf_file, prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ExtractedBrandPayload,
                ),
            )

            extracted_data = json.loads(response.text or "{}")
            return extracted_data
        except Exception as e:
            logger.error(
                "Failed to extract brand info from PDF %s: %s", pdf_gcs_uri, e
            )
            return {}

    @staticmethod
    def _build_brand_model_from_payload(
        raw_payload: dict[str, Any],
        *,
        allowed_colors: set[str] | None = None,
        fallback_donts: list[str] | None = None,
    ) -> BrandGuidelineModel:
        """Normalizes an ExtractedBrandPayload dict into a clean BrandGuidelineModel."""
        parsed = ExtractedBrandPayload.model_validate(
            {
                k: v
                for k, v in raw_payload.items()
                if k
                in {
                    "color_palette",
                    "colorPalette",
                    "tone_of_voice_summary",
                    "toneOfVoiceSummary",
                    "visual_style_summary",
                    "visualStyleSummary",
                    "brand_donts",
                    "brandDonts",
                    "image_guidance",
                    "imageGuidance",
                    "video_guidance",
                    "videoGuidance",
                    "audio_guidance",
                    "audioGuidance",
                    "copy_guidance",
                    "copyGuidance",
                }
            }
        )
        colors = _sanitize_extracted_colors(parsed.color_palette)
        if allowed_colors:
            filtered = [c for c in colors if c in allowed_colors]
            colors = (
                filtered
                or sorted(allowed_colors)[:_MAX_EXTRACTED_PALETTE_COLORS]
            )

        donts = _sanitize_extracted_donts(parsed.brand_donts)
        if not donts and fallback_donts:
            donts = _sanitize_extracted_donts(fallback_donts)

        return BrandGuidelineModel(
            name=_clean_optional_str(raw_payload.get("name")) or "",
            color_palette=colors,
            tone_of_voice_summary=_clean_optional_str(
                parsed.tone_of_voice_summary
            ),
            visual_style_summary=_clean_optional_str(
                parsed.visual_style_summary
            ),
            brand_donts=donts,
            image_guidance=_clean_optional_str(
                parsed.image_guidance, max_chars=_MAX_MEDIUM_GUIDANCE_CHARS
            ),
            video_guidance=_clean_optional_str(
                parsed.video_guidance, max_chars=_MAX_MEDIUM_GUIDANCE_CHARS
            ),
            audio_guidance=_clean_optional_str(
                parsed.audio_guidance, max_chars=_MAX_MEDIUM_GUIDANCE_CHARS
            ),
            copy_guidance=_clean_optional_str(
                parsed.copy_guidance, max_chars=_MAX_MEDIUM_GUIDANCE_CHARS
            ),
        )

    def aggregate_brand_info(
        self,
        partial_results: list[dict[str, Any]],
    ) -> BrandGuidelineModel | None:
        """Aggregates multiple partial brand info extractions.

        Uses deterministic Python normalization for colors and brand_donts and
        Gemini to consolidate summaries and per-medium guidance across chunks.
        """
        if not partial_results:
            return None
        if len(partial_results) == 1:
            return self._build_brand_model_from_payload(partial_results[0])

        logger.info(
            "Aggregating %s partial brand info results.", len(partial_results)
        )

        # --- Step 1: Deterministic Aggregation in Python ---
        raw_colors: list[str] = []
        raw_donts: list[str] = []
        tone_summaries: list[str] = []
        visual_summaries: list[str] = []
        image_blocks: list[str] = []
        video_blocks: list[str] = []
        audio_blocks: list[str] = []
        copy_blocks: list[str] = []

        for result in partial_results:
            if not isinstance(result, dict):
                continue
            colors = (
                result.get("colorPalette")
                if "colorPalette" in result
                else result.get("color_palette")
            )
            if isinstance(colors, list):
                raw_colors.extend(c for c in colors if isinstance(c, str))

            donts = (
                result.get("brandDonts")
                if "brandDonts" in result
                else result.get("brand_donts")
            )
            if isinstance(donts, list):
                raw_donts.extend(d for d in donts if isinstance(d, str))

            for camel, snake, bucket in (
                ("toneOfVoiceSummary", "tone_of_voice_summary", tone_summaries),
                (
                    "visualStyleSummary",
                    "visual_style_summary",
                    visual_summaries,
                ),
                ("imageGuidance", "image_guidance", image_blocks),
                ("videoGuidance", "video_guidance", video_blocks),
                ("audioGuidance", "audio_guidance", audio_blocks),
                ("copyGuidance", "copy_guidance", copy_blocks),
            ):
                val = (
                    result.get(camel) if camel in result else result.get(snake)
                )
                cleaned = _clean_optional_str(val)
                if cleaned:
                    bucket.append(cleaned)

        all_colors = _sanitize_extracted_colors(raw_colors)
        all_donts = _sanitize_extracted_donts(raw_donts)

        # --- Step 2: AI-powered Aggregation for Summaries & Per-Medium Blocks ---
        prompt = f"""
        You are an expert in brand identity. Consolidate the following partial brand guideline extractions from chunks of a single brand book into one coherent JSON object.

        1. **Color Palette**: Choose the most representative primary and accent brand colors strictly from this validated list (do NOT invent new colors):
           {json.dumps(all_colors, indent=2)}

        2. **Brand Don'ts**: Deduplicate and consolidate the most important negative rules (max 30 concise phrases under 120 characters each) from:
           {json.dumps(all_donts, indent=2)}

        3. **Tone of Voice Summaries** (synthesize into ~200-250 word Markdown):
           {json.dumps(tone_summaries, indent=2)}

        4. **Visual Style Summaries** (synthesize into a crisp ~400-600 word Markdown overview):
           {json.dumps(visual_summaries, indent=2)}

        5. **Per-Medium Prompt Directives**:
           - Image guidance chunks (distill into ~120-250 imperative words for still imagery): {json.dumps(image_blocks, indent=2)}
           - Video guidance chunks (distill into ~120-250 imperative words for video): {json.dumps(video_blocks, indent=2)}
           - Audio guidance chunks (distill into ~80-150 words, or null if empty): {json.dumps(audio_blocks, indent=2)}
           - Copy guidance chunks (distill into ~100-200 words, or null if empty): {json.dumps(copy_blocks, indent=2)}

        Your response MUST be a single, valid JSON object matching the schema and nothing else.
        """

        try:
            response = self.client.models.generate_content(
                model=self.rewriter_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ExtractedBrandPayload,
                ),
            )

            aggregated_data = json.loads(response.text or "{}")
            return self._build_brand_model_from_payload(
                aggregated_data,
                allowed_colors=set(all_colors) if all_colors else None,
                fallback_donts=all_donts,
            )
        except Exception as e:
            logger.error(
                "Failed to aggregate brand info summaries with Gemini: %s", e
            )
            return None

    async def generate_multimodal(
        self,
        request: MultimodalGenerationRequestDto,
        current_user: UserModel,
    ) -> str:
        """Generates text from a multimodal prompt combining text and media."""
        contents = []

        media_item_ids = request.media_items or request.media_item_ids
        source_asset_ids = request.assets or request.source_asset_ids
        if media_item_ids or source_asset_ids:
            db = (
                self.media_item_repo.db
                if media_item_ids
                else self.source_asset_repo.db
            )
            await ensure_can_reference_inputs(
                db,
                current_user,
                media_item_ids=media_item_ids or (),
                source_asset_ids=source_asset_ids or (),
            )

        # Add MediaItems
        if media_item_ids:
            for item_id in media_item_ids:
                media_item = await self.media_item_repo.get_by_id(item_id)
                if media_item and media_item.gcs_uris:
                    contents.append(
                        types.Part.from_uri(
                            file_uri=media_item.gcs_uris[0],
                            mime_type=media_item.mime_type or "image/png",
                        )
                    )

        # Add SourceAssets
        if source_asset_ids:
            for asset_id in source_asset_ids:
                asset = await self.source_asset_repo.get_by_id(asset_id)
                if asset and asset.gcs_uri:
                    contents.append(
                        types.Part.from_uri(
                            file_uri=asset.gcs_uri,
                            mime_type=asset.mime_type or "image/png",
                        )
                    )

        # Append the text prompt
        contents.append(request.prompt)

        config_args = {}
        if request.config:
            config_args = {
                "config": types.GenerateContentConfig(**request.config)
            }

        try:
            response = await self.client.aio.models.generate_content(
                model=normalize_retired_text_model(request.model),
                contents=contents,
                **config_args,
            )
            return response.text or ""
        except HTTPException as http_exc:
            raise http_exc
        except Exception as e:
            logger.error("Failed to generate multimodal content: %s", e)
            raise HTTPException(
                status_code=500,
                detail="Failed to generate multimodal content.",
            ) from e
