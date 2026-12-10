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
"""Pure domain upscale and 8K bounds validation for Gemini Nano Banana 3."""

from __future__ import annotations

import math
from typing import Literal

UpscaleTier = Literal["2K", "4K", "8K"]
LegacyUpscaleFactor = Literal["x2", "x3", "x4"]

MAX_1K_PATCHES = 1024
MAX_2K_PATCHES = 4096
MAX_1K_UPSAMPLE_SOURCE_PATCHES = 2048
MAX_ASPECT_RATIO = 8
UPSAMPLE_MIN_SIDE = 16
UPSAMPLE_MAX_SIDE = 16384
UPSAMPLE_MAX_PIXELS = 8192 * 8192
MAX_USD_SIDE = 4096


def _count_latent_patches(width: int, height: int) -> int:
    if width <= 0 or height <= 0:
        raise ValueError("Image width and height must be positive integers.")
    return ((width + 31) // 32) * ((height + 31) // 32)


def _scale_into_patch_window(
    width: int, height: int, min_patches: int, max_patches: int
) -> tuple[int, int]:
    w, h = max(1, width), max(1, height)
    if max(w, h) > MAX_ASPECT_RATIO * min(w, h):
        if w >= h:
            h = max(1, math.ceil(w / MAX_ASPECT_RATIO))
        else:
            w = max(1, math.ceil(h / MAX_ASPECT_RATIO))
    if _count_latent_patches(w, h) < min_patches:
        s = math.sqrt((min_patches * 1024) / max(1, w * h))
        w, h = max(1, math.ceil(w * s)), max(1, math.ceil(h * s))
    if _count_latent_patches(w, h) > max_patches:
        s = math.sqrt((max_patches * 1024) / max(1, w * h))
        ow, oh = w, h
        w, h = max(1, int(ow * s)), max(1, int(oh * s))
        while _count_latent_patches(w, h) > max_patches and (w > 1 or h > 1):
            if w >= h and w > 1:
                w -= 1
                h = max(1, round(oh * (w / ow)))
            elif h > 1:
                h -= 1
                w = max(1, round(ow * (h / oh)))
    if max(w, h) > MAX_ASPECT_RATIO * min(w, h):
        w = min(w, MAX_ASPECT_RATIO * h) if w >= h else w
        h = min(h, MAX_ASPECT_RATIO * w) if h > w else h
    return w, h


def is_eligible_for_direct_8k(width: int, height: int) -> bool:
    """Exact Nano Banana 3 8K upsampler floor: rejects <=2048 patches if <4096px."""
    if width <= 0 or height <= 0:
        return False
    return not (
        _count_latent_patches(width, height) <= MAX_1K_UPSAMPLE_SOURCE_PATCHES
        and max(width, height) < MAX_USD_SIDE
    )


def validate_upscale_input_bounds(width: int, height: int) -> None:
    """Enforces upsampler input side, pixel area, and aspect bounds."""
    if width <= 0 or height <= 0:
        raise ValueError("Image width and height must be positive.")
    short_side, long_side = min(width, height), max(width, height)
    if short_side < UPSAMPLE_MIN_SIDE:
        raise ValueError(f"Side shorter than {UPSAMPLE_MIN_SIDE}px.")
    if long_side > UPSAMPLE_MAX_SIDE:
        raise ValueError(f"Side exceeds {UPSAMPLE_MAX_SIDE}px maximum.")
    if width * height > UPSAMPLE_MAX_PIXELS:
        raise ValueError("Area exceeds 67.1MP (8192x8192) maximum.")
    if long_side > MAX_ASPECT_RATIO * short_side:
        raise ValueError("Aspect ratio must be within 1:8 to 8:1.")


def estimate_upscale_dimensions(
    width: int, height: int, target: UpscaleTier
) -> tuple[int, int]:
    """Estimates target output (width, height) for a direct NB3 upscale."""
    validate_upscale_input_bounds(width, height)
    patches = _count_latent_patches(width, height)
    if target == "8K":
        if not is_eligible_for_direct_8k(width, height):
            raise ValueError(
                f"Image ({width}x{height}) is under 2K and cannot be upscaled "
                "directly to 8K; upscale to 2K or 4K first."
            )
        src_budget, scale = MAX_2K_PATCHES, 4
    elif target == "4K":
        is_1k = patches <= MAX_1K_UPSAMPLE_SOURCE_PATCHES
        src_budget, scale = (
            (MAX_1K_PATCHES, 4) if is_1k else (MAX_2K_PATCHES, 2)
        )
    elif target == "2K":
        src_budget, scale = MAX_1K_PATCHES, 2
    else:
        raise ValueError(f"Unsupported upscale tier: {target}")

    if patches <= src_budget:
        return width * scale, height * scale
    sw, sh = _scale_into_patch_window(width, height, 1, src_budget)
    return sw * scale, sh * scale


def is_downscale_or_noop(width: int, height: int, target: UpscaleTier) -> bool:
    """Returns True when upscaling to target would shrink or match input."""
    validate_upscale_input_bounds(width, height)
    if target == "8K" and not is_eligible_for_direct_8k(width, height):
        return False
    ew, eh = estimate_upscale_dimensions(width, height, target)
    return (ew <= width and eh <= height) or (ew * eh <= width * height)


def map_legacy_upscale_factor_to_tier(
    width: int, height: int, factor: LegacyUpscaleFactor
) -> UpscaleTier:
    """Maps legacy x2/x3/x4 upscale factors to NB3 tiers relative to input."""
    validate_upscale_input_bounds(width, height)
    if factor not in ("x2", "x3", "x4"):
        raise ValueError(f"Unsupported upscale factor: {factor}")
    if not is_eligible_for_direct_8k(width, height):
        return "2K" if factor == "x2" else "4K"
    tier: UpscaleTier = "4K" if factor == "x2" else "8K"
    return (
        "8K"
        if tier == "4K" and is_downscale_or_noop(width, height, "4K")
        else tier
    )
