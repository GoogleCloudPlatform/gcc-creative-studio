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
"""Regression tests for Nano Banana 3 and Lite DTO resolution validation."""

from pydantic import ValidationError
import pytest

from src.common.base_dto import GenerationModelEnum
from src.images.dto.create_imagen_dto import CreateImagenDto


def test_lite_t2i_resolution_validation_rejects_non_1k() -> None:
    """Lite model in pure T2I mode must reject 2K/4K/8K and default omitted to 1K."""
    for bad_res in ("2K", "4K", "8K"):
        with pytest.raises(ValidationError, match="only supports 1K"):
            CreateImagenDto(
                workspace_id=1,
                prompt="a cat",
                generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
                resolution=bad_res,
            )


def test_lite_omitted_resolution_defaults_to_1k() -> None:
    """Omitting resolution on Lite model resolves cleanly to '1K'."""
    dto = CreateImagenDto(
        workspace_id=1,
        prompt="a cat",
        generation_model=GenerationModelEnum.GEMINI_3_1_FLASH_LITE_IMAGE,
    )
    assert dto.resolution == "1K"
