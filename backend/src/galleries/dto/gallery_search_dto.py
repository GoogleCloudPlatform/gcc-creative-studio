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

import datetime

from pydantic import Field, field_validator

from src.common.base_dto import (
    NANO_BANANA_3_MODEL_ALIASES,
    GenerationModelEnum,
    MimeTypeEnum,
    WildcardMimeTypeEnum,
)
from src.common.dto.base_search_dto import BaseSearchDto
from src.common.schema.media_item_model import JobStatusEnum


class GallerySearchDto(BaseSearchDto):
    user_email: str | None = None
    mime_type: MimeTypeEnum | WildcardMimeTypeEnum | None = None
    model: GenerationModelEnum | None = None
    status: JobStatusEnum | None = None
    workspace_id: int | None = Field(
        None,
        ge=1,
        description="The ID of the workspace to search within.",
    )
    include_deleted: bool = False
    include_external: bool = False
    start_date: datetime.datetime | None = None
    end_date: datetime.datetime | None = None
    item_type: str | None = None  # 'media_item' or 'source_asset'
    query: str | None = None
    tags: list[str] | None = None
    folder_id: int | None = None
    is_root: bool | None = None

    @field_validator("model", mode="before")
    @classmethod
    def normalize_nb3_model_alias(cls, value: object) -> object:
        if (
            isinstance(value, str)
            and value.strip().lower() in NANO_BANANA_3_MODEL_ALIASES
        ):
            return GenerationModelEnum.GEMINI_NANO_BANANA_3
        return value
