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
"""Request and response DTOs for Nano Banana 3 Clean Upscale (1-14 images)."""

from typing import Literal

from pydantic import Field, PositiveInt, field_validator, model_validator

from src.common.base_dto import BaseDto
from src.common.schema.media_item_model import SourceMediaItemLink
from src.galleries.dto.gallery_response_dto import MediaItemResponse


class CleanUpscaleDto(BaseDto):
    """Validates a 1-14 image batch upscale request targeting 2K/4K/8K."""

    workspace_id: PositiveInt
    target_resolution: Literal["2K", "4K", "8K"]
    media_item_ids: list[PositiveInt] = Field(default_factory=list)
    source_media_items: list[SourceMediaItemLink] = Field(default_factory=list)
    source_asset_ids: list[PositiveInt] = Field(default_factory=list)
    inline_images_base64: list[str] = Field(default_factory=list)
    folder_id: PositiveInt | None = None
    parent_media_item_id: PositiveInt | None = None

    @field_validator("source_media_items")
    @classmethod
    def validate_source_media_items(
        cls, values: list[SourceMediaItemLink]
    ) -> list[SourceMediaItemLink]:
        for idx, link in enumerate(values):
            if link.media_item_id <= 0:
                raise ValueError(
                    f"source_media_items[{idx}].media_item_id must be positive."
                )
        return values

    @field_validator("inline_images_base64")
    @classmethod
    def validate_inline_images(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for idx, raw in enumerate(values):
            stripped = raw.strip()
            if not stripped:
                raise ValueError(
                    f"inline_images_base64[{idx}] cannot be empty."
                )
            cleaned.append(stripped)
        return cleaned

    @model_validator(mode="after")
    def validate_image_count(self) -> "CleanUpscaleDto":
        total = (
            len(self.media_item_ids)
            + len(self.source_media_items)
            + len(self.source_asset_ids)
            + len(self.inline_images_base64)
        )
        if total < 1 or total > 14:
            raise ValueError(
                "Clean upscale requires between 1 and 14 total images."
            )
        return self


class CleanUpscaleResponseDto(BaseDto):
    """Batch creation response linking 1-14 independent MediaItems."""

    batch_id: str
    items: list[MediaItemResponse]
