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
"""Pure live-inheritance resolver for Brand Sub-Guidelines."""

from typing import Literal

from src.brand_guidelines.schema.brand_guideline_model import (
    BrandGuidelineAssetModel,
    BrandGuidelineModel,
)

InheritanceMode = Literal["inherit", "extend", "override"]
FieldSource = Literal["inherited", "extended", "overridden"]

VALID_INHERITANCE_MODES = frozenset({"inherit", "extend", "override"})

INHERITABLE_TEXT_FIELDS = (
    "visual_style_summary",
    "tone_of_voice_summary",
    "image_guidance",
    "video_guidance",
    "audio_guidance",
    "copy_guidance",
)
INHERITABLE_FIELDS = (
    "color_palette",
    "visual_assets",
    *INHERITABLE_TEXT_FIELDS,
)
INHERITABLE_FIELD_SET = frozenset(INHERITABLE_FIELDS)

EXTEND_ADDITIONS_HEADER = (
    "Sub-guideline additions (take precedence on conflict):"
)

MAX_EFFECTIVE_COLORS = 32
MAX_EFFECTIVE_DONTS = 30
MAX_EFFECTIVE_BRAND_ASSETS = 100
FIELD_STORAGE_MAX_CHARS: dict[str, int] = {
    "visual_style_summary": 100000,
    "tone_of_voice_summary": 20000,
    "image_guidance": 2500,
    "video_guidance": 2500,
    "audio_guidance": 2500,
    "copy_guidance": 2500,
}


def normalize_inheritance_modes(
    modes: dict[str, str] | None,
) -> dict[str, str]:
    """Validates and normalizes per-field inheritance modes.

    - Rejects unknown field names and invalid mode strings.
    - Enforces the V1 hard guardrail policy that ``brand_donts`` is always
      ``extend``-only and cannot be overridden.
    - Omits default ``inherit`` entries to keep stored JSONB compact.
    """
    if not modes:
        return {}

    normalized: dict[str, str] = {}
    for raw_field, raw_mode in modes.items():
        field = (raw_field or "").strip()
        mode = (raw_mode or "").strip().lower()
        if field == "brand_donts":
            if mode == "override":
                raise ValueError(
                    "brand_donts always inherits parent guardrails and cannot "
                    "be overridden. Detach to standalone to remove parent guardrails."
                )
            if mode not in VALID_INHERITANCE_MODES:
                raise ValueError(
                    f"Invalid inheritance mode '{raw_mode}' for '{field}'."
                )
            continue
        if field not in INHERITABLE_FIELD_SET:
            raise ValueError(
                f"Field '{field}' does not support inheritance mode overrides."
            )
        if mode not in VALID_INHERITANCE_MODES:
            raise ValueError(
                f"Invalid inheritance mode '{raw_mode}' for '{field}'. "
                "Expected 'inherit', 'extend', or 'override'."
            )
        if mode != "inherit":
            normalized[field] = mode
    return normalized


