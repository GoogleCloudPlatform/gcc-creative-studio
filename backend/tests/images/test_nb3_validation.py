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
"""Unit tests for Nano Banana 3 upscale and 8K bounds validation."""

import pytest

from src.images.nb3_validation import (
    estimate_upscale_dimensions,
    is_downscale_or_noop,
    is_eligible_for_direct_8k,
    map_legacy_upscale_factor_to_tier,
    validate_upscale_input_bounds,
)


def test_direct_8k_eligibility_exact_floor() -> None:
    assert is_eligible_for_direct_8k(1920, 1080) is False
    assert is_eligible_for_direct_8k(1024, 1024) is False
    assert is_eligible_for_direct_8k(2048, 1024) is False
    assert is_eligible_for_direct_8k(0, 2048) is False

    # 2049x1024 crosses 2048 patches -> 2080 patches -> eligible
    assert is_eligible_for_direct_8k(2049, 1024) is True
    # 4096x512 has 2048 patches BUT max side hits 4096 -> eligible
    assert is_eligible_for_direct_8k(4096, 512) is True
    assert is_eligible_for_direct_8k(512, 4096) is True
    # Native 2K square -> eligible
    assert is_eligible_for_direct_8k(2048, 2048) is True


def test_upscale_bounds_estimates_downscale_and_legacy_mapping() -> None:
    with pytest.raises(ValueError, match="shorter than 16px"):
        validate_upscale_input_bounds(15, 512)
    with pytest.raises(ValueError, match="16384px"):
        validate_upscale_input_bounds(16385, 4096)
    with pytest.raises(ValueError, match="8192x8192"):
        validate_upscale_input_bounds(9000, 9000)
    with pytest.raises(ValueError, match="1:8 to 8:1"):
        validate_upscale_input_bounds(900, 100)
    validate_upscale_input_bounds(16, 16)
    validate_upscale_input_bounds(16384, 2048)

    assert estimate_upscale_dimensions(1024, 1024, "2K") == (2048, 2048)
    assert estimate_upscale_dimensions(1024, 1024, "4K") == (4096, 4096)
    with pytest.raises(ValueError, match="under 2K"):
        estimate_upscale_dimensions(1024, 1024, "8K")

    assert estimate_upscale_dimensions(1920, 1080, "2K")[0] > 1920
    assert estimate_upscale_dimensions(1500, 1500, "2K") == (2048, 2048)
    assert is_downscale_or_noop(1500, 1500, "2K") is False
    assert estimate_upscale_dimensions(1920, 1200, "2K") == (2560, 1600)
    assert is_downscale_or_noop(1920, 1200, "2K") is False
    assert estimate_upscale_dimensions(2048, 2048, "4K") == (4096, 4096)
    assert estimate_upscale_dimensions(2048, 2048, "8K") == (8192, 8192)
    assert estimate_upscale_dimensions(4096, 512, "8K") == (16384, 2048)
    with pytest.raises(ValueError, match="Unsupported upscale tier"):
        estimate_upscale_dimensions(1024, 1024, "1K")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unsupported upscale tier"):
        is_downscale_or_noop(1024, 1024, "1K")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="shorter than 16px"):
        is_downscale_or_noop(10, 10, "8K")
    assert is_downscale_or_noop(1024, 1024, "2K") is False
    assert is_downscale_or_noop(2048, 2048, "2K") is True
    assert is_downscale_or_noop(4096, 4096, "2K") is True
    assert is_downscale_or_noop(4096, 4096, "4K") is True
    assert is_downscale_or_noop(4096, 4096, "8K") is False
    assert is_downscale_or_noop(8192, 8192, "8K") is True

    # Legacy relative mapping
    assert map_legacy_upscale_factor_to_tier(1024, 1024, "x2") == "2K"
    assert map_legacy_upscale_factor_to_tier(1024, 1024, "x3") == "4K"
    assert map_legacy_upscale_factor_to_tier(1024, 1024, "x4") == "4K"
    assert map_legacy_upscale_factor_to_tier(1920, 1080, "x4") == "4K"
    assert map_legacy_upscale_factor_to_tier(2048, 2048, "x2") == "4K"
    assert map_legacy_upscale_factor_to_tier(2048, 2048, "x3") == "8K"
    assert map_legacy_upscale_factor_to_tier(2048, 2048, "x4") == "8K"
    assert map_legacy_upscale_factor_to_tier(4096, 512, "x2") == "4K"
    assert map_legacy_upscale_factor_to_tier(4096, 512, "x4") == "8K"
    assert map_legacy_upscale_factor_to_tier(4096, 4096, "x2") == "8K"
