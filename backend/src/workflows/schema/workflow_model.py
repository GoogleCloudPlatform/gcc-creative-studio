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

from collections.abc import Mapping
import datetime
from enum import Enum
from typing import (
    Annotated,
    Any,
    Generic,
    Literal,
    TypeVar,
    Union,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    field_validator,
    model_validator,
)
from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.brand_guidelines.dto.brand_guideline_asset_dto import (
    validate_brand_reference_fields,
)
from src.common.base_dto import (
    RETIRED_TEXT_MODEL_REPLACEMENTS,
    BaseDto,
    normalize_retired_text_model,
)
from src.common.base_repository import BaseStringDocument
from src.database import Base
from src.workflows.step_state_keys import validate_step_id_chars


class NodeTypes(str, Enum):
    """Defines the types of steps available in the workflow."""

    USER_INPUT = "user_input"
    GENERATE_TEXT = "generate_text"
    GENERATE_VIDEO = "generate_video"
    CROP_IMAGE = "crop_image"
    GENERATE_AUDIO = "generate_audio"
    IMAGE = "image"
    LOOP = "loop"


# =========================================
# Step Components & References
# =========================================


class SourceMediaItemLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mediaItemId: int
    mediaIndex: int
    role: str


class ReferenceMediaOrAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previewUrl: str
    sourceAssetId: int | None = None
    sourceMediaItem: SourceMediaItemLink | None = None


class StepOutputReference(BaseModel):
    """Reference to an output from a previous step."""

    model_config = ConfigDict(extra="forbid")
    step: str
    output: str


# Media Gallery folder id: a positive JSON number only (no string coercion).
FolderId = Annotated[int, Field(strict=True, gt=0)]


# =========================================
# 1. Define Type Variables for Generics
# =========================================
# These act as placeholders that must be filled with types that inherit from BaseModel
InputT = TypeVar("InputT", bound=BaseModel)
SettingsT = TypeVar("SettingsT", bound=BaseModel)


# =========================================
# 2. Generic Base Step
# =========================================
class StepStatusEnum(str, Enum):
    """Defines the execution state of an individual step."""

    IDLE = "idle"  # Default state in template / before run starts
    PENDING = "pending"  # Run started, but this step hasn't started yet
    RUNNING = "running"  # Currently executing
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"  # Useful for conditional workflows later on


class Point(BaseDto):
    """Represents 2D coordinates for a step node on the workflow canvas."""

    x: float
    y: float


class BaseStep(BaseDto, Generic[InputT, SettingsT]):
    """Abstract-like base step.
    It defines that every step MUST have 'inputs' and 'settings',
    but their exact types (InputT, SettingsT) are determined by the subclass.
    """

    step_id: str
    position: Point = Field(default_factory=lambda: Point(x=100.0, y=100.0))
    collapsed: bool = Field(default=False)

    # --- Execution State ---
    # These fields are populated during a Workflow Run.
    status: StepStatusEnum = Field(default=StepStatusEnum.IDLE)
    error: str | None = None  # To store error messages if status == FAILED
    started_at: datetime.datetime | None = None
    completed_at: datetime.datetime | None = None

    outputs: dict[str, Any] = Field(default_factory=dict)

    # --- Definition ---
    inputs: InputT
    settings: SettingsT

    @field_validator("step_id")
    @classmethod
    def _reject_iteration_separator(cls, value: str) -> str:
        """'#' is reserved for '<step_id>#<iteration>' step state keys."""
        return validate_step_id_chars(value)


# =========================================
# Specific Steps (filling in the generics)
# =========================================


WorkflowInputItem = Union[
    StepOutputReference,
    ReferenceMediaOrAsset,
    int,
    list[StepOutputReference | ReferenceMediaOrAsset | int],
]


# --- User Input ---
class UserInputInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserInputDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    name: str
    type: str


class UserInputSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definitions: list[UserInputDefinition] = Field(default_factory=list)


# We inherit from BaseStep and pass in the concrete types for [InputT, SettingsT]
class UserInputStep(BaseStep[UserInputInputs, UserInputSettings]):
    type: Literal[NodeTypes.USER_INPUT] = NodeTypes.USER_INPUT
    inputs: UserInputInputs = Field(default_factory=UserInputInputs)
    settings: UserInputSettings = Field(default_factory=UserInputSettings)


