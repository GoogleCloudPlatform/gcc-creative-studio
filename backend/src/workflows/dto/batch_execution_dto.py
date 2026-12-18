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

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.common.base_dto import BaseDto


class BatchExecutionItemDto(BaseModel):
    """Represents a single row of execution arguments."""

    model_config = ConfigDict(extra="forbid")

    row_index: int = Field(
        ...,
        description="The original index from the CSV for tracking",
    )
    args: dict[str, Any] = Field(
        ...,
        description="The input arguments for this execution",
    )


class BatchExecutionRequestDto(BaseDto):
    """Request DTO for batch execution."""

    items: list[BatchExecutionItemDto] = Field(
        ...,
        description="List of items to execute",
    )


class BatchItemResultDto(BaseModel):
    """Result of a single batch item submission."""

    row_index: int
    run_id: str | None = None
    execution_id: str | None = None
    status: str = Field(..., description="SUCCESS or FAILED")
    run_status: str | None = None
    queue_reason: str | None = None
    error: str | None = None


class BatchExecutionResponseDto(BaseDto):
    """Response DTO for batch execution."""

    results: list[BatchItemResultDto]
    batch_id: str | None = Field(
        default=None,
        description="Batch shared by the queued runs; None when no row queued",
    )