def _clean_text(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _merge_colors(first: list[str], second: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for raw in (*first, *second):
        cleaned = (raw or "").strip().upper()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        merged.append(cleaned)
        if len(merged) >= MAX_EFFECTIVE_COLORS:
            break
    return merged


def _merge_brand_donts(parent: list[str], child: list[str]) -> list[str]:
    """Always keeps parent guardrails first, then appends child additions."""
    merged: list[str] = []
    seen: set[str] = set()
    for raw in (*parent, *child):
        cleaned = " ".join((raw or "").split())
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        merged.append(cleaned)
        if len(merged) >= MAX_EFFECTIVE_DONTS:
            break
    return merged


def _trim_boundary(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= 1:
        return text[:max_chars]
    clipped = text[: max_chars - 1].rstrip()
    last_space = clipped.rfind(" ")
    if last_space > max_chars // 2:
        clipped = clipped[:last_space].rstrip(" ,;:-")
    return f"{clipped}…"


def _merge_text(
    parent_val: str | None,
    child_val: str | None,
    *,
    max_chars: int,
) -> str | None:
    """Combines parent and child text within max_chars using a balanced budget.

    Both parent and child are guaranteed space when their combined length exceeds
    ``max_chars``: the shorter side keeps its full text (up to half the available
    budget) and the remaining budget goes to the longer side.
    """
    parent_clean = _clean_text(parent_val)
    child_clean = _clean_text(child_val)
    if not parent_clean:
        return _trim_boundary(child_clean, max_chars) if child_clean else None
    if not child_clean:
        return _trim_boundary(parent_clean, max_chars)

    separator = f"\n\n{EXTEND_ADDITIONS_HEADER}\n"
    combined = f"{parent_clean}{separator}{child_clean}"
    if len(combined) <= max_chars:
        return combined

    available = max(2, max_chars - len(separator))
    half = available // 2
    if len(child_clean) <= half:
        child_budget = len(child_clean)
        parent_budget = available - child_budget
    elif len(parent_clean) <= half:
        parent_budget = len(parent_clean)
        child_budget = available - parent_budget
    else:
        parent_budget = half
        child_budget = available - half

    parent_part = _trim_boundary(parent_clean, parent_budget)
    child_part = _trim_boundary(child_clean, child_budget)
    return f"{parent_part}{separator}{child_part}"


def resolve_effective_fields(
    child: BrandGuidelineModel,
    parent: BrandGuidelineModel | None,
) -> tuple[dict[str, object], dict[str, FieldSource]]:
    """Computes effective field values and per-field provenance for a sub-guideline.

    Live resolution, API preview, and Detach all use the same bounded merge rules
    so previews match both prompt generation and materialized detached kits.
    """
    if parent is None or child.parent_guideline_id is None:
        return {}, {}

    modes = child.inheritance_modes or {}
    resolved: dict[str, object] = {}
    sources: dict[str, FieldSource] = {}

    # 1. Color palette — child additions come first in extend mode so campaign
    #    accents stay inside the 10-color prompt cap and 8-swatch card preview.
    palette_mode = modes.get("color_palette", "inherit")
    parent_colors = list(parent.color_palette or [])
    child_colors = list(child.color_palette or [])
    parent_only_colors = _merge_colors(parent_colors, [])
    if palette_mode == "override":
        resolved["color_palette"] = _merge_colors(child_colors, [])
        sources["color_palette"] = "overridden"
    elif palette_mode == "extend" and child_colors:
        merged_colors = _merge_colors(child_colors, parent_colors)
        resolved["color_palette"] = merged_colors
        sources["color_palette"] = (
            "extended" if merged_colors != parent_only_colors else "inherited"
        )
    else:
        resolved["color_palette"] = parent_only_colors
        sources["color_palette"] = "inherited"

    # 2. Text / directive fields (bounded consistently across live + detach)
    for field in INHERITABLE_TEXT_FIELDS:
        mode = modes.get(field, "inherit")
        parent_val = _clean_text(getattr(parent, field, None))
        child_val = _clean_text(getattr(child, field, None))
        max_chars = FIELD_STORAGE_MAX_CHARS[field]

        if mode == "override":
            resolved[field] = (
                _trim_boundary(child_val, max_chars) if child_val else None
            )
            sources[field] = "overridden"
        elif mode == "extend" and child_val is not None:
            resolved[field] = _merge_text(
                parent_val, child_val, max_chars=max_chars
            )
            sources[field] = "extended"
        else:
            resolved[field] = (
                _trim_boundary(parent_val, max_chars) if parent_val else None
            )
            sources[field] = "inherited"

    # 3. brand_donts — V1 hard guardrail policy: always extend (parent first).
    #    Report 'extended' only when at least one child guardrail survives the cap.
    parent_donts = list(parent.brand_donts or [])
    child_donts = list(child.brand_donts or [])
    parent_only_donts = _merge_brand_donts(parent_donts, [])
    merged_donts = _merge_brand_donts(parent_donts, child_donts)
    resolved["brand_donts"] = merged_donts
    sources["brand_donts"] = (
        "extended"
        if len(merged_donts) > len(parent_only_donts)
        else "inherited"
    )

    return resolved, sources


def resolve_effective_brand_guideline(
    child: BrandGuidelineModel,
    parent: BrandGuidelineModel | None,
) -> BrandGuidelineModel:
    """Returns a BrandGuidelineModel with parent + child rules merged live."""
    if parent is None or child.parent_guideline_id is None:
        return child
    resolved, _ = resolve_effective_fields(child, parent)
    return child.model_copy(update=resolved)


def resolve_effective_visual_assets(
    child_assets: list[BrandGuidelineAssetModel] | None,
    parent_assets: list[BrandGuidelineAssetModel] | None,
    mode: str | None = None,
) -> tuple[list[tuple[BrandGuidelineAssetModel, bool]], FieldSource]:
    """Resolves effective visual assets for a sub-guideline.

    Returns a list of ``(asset_model, inherited_from_parent)`` tuples with at
    most one ``is_primary_logo=True`` entry, plus the provenance ``FieldSource``.
    In ``extend`` mode, child assets come first (matching ``color_palette``) and
    child's primary logo takes priority over the parent's primary logo.
    """
    normalized_mode = (mode or "inherit").strip().lower()
    own = list(child_assets or [])
    inherited = list(parent_assets or [])

    if normalized_mode == "override":
        return (
            [(a, False) for a in own[:MAX_EFFECTIVE_BRAND_ASSETS]],
            "overridden",
        )

    if normalized_mode == "extend" and own:
        merged: list[tuple[BrandGuidelineAssetModel, bool]] = []
        seen_uris: set[str] = set()
        has_primary = False
        for asset in own:
            if len(merged) >= MAX_EFFECTIVE_BRAND_ASSETS:
                break
            if asset.gcs_uri in seen_uris:
                continue
            seen_uris.add(asset.gcs_uri)
            if asset.is_primary_logo:
                has_primary = True
            merged.append((asset, False))

        for asset in inherited:
            if len(merged) >= MAX_EFFECTIVE_BRAND_ASSETS:
                break
            if asset.gcs_uri in seen_uris:
                continue
            seen_uris.add(asset.gcs_uri)
            effective_asset = (
                asset.model_copy(update={"is_primary_logo": False})
                if (has_primary and asset.is_primary_logo)
                else asset
            )
            if effective_asset.is_primary_logo:
                has_primary = True
            merged.append((effective_asset, True))

        # Keep primary logo first, then pinned favorites, preserving child-first order.
        merged.sort(
            key=lambda pair: (
                0 if pair[0].is_primary_logo else 1,
                0 if pair[0].is_pinned else 1,
            )
        )
        return merged, "extended"

    return (
        [(a, True) for a in inherited[:MAX_EFFECTIVE_BRAND_ASSETS]],
        "inherited",
    )


def infer_pdf_sub_guideline_modes(
    extracted_update: dict[str, object],
    existing_modes: dict[str, str] | None = None,
) -> dict[str, str]:
    """Defaults non-empty extracted inheritable fields on a sub-guideline PDF to 'extend'."""
    modes = dict(existing_modes or {})
    for field in INHERITABLE_FIELDS:
        if field in modes:
            continue
        val = extracted_update.get(field)
        if isinstance(val, list) and val:
            modes[field] = "extend"
        elif isinstance(val, str) and val.strip():
            modes[field] = "extend"
    return normalize_inheritance_modes(modes)