# --- Generate Text ---
class GenerateTextInputs(BaseModel):
    model_config = ConfigDict(extra="allow")
    prompt: StepOutputReference | str
    input_images: WorkflowInputItem | None = None
    input_videos: WorkflowInputItem | None = None


class GenerateTextSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    temperature: float
    google_search: bool = False
    brand_guidelines: bool = False
    brand_guideline_id: PositiveInt | None = None

    @field_validator("model", mode="before")
    @classmethod
    def normalize_model(cls, value: Any) -> Any:
        if isinstance(value, (str, Enum)):
            return normalize_retired_text_model(value)
        return value

    @model_validator(mode="after")
    def _validate_brand_guideline_pin(self) -> "GenerateTextSettings":
        if self.brand_guideline_id is not None and not self.brand_guidelines:
            raise ValueError(
                "brand_guideline_id requires brand_guidelines=True."
            )
        return self


class GenerateTextStep(BaseStep[GenerateTextInputs, GenerateTextSettings]):
    type: Literal[NodeTypes.GENERATE_TEXT] = NodeTypes.GENERATE_TEXT
    # We must redeclare them here for Pydantic to know *exactly* which model to use for validation at runtime
    inputs: GenerateTextInputs
    settings: GenerateTextSettings


# --- Generate Video ---
class GenerateVideoInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: StepOutputReference | str
    input_images: WorkflowInputItem | None = None
    input_video: WorkflowInputItem | None = None
    input_audio: WorkflowInputItem | None = None
    start_frame: WorkflowInputItem | None = None
    end_frame: WorkflowInputItem | None = None
    source_video: WorkflowInputItem | None = None
    # Gallery folder for the generated media; None means the root folder.
    output_folder: StepOutputReference | FolderId | None = None


class GenerateVideoSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    brand_guidelines: bool = False
    brand_guideline_id: PositiveInt | None = None
    include_brand_reference_assets: bool = False
    brand_asset_ids: (
        Annotated[list[PositiveInt], Field(max_length=24)] | None
    ) = None
    aspect_ratio: str = "16:9"
    duration_seconds: int = 8
    input_mode: str | None = None
    resolution: Literal["1K", "2K", "4K"] = "1K"

    @model_validator(mode="after")
    def _validate_brand_guideline_pin(self) -> "GenerateVideoSettings":
        self.brand_asset_ids = validate_brand_reference_fields(
            use_brand_guidelines=self.brand_guidelines,
            brand_guideline_id=self.brand_guideline_id,
            include_brand_reference_assets=self.include_brand_reference_assets,
            brand_asset_ids=self.brand_asset_ids,
            guidelines_field_name="brand_guidelines",
        )
        return self


class GenerateVideoStep(BaseStep[GenerateVideoInputs, GenerateVideoSettings]):
    type: Literal[NodeTypes.GENERATE_VIDEO] = NodeTypes.GENERATE_VIDEO
    inputs: GenerateVideoInputs
    settings: GenerateVideoSettings


# --- Generate Audio ---
class GenerateAudioInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: StepOutputReference | str
    # Gallery folder for the generated media; None means the root folder.
    output_folder: StepOutputReference | FolderId | None = None


class GenerateAudioSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    brand_guidelines: bool = False
    brand_guideline_id: PositiveInt | None = None
    voice_name: str | None = None
    language_code: str | None = None
    negative_prompt: str | None = None
    seed: int | None = None

    @field_validator("seed", mode="before")
    @classmethod
    def empty_string_to_none(cls, v: Any) -> int | None:
        if v == "":
            return None
        return v

    @model_validator(mode="after")
    def _validate_brand_guideline_pin(self) -> "GenerateAudioSettings":
        if self.brand_guideline_id is not None and not self.brand_guidelines:
            raise ValueError(
                "brand_guideline_id requires brand_guidelines=True."
            )
        return self


class GenerateAudioStep(BaseStep[GenerateAudioInputs, GenerateAudioSettings]):
    type: Literal[NodeTypes.GENERATE_AUDIO] = NodeTypes.GENERATE_AUDIO
    inputs: GenerateAudioInputs
    settings: GenerateAudioSettings


