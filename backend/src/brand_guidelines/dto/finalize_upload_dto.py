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


from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    field_validator,
    model_validator,
)

from src.brand_guidelines.inheritance import (
    InheritanceMode,
    normalize_inheritance_modes,
)


class FinalizeUploadDto(BaseModel):
    """Request body to finalize an upload and start processing."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=3,
        max_length=100,
        description="The name for the new brand guideline.",
    )
    workspace_id: int | None = Field(
        None,
        description="The ID of the workspace to associate the guideline with.",
    )
    gcs_uri: str = Field(
        description="The GCS URI of the successfully uploaded PDF file.",
    )
    original_filename: str = Field(
        description="The original name of the uploaded file.",
    )
    description: str | None = Field(
        default=None,
        max_length=500,
        description="Optional short description for the catalogue card.",
    )
    category: str | None = Field(
        default=None,
        max_length=64,
        description="Optional category label (e.g. Core Brand, Campaign, Sub-Brand).",
    )
    tags: list[Annotated[str, Field(max_length=50)]] = Field(
        default_factory=list,
        max_length=20,
        description="Optional list of searchable tags for the guideline.",
    )
    is_default: bool | None = Field(
        default=None,
        description="Whether to mark this guideline as the workspace default.",
    )
    replace_guideline_id: PositiveInt | None = Field(
        default=None,
        description="Optional ID of an existing guideline in the same workspace to replace.",
    )
    parent_guideline_id: PositiveInt | None = Field(
        default=None,
        description="Optional parent root brand guideline ID in the same shared workspace.",
    )
    inheritance_modes: dict[str, InheritanceMode] = Field(
        default_factory=dict,
        description="Optional per-field inheritance modes ('inherit' | 'extend' | 'override').",
    )

    @field_validator("inheritance_modes", mode="before")
    @classmethod
    def _validate_inheritance_modes(
        cls, v: dict[str, str] | None
    ) -> dict[str, str]:
        return normalize_inheritance_modes(v)

    @model_validator(mode="after")
    def _validate_sub_guideline_options(self) -> "FinalizeUploadDto":
        if self.inheritance_modes and self.parent_guideline_id is None:
            raise ValueError("inheritance_modes requires parent_guideline_id.")
        if (
            self.parent_guideline_id is not None
            and self.replace_guideline_id is not None
            and self.parent_guideline_id == self.replace_guideline_id
        ):
            raise ValueError(
                "A brand guideline cannot be both replaced and used as the parent."
            )
        return self