# --- Image (Unified) ---
class ImageInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Text to Image / Edit Image inputs
    prompt: StepOutputReference | str | None = None
    input_images: WorkflowInputItem | None = None

    # Upscale Image input
    input_image: WorkflowInputItem | None = None

    # Virtual Try-On inputs
    model_image: WorkflowInputItem | None = None
    top_image: WorkflowInputItem | None = None
    bottom_image: WorkflowInputItem | None = None
    dress_image: WorkflowInputItem | None = None
    shoes_image: WorkflowInputItem | None = None

    # Gallery folder for the generated media (all modes); None means root.
    output_folder: StepOutputReference | FolderId | None = None


class ImageSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str = "generate_image"
    model: str | None = "gemini-3.1-flash-image"
    aspect_ratio: str | None = "1:1"
    brand_guidelines: bool = False
    brand_guideline_id: PositiveInt | None = None
    apply_brand_style_on_edit: bool = False
    include_brand_reference_assets: bool = False
    brand_asset_ids: (
        Annotated[list[PositiveInt], Field(max_length=24)] | None
    ) = None
    resolution: Literal["1K", "2K", "4K"] = "1K"
    upscale_factor: Literal["x2", "x3", "x4"] = "x2"
    enhance_input_image: bool = False
    image_preservation_factor: float | None = None

    @model_validator(mode="after")
    def _validate_brand_guideline_pin(self) -> "ImageSettings":
        self.brand_asset_ids = validate_brand_reference_fields(
            use_brand_guidelines=self.brand_guidelines,
            brand_guideline_id=self.brand_guideline_id,
            include_brand_reference_assets=self.include_brand_reference_assets,
            brand_asset_ids=self.brand_asset_ids,
            apply_brand_style_on_edit=self.apply_brand_style_on_edit,
            guidelines_field_name="brand_guidelines",
        )
        return self


class ImageStep(BaseStep[ImageInputs, ImageSettings]):
    type: Literal[NodeTypes.IMAGE] = NodeTypes.IMAGE
    inputs: ImageInputs = Field(default_factory=ImageInputs)
    settings: ImageSettings = Field(default_factory=ImageSettings)


# --- Loop ---
LoopMode = Literal["folder", "text_input", "linked_items"]
LoopItemType = Literal["image", "video", "audio"]


class LoopInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Comma-separated items (text_input mode): fixed text or a reference.
    items_text: StepOutputReference | str | None = None
    # Linked Items mode: upstream media output references and Media Gallery
    # picks (same values as the other media inputs), in iteration order.
    linked_items: WorkflowInputItem | None = None
    # Loop-closing back-edge from the last step of the loop body.
    loop_ending: StepOutputReference | None = None
    # Folder mode: the Media Gallery folder (id) or a link to a Folder
    # parameter. Never the root folder.
    folder: StepOutputReference | FolderId | None = None


class LoopSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: LoopMode = "folder"
    item_type: LoopItemType = "image"


class LoopStep(BaseStep[LoopInputs, LoopSettings]):
    type: Literal[NodeTypes.LOOP] = NodeTypes.LOOP
    inputs: LoopInputs = Field(default_factory=LoopInputs)
    settings: LoopSettings = Field(default_factory=LoopSettings)


# =========================================
# Legacy Step Translation Helper
# =========================================


def translate_legacy_step(raw_step: dict | Any) -> dict | Any:
    """Translates legacy image step dictionaries into unified ImageStep format."""
    if not isinstance(raw_step, dict):
        if isinstance(raw_step, BaseModel):
            raw_step = raw_step.model_dump(by_alias=True)
        else:
            return raw_step

    step_type = raw_step.get("type")
    if step_type in (
        "generate_image",
        "edit_image",
        "upscale_image",
        "virtual_try_on",
    ):
        raw_inputs = raw_step.get("inputs") or {}
        if isinstance(raw_inputs, BaseModel):
            raw_inputs = raw_inputs.model_dump(by_alias=True)
        raw_settings = raw_step.get("settings") or {}
        if isinstance(raw_settings, BaseModel):
            raw_settings = raw_settings.model_dump(by_alias=True)

        new_settings = dict(raw_settings)
        new_inputs = dict(raw_inputs)

        if step_type == "generate_image":
            new_settings.setdefault("mode", "generate_image")
            new_settings.setdefault("model", "gemini-3.1-flash-image")
            new_settings.setdefault("aspect_ratio", "1:1")
        elif step_type == "edit_image":
            new_settings.setdefault("mode", "edit_image")
            new_settings.setdefault("model", "gemini-2.5-flash-image")
            new_settings.setdefault("aspect_ratio", "1:1")
        elif step_type == "upscale_image":
            new_settings.setdefault("mode", "upscale_image")
            new_settings.setdefault("upscale_factor", "x2")
        elif step_type == "virtual_try_on":
            new_settings.setdefault("mode", "virtual_try_on")

        raw_outputs = raw_step.get("outputs")
        new_outputs = {}
        if isinstance(raw_outputs, dict):
            img_val = (
                raw_outputs.get("generated_image")
                or raw_outputs.get("edited_image")
                or raw_outputs.get("upscaled_image")
                or raw_outputs.get("image_output")
            )
            if img_val is not None:
                new_outputs = {"generated_image": img_val}
            else:
                new_outputs = raw_outputs

        translated = {
            **raw_step,
            "type": NodeTypes.IMAGE.value,
            "settings": new_settings,
            "inputs": new_inputs,
            "outputs": new_outputs,
        }
        return translated

    if step_type == NodeTypes.GENERATE_TEXT.value:
        raw_settings = raw_step.get("settings")
        if isinstance(raw_settings, BaseModel):
            settings_dict = raw_settings.model_dump(by_alias=True)
        elif isinstance(raw_settings, dict):
            settings_dict = raw_settings
        else:
            return raw_step
        model_val = settings_dict.get("model")
        model_key = (
            model_val.value
            if isinstance(model_val, Enum)
            else model_val if isinstance(model_val, str) else None
        )
        if model_key in RETIRED_TEXT_MODEL_REPLACEMENTS:
            return {
                **raw_step,
                "settings": {
                    **settings_dict,
                    "model": normalize_retired_text_model(model_key),
                },
            }

    return raw_step


# =========================================
# Workflow Step Union
# =========================================

WorkflowStepUnion = Union[
    UserInputStep,
    GenerateTextStep,
    GenerateVideoStep,
    GenerateAudioStep,
    ImageStep,
    LoopStep,
]

# Discriminated union based on the 'type' field in each step
WorkflowStep = Annotated[WorkflowStepUnion, Field(discriminator="type")]

_PERSISTED_STEP_SCHEMAS: dict[
    str, tuple[type[BaseModel], type[BaseModel], type[BaseModel]]
] = {
    NodeTypes.USER_INPUT.value: (
        UserInputStep,
        UserInputInputs,
        UserInputSettings,
    ),
    NodeTypes.GENERATE_TEXT.value: (
        GenerateTextStep,
        GenerateTextInputs,
        GenerateTextSettings,
    ),
    NodeTypes.GENERATE_VIDEO.value: (
        GenerateVideoStep,
        GenerateVideoInputs,
        GenerateVideoSettings,
    ),
    NodeTypes.GENERATE_AUDIO.value: (
        GenerateAudioStep,
        GenerateAudioInputs,
        GenerateAudioSettings,
    ),
    NodeTypes.IMAGE.value: (ImageStep, ImageInputs, ImageSettings),
    NodeTypes.LOOP.value: (LoopStep, LoopInputs, LoopSettings),
}


def _allowed_field_keys(model_cls: type[BaseModel]) -> set[str]:
    keys: set[str] = set()
    alias_gen = model_cls.model_config.get("alias_generator")
    for fname, finfo in model_cls.model_fields.items():
        keys.add(fname)
        if finfo.alias:
            keys.add(finfo.alias)
        if isinstance(finfo.validation_alias, str):
            keys.add(finfo.validation_alias)
        if callable(alias_gen):
            keys.add(alias_gen(fname))
    return keys


def _filter_model_dict(
    raw: Mapping[str, Any], model_cls: type[BaseModel]
) -> dict[str, Any]:
    allowed = _allowed_field_keys(model_cls)
    return {k: v for k, v in raw.items() if k in allowed}


def _sanitize_input_item(value: Any) -> Any:
    if isinstance(value, list):
        return [_sanitize_input_item(el) for el in value]
    if isinstance(value, Mapping):
        if "step" in value and "output" in value:
            return _filter_model_dict(value, StepOutputReference)
        if "previewUrl" in value or "preview_url" in value:
            cleaned = _filter_model_dict(value, ReferenceMediaOrAsset)
            smi = cleaned.get("sourceMediaItem")
            if isinstance(smi, Mapping):
                cleaned["sourceMediaItem"] = _filter_model_dict(
                    smi, SourceMediaItemLink
                )
            return cleaned
        if "mediaItemId" in value or "media_item_id" in value:
            return _filter_model_dict(value, SourceMediaItemLink)
    return value


def _sanitize_persisted_step(raw_step: Any) -> Any:
    if not isinstance(raw_step, Mapping):
        return raw_step
    schema_tuple = _PERSISTED_STEP_SCHEMAS.get(str(raw_step.get("type") or ""))
    if schema_tuple is None:
        return raw_step
    step_cls, inputs_cls, settings_cls = schema_tuple
    cleaned = _filter_model_dict(raw_step, step_cls)
    if isinstance(cleaned.get("position"), Mapping):
        cleaned["position"] = _filter_model_dict(cleaned["position"], Point)
    if isinstance(cleaned.get("settings"), Mapping):
        settings_clean = _filter_model_dict(cleaned["settings"], settings_cls)
        if settings_cls is UserInputSettings and isinstance(
            settings_clean.get("definitions"), list
        ):
            settings_clean["definitions"] = [
                (
                    _filter_model_dict(d, UserInputDefinition)
                    if isinstance(d, Mapping)
                    else d
                )
                for d in settings_clean["definitions"]
            ]
        cleaned["settings"] = settings_clean
    if isinstance(cleaned.get("inputs"), Mapping):
        inputs_src = (
            dict(cleaned["inputs"])
            if inputs_cls is GenerateTextInputs
            else _filter_model_dict(cleaned["inputs"], inputs_cls)
        )
        cleaned["inputs"] = {
            k: _sanitize_input_item(val) for k, val in inputs_src.items()
        }
    return cleaned


# =========================================
# Workflow Models
# =========================================


class WorkflowRunStatusEnum(str, Enum):
    """Defines the states for a long-running generation Workflow *run*.

    There is no ``FAILED`` run status: every unrecovered failure parks the
    run in ``NEEDS_ATTENTION`` with its completed steps preserved.
    """

    QUEUED = "queued"
    RUNNING = "running"
    # Short-lived: set by the failure callback, then classified.
    STEP_FAILED = "step_failed"
    NEEDS_ATTENTION = "needs_attention"
    COMPLETED = "completed"
    CANCELED = "canceled"


class Workflow(Base):
    """SQLAlchemy model for the 'workflows' table."""

    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(nullable=False)
    description: Mapped[str | None] = mapped_column(nullable=True)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        insert_default=func.now(),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        insert_default=func.now(),
        onupdate=func.now(),
        server_default=func.now(),
    )


class WorkflowBase(BaseModel):
    """Base model with fields common to both creating and representing a workflow."""

    name: str
    description: str | None = None
    steps: list[WorkflowStep]

    @field_validator("steps", mode="before")
    @classmethod
    def translate_legacy_steps(cls, v: Any) -> Any:
        if isinstance(v, list):
            translated = [translate_legacy_step(step) for step in v]
            if not issubclass(cls, BaseDto):
                return [_sanitize_persisted_step(step) for step in translated]
            return translated
        return v


class WorkflowModel(BaseStringDocument, WorkflowBase):
    """The editable workflow *definition* (template).
    This is what the user edits in the UI.
    """

    user_id: int


class WorkflowCreateDto(WorkflowBase, BaseDto):
    """DTO for creating a new workflow. Inherits fields from WorkflowBase."""


class WorkflowValidateDto(WorkflowBase, BaseDto):
    """DTO for validating a workflow structure without persistence."""


class WorkflowValidationResponseDto(BaseModel):
    """Response model for workflow validation."""

    valid: bool = True
    message: str = "Workflow structure is valid."


class WorkflowExecuteDto(BaseModel):
    args: dict[str, Any]
