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
"""Tests for Workflow Service."""


import datetime
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from src.users.user_model import UserModel
from src.workflows.schema.workflow_model import (
    GenerateTextInputs,
    GenerateTextSettings,
    GenerateTextStep,
    ImageInputs,
    ImageSettings,
    ImageStep,
    NodeTypes,
    StepOutputReference,
    StepStatusEnum,
    UserInputStep,
    WorkflowCreateDto,
    WorkflowModel,
)
from src.workflows.schema.workflow_run_model import (
    QueueReasonEnum,
    StepState,
    WorkflowRunModel,
    WorkflowRunStatusEnum,
)
from src.workflows.workflow_service import (
    WorkflowConflictError,
    WorkflowService,
)


@pytest.fixture(name="mock_workflow_repo")
def fixture_mock_workflow_repo():
    repo = AsyncMock()
    repo.create = AsyncMock()
    repo.get_by_id = AsyncMock()
    repo.update = AsyncMock()
    repo.delete = AsyncMock()
    return repo


@pytest.fixture(name="mock_run_repo")
def fixture_mock_run_repo():
    repo = AsyncMock()
    repo.create = AsyncMock(side_effect=lambda model: model)
    repo.get_by_id = AsyncMock()
    repo.update = AsyncMock()
    repo.count_active_by_workflow = AsyncMock(return_value=0)
    repo.list_by_workflow = AsyncMock(return_value=([], 0))
    repo.compute_queue_positions = AsyncMock(return_value={})
    return repo


@pytest.fixture(name="mock_folder_repo")
def fixture_mock_folder_repo():
    repo = AsyncMock()
    repo.get_folder_by_id = AsyncMock(return_value=None)
    repo.resolve_folder_path = AsyncMock(return_value=None)
    return repo


@pytest.fixture(name="mock_workspace_auth")
def fixture_mock_workspace_auth():
    auth = AsyncMock()
    auth.authorize = AsyncMock()
    return auth


@pytest.fixture(name="workflow_service")
def fixture_workflow_service(
    mock_workflow_repo, mock_run_repo, mock_folder_repo, mock_workspace_auth
):
    # Pass None for source_asset_service for now as it's not used in basic tests
    return WorkflowService(
        workflow_repository=mock_workflow_repo,
        workflow_run_repository=mock_run_repo,
        source_asset_service=MagicMock(),
        folder_repository=mock_folder_repo,
        workspace_auth=mock_workspace_auth,
    )


@pytest.fixture(name="sample_user")
def fixture_sample_user():
    return UserModel(
        id=1, email="test@example.com", name="Test User", roles=["user"]
    )


@pytest.fixture(name="sample_workflow_model")
def fixture_sample_workflow_model():
    return WorkflowModel(
        id="id-1234",
        user_id=1,
        name="Test Workflow",
        description="A test workflow",
        steps=[
            GenerateTextStep(
                step_id="step_1",
                type=NodeTypes.GENERATE_TEXT,
                inputs=GenerateTextInputs(prompt="Hello World"),
                settings=GenerateTextSettings(
                    model="gemini-1.5", temperature=0.7
                ),
            ),
        ],
    )


@pytest.fixture(name="sample_workflow_create_dto")
def fixture_sample_workflow_create_dto():
    return WorkflowCreateDto(
        name="Test Workflow",
        description="A test workflow",
        steps=[
            GenerateTextStep(
                step_id="step_1",
                type=NodeTypes.GENERATE_TEXT,
                inputs=GenerateTextInputs(prompt="Hello World"),
                settings=GenerateTextSettings(
                    model="gemini-1.5", temperature=0.7
                ),
            ),
        ],
    )


class TestWorkflowServiceConfig:
    """Tests for basic workflow generation logic."""

    @staticmethod
    def _find_step(steps: list[dict], name: str) -> dict:
        for entry in steps:
            if name in entry:
                return entry[name]
        raise KeyError(name)

    def test_generate_workflow_yaml(
        self, workflow_service, sample_workflow_model
    ):
        from src.config.config_service import config_service

        config_service.WORKFLOWS_LOCATION = "us-central1"

        yaml_output = workflow_service._generate_workflow_yaml(
            sample_workflow_model
        )

        # Parse YAML to verify structure
        parsed = yaml.safe_load(yaml_output)

        assert "main" in parsed
        assert "is_transient" in parsed
        assert "params" in parsed["main"]
        assert "steps" in parsed["main"]

        main_steps = parsed["main"]["steps"]
        run_steps = self._find_step(main_steps, "run_steps")
        try_steps = run_steps["try"]["steps"]
        step_1 = self._find_step(try_steps, "step_1")["try"]
        assert step_1["call"] == "http.post"
        assert "args" in step_1
        assert "url" in step_1["args"]
        assert "body" in step_1["args"]
        assert step_1["args"]["body"]["step_id"] == "step_1"
        assert step_1["args"]["body"]["run_id"] == "${run_id}"

    def test_generate_workflow_yaml_with_image_step(self, workflow_service):
        from src.config.config_service import config_service

        config_service.WORKFLOWS_LOCATION = "us-central1"

        workflow_model = WorkflowModel(
            id="id-img-wf",
            user_id=1,
            name="Image Workflow",
            description="Workflow with Image step",
            steps=[
                ImageStep(
                    step_id="image_step_1",
                    type=NodeTypes.IMAGE,
                    inputs=ImageInputs(prompt="A futuristic flying car"),
                    settings=ImageSettings(
                        mode="generate_image",
                        model="gemini-3.1-flash-image",
                        aspect_ratio="16:9",
                    ),
                ),
            ],
        )

        yaml_output = workflow_service._generate_workflow_yaml(workflow_model)
        parsed = yaml.safe_load(yaml_output)

        main_steps = parsed["main"]["steps"]
        try_steps = self._find_step(main_steps, "run_steps")["try"]["steps"]
        image_step = self._find_step(try_steps, "image_step_1")["try"]
        assert image_step["call"] == "http.post"
        assert image_step["args"]["url"].endswith("/image")
        assert image_step["args"]["body"]["config"]["mode"] == "generate_image"

    def test_generate_workflow_yaml_with_generate_text_dynamic_variables(
        self, workflow_service
    ):
        from src.config.config_service import config_service

        config_service.WORKFLOWS_LOCATION = "us-central1"

        workflow_model = WorkflowModel(
            id="id-text-vars-wf",
            user_id=1,
            name="Text Variables Workflow",
            description="Workflow with Generate Text step using dynamic prompt variables",
            steps=[
                GenerateTextStep(
                    step_id="step_gen_text",
                    type=NodeTypes.GENERATE_TEXT,
                    inputs=GenerateTextInputs(
                        prompt="Create an image of a <animal> wearing a <outfit>",
                        animal="cat",
                        outfit=StepOutputReference(
                            step="step_outfit_source",
                            output="generated_text",
                        ),
                    ),
                    settings=GenerateTextSettings(
                        model="gemini-3-flash-preview",
                        temperature=0.7,
                    ),
                ),
            ],
        )

        yaml_output = workflow_service._generate_workflow_yaml(workflow_model)
        parsed = yaml.safe_load(yaml_output)

        main_steps = parsed["main"]["steps"]
        try_steps = self._find_step(main_steps, "run_steps")["try"]["steps"]
        step_entry = self._find_step(try_steps, "step_gen_text")["try"]
        assert step_entry["call"] == "http.post"
        assert step_entry["args"]["url"].endswith("/generate_text")
        inputs_body = step_entry["args"]["body"]["inputs"]
        assert (
            inputs_body["prompt"]
            == "Create an image of a <animal> wearing a <outfit>"
        )
        assert inputs_body["animal"] == "cat"
        assert (
            inputs_body["outfit"] == "${step_outfit_source_out.generated_text}"
        )


class TestCreateWorkflow:
    """Tests for create_workflow method."""

    @pytest.mark.anyio
    @patch("src.workflows.workflow_service.workflows_v1.WorkflowsClient")
    async def test_create_workflow_success(
        self,
        mock_client_class,
        workflow_service,
        mock_workflow_repo,
        sample_workflow_create_dto,
        sample_user,
    ):
        # Mock GCP Client
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.result.return_value = MagicMock()
        mock_client.create_workflow.return_value = mock_operation

        # Mock DB Repo
        mock_workflow_repo.create.return_value = WorkflowModel(
            id="id-123",
            user_id=1,
            name="Test",
            steps=sample_workflow_create_dto.steps,
        )

        result = await workflow_service.create_workflow(
            sample_workflow_create_dto,
            sample_user,
        )

        assert result.id == "id-123"
        mock_workflow_repo.create.assert_called_once()
        mock_client.create_workflow.assert_called_once()

    @pytest.mark.anyio
    @patch("src.workflows.workflow_service.workflows_v1.WorkflowsClient")
    async def test_create_workflow_gcp_failure_rollback(
        self,
        mock_client_class,
        workflow_service,
        mock_workflow_repo,
        sample_workflow_create_dto,
        sample_user,
    ):
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.create_workflow.side_effect = Exception("GCP Error")

        created_model = WorkflowModel(
            id="id-123",
            user_id=1,
            name="Test",
            steps=sample_workflow_create_dto.steps,
        )
        mock_workflow_repo.create.return_value = created_model

        with pytest.raises(Exception) as exc_info:
            await workflow_service.create_workflow(
                sample_workflow_create_dto,
                sample_user,
            )

        assert "GCP Error" in str(exc_info.value)
        mock_workflow_repo.create.assert_called_once()
        # Verify rollback (deletion) called
        mock_workflow_repo.delete.assert_called_once_with("id-123")


class TestExecuteWorkflow:
    """Tests for execute_workflow / submit_run methods."""

    @pytest.mark.anyio
    async def test_execute_workflow_success(
        self,
        workflow_service,
        mock_run_repo,
        sample_workflow_model,
        sample_user,
    ):
        workflow_service.get_by_id = AsyncMock(
            return_value=sample_workflow_model
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        dispatched: list[tuple[str, int | None]] = []
        workflow_service._dispatch_hook = (
            lambda trigger, uid: dispatched.append((trigger, uid))
        )

        args = {"workspace_id": "1", "user_token": "should-be-stripped"}

        run = await workflow_service.execute_workflow(
            workflow_id="id-123",
            args=args,
            user=sample_user,
        )

        assert isinstance(run, WorkflowRunModel)
        assert run.workflow_id == "id-123"
        assert run.status == WorkflowRunStatusEnum.QUEUED
        assert run.queue_reason == QueueReasonEnum.WAITING_FOR_SLOT
        assert "user_token" not in run.input_args
        assert "step_1" in run.step_states
        workflow_service.get_by_id.assert_called_once_with("id-123")
        # Healed before the run is queued, i.e. before the dispatcher
        # creates the GCP execution.
        workflow_service._ensure_gcp_workflow_is_current.assert_awaited_once_with(
            sample_workflow_model
        )
        mock_run_repo.create.assert_called_once()
        assert dispatched == [("submit", sample_user.id)]

    @pytest.mark.anyio
    async def test_submit_run_skips_heal_when_disabled(
        self,
        workflow_service,
        mock_run_repo,
        sample_workflow_model,
        sample_user,
    ):
        workflow_service.get_by_id = AsyncMock(
            return_value=sample_workflow_model
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        dispatched: list[tuple[str, int | None]] = []
        workflow_service._dispatch_hook = (
            lambda trigger, uid: dispatched.append((trigger, uid))
        )

        run = await workflow_service.submit_run(
            workflow_id="id-123",
            args={},
            user=sample_user,
            trigger_dispatch=False,
            ensure_current=False,
        )

        assert run.status == WorkflowRunStatusEnum.QUEUED
        mock_run_repo.create.assert_called_once()
        workflow_service._ensure_gcp_workflow_is_current.assert_not_awaited()
        assert dispatched == []


class TestGetExecutionDetails:
    """Tests for DB-only get_run_details method."""

    @pytest.mark.anyio
    async def test_get_execution_details_success(
        self,
        workflow_service,
        mock_run_repo,
        sample_workflow_model,
    ):
        now = datetime.datetime(2026, 6, 15, 12, 0, 0, tzinfo=datetime.UTC)
        run = WorkflowRunModel(
            id="e-123",
            workflow_id="id-123",
            user_id=1,
            workspace_id=1,
            status=WorkflowRunStatusEnum.COMPLETED,
            started_at=now,
            completed_at=now,
            workflow_snapshot=sample_workflow_model.model_dump(mode="json"),
            input_args={"arg1": "val1"},
            step_states={
                "step_1": StepState(
                    status=StepStatusEnum.COMPLETED,
                    outputs={"generated_text": "hello world"},
                    started_at=now,
                    completed_at=now,
                )
            },
        )
        mock_run_repo.get_by_id.return_value = run

        details = await workflow_service.get_run_details(
            workflow_id="id-123",
            run_id="e-123",
            user_id=1,
        )

        assert details is not None
        assert details.status == WorkflowRunStatusEnum.COMPLETED
        assert len(details.step_entries) > 0
        step_1_entry = next(
            e for e in details.step_entries if e["step_id"] == "step_1"
        )
        assert step_1_entry["state"] == "STATE_SUCCEEDED"
        assert "step_outputs" not in step_1_entry
        assert step_1_entry["history"][0]["step_outputs"] == {
            "generated_text": "hello world"
        }

        # Non-owner or empty step_states
        assert (
            await workflow_service.get_run_details(
                workflow_id="id-123", run_id="e-123", user_id=999
            )
            is None
        )
        empty_run = run.model_copy(update={"step_states": {}})
        mock_run_repo.get_by_id.return_value = empty_run
        empty_details = await workflow_service.get_run_details(
            workflow_id="id-123", run_id="e-123", user_id=1
        )
        assert empty_details is not None
        assert empty_details.step_entries == []

    @pytest.mark.anyio
    async def test_get_execution_details_image_step_filtering(
        self,
        workflow_service,
        mock_run_repo,
    ):
        from src.workflows.schema.workflow_model import (
            UserInputInputs,
            UserInputSettings,
            UserInputStep,
        )

        image_workflow = WorkflowModel(
            id="wf-image",
            user_id=1,
            name="Image Workflow",
            description="Test image mode filtering",
            steps=[
                UserInputStep(
                    step_id="user_input",
                    type=NodeTypes.USER_INPUT,
                    inputs=UserInputInputs(),
                    settings=UserInputSettings(),
                ),
                ImageStep(
                    step_id="img_step",
                    type=NodeTypes.IMAGE,
                    inputs=ImageInputs(
                        prompt="A majestic eagle",
                        input_images=None,
                        input_image=None,
                        model_image=None,
                    ),
                    settings=ImageSettings(mode="generate_image"),
                ),
                ImageStep(
                    step_id="upscale_step",
                    type=NodeTypes.IMAGE,
                    inputs=ImageInputs(
                        prompt=None,
                        input_image=555,
                        model_image=None,
                    ),
                    settings=ImageSettings(mode="upscale_image"),
                ),
            ],
        )

        now = datetime.datetime(2026, 6, 15, 12, 0, 0, tzinfo=datetime.UTC)
        run = WorkflowRunModel(
            id="e-456",
            workflow_id="wf-image",
            user_id=1,
            status=WorkflowRunStatusEnum.COMPLETED,
            started_at=now,
            workflow_snapshot=image_workflow.model_dump(
                mode="json", by_alias=True
            ),
            input_args={},
            step_states={
                "img_step": StepState(
                    status=StepStatusEnum.COMPLETED,
                    outputs={"generated_image": 111, "image_output": 111},
                ),
                "upscale_step": StepState(
                    status=StepStatusEnum.COMPLETED,
                    outputs={"upscaled_image": 222, "image_output": 222},
                ),
            },
        )
        mock_run_repo.get_by_id.return_value = run

        details = await workflow_service.get_run_details(
            workflow_id="wf-image",
            run_id="e-456",
            user_id=1,
        )

        assert details is not None
        step_entries = details.step_entries
        img_entry = next(e for e in step_entries if e["step_id"] == "img_step")
        upscale_entry = next(
            e for e in step_entries if e["step_id"] == "upscale_step"
        )

        assert img_entry["history"][0]["step_inputs"] == {
            "prompt": "A majestic eagle"
        }
        assert img_entry["history"][0]["step_outputs"] == {
            "generated_image": 111
        }
        assert upscale_entry["history"][0]["step_inputs"] == {
            "input_image": 555
        }
        assert upscale_entry["history"][0]["step_outputs"] == {
            "generated_image": 222
        }

    @pytest.mark.anyio
    async def test_get_execution_details_video_step_reference_resolution(
        self,
        workflow_service,
        mock_run_repo,
    ):
        from src.workflows.schema.workflow_model import (
            GenerateVideoInputs,
            GenerateVideoSettings,
            GenerateVideoStep,
            UserInputInputs,
            UserInputSettings,
            UserInputStep,
        )

        video_workflow = WorkflowModel(
            id="wf-video",
            user_id=1,
            name="Video Workflow",
            description="Test video reference resolution",
            steps=[
                UserInputStep(
                    step_id="user_input",
                    type=NodeTypes.USER_INPUT,
                    inputs=UserInputInputs(),
                    settings=UserInputSettings(),
                ),
                GenerateVideoStep(
                    step_id="step_1",
                    type=NodeTypes.GENERATE_VIDEO,
                    inputs=GenerateVideoInputs(
                        prompt="A lion walking in savanna",
                    ),
                    settings=GenerateVideoSettings(
                        model="veo-3.1-generate-001",
                        brand_guidelines=False,
                        aspect_ratio="16:9",
                    ),
                ),
                GenerateVideoStep(
                    step_id="step_2",
                    type=NodeTypes.GENERATE_VIDEO,
                    inputs=GenerateVideoInputs(
                        prompt="add an elephant here",
                        input_video=StepOutputReference(
                            step="step_1", output="generated_video"
                        ),
                    ),
                    settings=GenerateVideoSettings(
                        model="veo-3.1-generate-001",
                        input_mode="Ingredients to Video",
                        brand_guidelines=False,
                        aspect_ratio="16:9",
                    ),
                ),
            ],
        )

        now = datetime.datetime(2026, 6, 15, 12, 0, 0, tzinfo=datetime.UTC)
        run = WorkflowRunModel(
            id="e-789",
            workflow_id="wf-video",
            user_id=1,
            status=WorkflowRunStatusEnum.COMPLETED,
            started_at=now,
            workflow_snapshot=video_workflow.model_dump(
                mode="json", by_alias=True
            ),
            input_args={},
            step_states={
                "step_1": StepState(
                    status=StepStatusEnum.COMPLETED,
                    outputs={"generated_video": 888},
                ),
                "step_2": StepState(
                    status=StepStatusEnum.COMPLETED,
                    outputs={"generated_video": 999},
                ),
            },
        )
        mock_run_repo.get_by_id.return_value = run

        details = await workflow_service.get_run_details(
            workflow_id="wf-video",
            run_id="e-789",
            user_id=1,
        )

        assert details is not None
        step_entries = details.step_entries
        step_2_entry = next(e for e in step_entries if e["step_id"] == "step_2")

        assert step_2_entry["history"][0]["step_inputs"]["input_video"] == 888
        assert (
            step_2_entry["history"][0]["step_inputs"]["prompt"]
            == "add an elephant here"
        )
        assert step_2_entry["history"][0]["step_outputs"] == {
            "generated_video": 999
        }

    @pytest.mark.anyio
    async def test_get_execution_details_resolves_step_output_references(
        self,
        workflow_service,
        mock_run_repo,
    ):
        from src.workflows.schema.workflow_model import (
            UserInputInputs,
            UserInputSettings,
            UserInputStep,
        )

        wf_with_refs = WorkflowModel(
            id="wf-ref-test",
            user_id=1,
            name="Ref Test Workflow",
            description="Test resolving references from user input and steps",
            steps=[
                UserInputStep(
                    step_id="user_input",
                    type=NodeTypes.USER_INPUT,
                    inputs=UserInputInputs(),
                    settings=UserInputSettings(),
                    outputs={
                        "User_Text_Input": {
                            "type": "text",
                            "label": "User Text Input",
                        },
                    },
                ),
                ImageStep(
                    step_id="img_step",
                    type=NodeTypes.IMAGE,
                    inputs=ImageInputs(
                        prompt=StepOutputReference(
                            step="user_input",
                            output="User_Text_Input",
                        ),
                        input_images=None,
                        input_image=None,
                        model_image=None,
                    ),
                    settings=ImageSettings(mode="generate_image"),
                ),
            ],
        )

        now = datetime.datetime(2026, 6, 15, 12, 0, 0, tzinfo=datetime.UTC)
        run = WorkflowRunModel(
            id="e-ref-1",
            workflow_id="wf-ref-test",
            user_id=1,
            status=WorkflowRunStatusEnum.COMPLETED,
            started_at=now,
            workflow_snapshot=wf_with_refs.model_dump(
                mode="json", by_alias=True
            ),
            input_args={
                "User_Text_Input": "A photo of a cyberpunk city at night"
            },
            step_states={
                "img_step": StepState(
                    status=StepStatusEnum.COMPLETED,
                    outputs={"generated_image": 777},
                ),
            },
        )
        mock_run_repo.get_by_id.return_value = run

        details = await workflow_service.get_run_details(
            workflow_id="wf-ref-test",
            run_id="e-ref-1",
            user_id=1,
        )

        assert details is not None
        step_entries = details.step_entries
        img_entry = next(e for e in step_entries if e["step_id"] == "img_step")

        assert img_entry["history"][0]["step_inputs"] == {
            "prompt": "A photo of a cyberpunk city at night",
        }

    @pytest.mark.anyio
    async def test_get_execution_details_resolves_generate_text_prompt_variables(
        self,
        workflow_service,
        mock_run_repo,
    ):
        from src.workflows.schema.workflow_model import (
            UserInputInputs,
            UserInputSettings,
            UserInputStep,
        )

        wf_with_vars = WorkflowModel(
            id="wf-text-vars",
            user_id=1,
            name="Text Variables Test Workflow",
            steps=[
                UserInputStep(
                    step_id="user_input",
                    type=NodeTypes.USER_INPUT,
                    inputs=UserInputInputs(),
                    settings=UserInputSettings(),
                ),
                GenerateTextStep(
                    step_id="text_step",
                    type=NodeTypes.GENERATE_TEXT,
                    inputs=GenerateTextInputs(
                        prompt="create a short story of a <animal> with a <color> hat",
                        animal="cat",
                        color="red",
                    ),
                    settings=GenerateTextSettings(
                        model="gemini-3-flash-preview",
                        temperature=0.7,
                    ),
                ),
            ],
        )

        now = datetime.datetime(2026, 6, 15, 12, 0, 0, tzinfo=datetime.UTC)
        run = WorkflowRunModel(
            id="e-text-1",
            workflow_id="wf-text-vars",
            user_id=1,
            status=WorkflowRunStatusEnum.COMPLETED,
            started_at=now,
            workflow_snapshot=wf_with_vars.model_dump(
                mode="json", by_alias=True
            ),
            input_args={"workspace_id": 1},
            step_states={
                "text_step": StepState(
                    status=StepStatusEnum.COMPLETED,
                    outputs={"generated_text": "Barnaby was a cat..."},
                ),
            },
        )
        mock_run_repo.get_by_id.return_value = run

        details = await workflow_service.get_run_details(
            workflow_id="wf-text-vars",
            run_id="e-text-1",
            user_id=1,
        )

        assert details is not None
        step_entries = details.step_entries
        text_entry = next(
            e for e in step_entries if e["step_id"] == "text_step"
        )

        assert text_entry["history"][0]["step_inputs"] == {
            "prompt": "create a short story of a cat with a red hat",
            "animal": "cat",
            "color": "red",
        }

    def test_interpolate_prompt_variables(self, workflow_service):
        prompt = "Hello <name>, your score is <score>. Missing: <missing>."
        inputs = {
            "name": "Alice",
            "score": 100,
            "extra": "ignored",
        }
        resolved = workflow_service._interpolate_prompt_variables(
            prompt, inputs
        )
        assert resolved == "Hello Alice, your score is 100. Missing: <missing>."

    def test_interpolate_prompt_variables_dict_values(self, workflow_service):
        prompt = "Generated: <gen_text> and Text: <text_only> and Empty: <empty_dict>"
        inputs = {
            "gen_text": {"generated_text": "sample output"},
            "text_only": {"text": "plain output"},
            "empty_dict": {},
        }
        resolved = workflow_service._interpolate_prompt_variables(
            prompt, inputs
        )
        assert (
            resolved
            == "Generated: sample output and Text: plain output and Empty: "
        )


class TestBatchExecuteWorkflow:
    """Tests for batch_execute_workflow method."""

    @pytest.mark.anyio
    async def test_batch_execute_success(
        self, workflow_service, sample_user, sample_workflow_model
    ):
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )

        workflow_service.get_by_id = AsyncMock(
            return_value=sample_workflow_model
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        # Spy on the real submit_run to check the per-row kwargs.
        workflow_service.submit_run = AsyncMock(
            wraps=workflow_service.submit_run
        )
        dispatched: list[tuple[str, int | None]] = []
        workflow_service._dispatch_hook = (
            lambda trigger, uid: dispatched.append((trigger, uid))
        )

        workspace_id = "1"
        batch_dto = BatchExecutionRequestDto(
            items=[
                BatchExecutionItemDto(
                    row_index=0,
                    args={"prompt": "test1", "workspace_id": workspace_id},
                ),
                BatchExecutionItemDto(
                    row_index=1,
                    args={"prompt": "test2", "workspace_id": workspace_id},
                ),
            ],
        )

        response = await workflow_service.batch_execute_workflow(
            workflow_id="id-123",
            batch_dto=batch_dto,
            user=sample_user,
        )

        assert response is not None
        assert len(response.results) == 2
        assert response.results[0].status == "SUCCESS"
        assert response.results[0].run_id is not None
        assert response.results[0].run_status == "queued"
        assert response.results[1].status == "SUCCESS"
        # Single dispatcher trigger at the end of the batch!
        assert dispatched == [("batch_submit", sample_user.id)]

        # Healed exactly once for the whole batch, never per row.
        workflow_service._ensure_gcp_workflow_is_current.assert_awaited_once_with(
            sample_workflow_model
        )
        assert workflow_service.submit_run.await_count == 2
        for call in workflow_service.submit_run.await_args_list:
            assert call.kwargs["ensure_current"] is False
            assert call.kwargs["trigger_dispatch"] is False

    @pytest.mark.anyio
    async def test_batch_execute_gcs_ingestion_success(
        self,
        workflow_service,
        sample_user,
        sample_workflow_model,
    ):
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )

        workflow_service.get_by_id = AsyncMock(
            return_value=sample_workflow_model
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()

        mock_asset = MagicMock()
        mock_asset.id = 100
        workflow_service.source_asset_service.create_from_gcs_uri = AsyncMock(
            return_value=mock_asset,
        )

        from src.workspaces.generation_workspace import GenerationContext

        batch_dto = BatchExecutionRequestDto(
            items=[
                BatchExecutionItemDto(
                    row_index=0,
                    args={"image": "gs://bucket/img.jpg", "workspace_id": "1"},
                ),
            ],
        )

        with patch(
            "src.workflows.workflow_service.resolve_generation_context",
            new=AsyncMock(
                return_value=GenerationContext(
                    output_workspace_id=1,
                    brand_workspace_id=1,
                    resolved_folder_id=None,
                )
            ),
        ):
            response = await workflow_service.batch_execute_workflow(
                workflow_id="id-123",
                batch_dto=batch_dto,
                user=sample_user,
            )

        assert response is not None
        assert len(response.results) == 1
        assert response.results[0].status == "SUCCESS"
        assert response.results[0].run_id is not None
        workflow_service.source_asset_service.create_from_gcs_uri.assert_called_once()

    @pytest.mark.anyio
    async def test_batch_execute_gcs_ingestion_no_workspace_id_failure(
        self,
        workflow_service,
        sample_user,
    ):
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )

        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        workflow_service.submit_run = AsyncMock()

        batch_dto = BatchExecutionRequestDto(
            items=[
                BatchExecutionItemDto(
                    row_index=0,
                    args={"image": "gs://bucket/img.jpg"},
                ),
            ],
        )

        response = await workflow_service.batch_execute_workflow(
            workflow_id="id-123",
            batch_dto=batch_dto,
            user=sample_user,
        )

        assert response is not None
        assert len(response.results) == 1
        assert response.results[0].status == "FAILED"
        assert "No workspace_id provided" in response.results[0].error
        workflow_service.submit_run.assert_not_called()

    @pytest.mark.anyio
    async def test_batch_execute_skips_heal_when_workflow_missing(
        self, workflow_service, sample_user
    ):
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )

        workflow_service.get_by_id = AsyncMock(return_value=None)
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        dispatched: list[tuple[str, int | None]] = []
        workflow_service._dispatch_hook = (
            lambda trigger, uid: dispatched.append((trigger, uid))
        )

        batch_dto = BatchExecutionRequestDto(
            items=[BatchExecutionItemDto(row_index=0, args={"prompt": "x"})],
        )

        response = await workflow_service.batch_execute_workflow(
            workflow_id="id-404",
            batch_dto=batch_dto,
            user=sample_user,
        )

        workflow_service._ensure_gcp_workflow_is_current.assert_not_awaited()
        assert response.results[0].status == "FAILED"
        assert "not found" in response.results[0].error
        # No row was queued, so the dispatcher is never triggered.
        assert dispatched == []

    @pytest.mark.anyio
    async def test_batch_execute_does_not_run_concurrent_db_commits_on_shared_session(
        self,
        workflow_service,
        mock_run_repo,
        sample_user,
        sample_workflow_model,
    ):
        import asyncio
        from sqlalchemy.exc import IllegalStateChangeError
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )

        workflow_service.get_by_id = AsyncMock(
            return_value=sample_workflow_model
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        dispatched: list[tuple[str, int | None]] = []
        workflow_service._dispatch_hook = (
            lambda trigger, uid: dispatched.append((trigger, uid))
        )

        in_flight = 0

        async def guarded_asset_create(*, user, workspace_id, gcs_uri):
            nonlocal in_flight
            del user, workspace_id
            if in_flight > 0:
                raise IllegalStateChangeError(
                    "Method 'commit()' can't be called here; method '_prepare_impl()' is already in progress"
                )
            in_flight += 1
            try:
                await asyncio.sleep(0)
                asset = MagicMock()
                asset.id = hash(gcs_uri) % 10000
                return asset
            finally:
                in_flight -= 1

        async def guarded_run_create(model):
            nonlocal in_flight
            if in_flight > 0:
                raise IllegalStateChangeError(
                    "Method 'commit()' can't be called here; method '_prepare_impl()' is already in progress"
                )
            in_flight += 1
            try:
                await asyncio.sleep(0)
                return model
            finally:
                in_flight -= 1

        workflow_service.source_asset_service.create_from_gcs_uri = AsyncMock(
            side_effect=guarded_asset_create
        )
        mock_run_repo.create = AsyncMock(side_effect=guarded_run_create)

        from src.workspaces.generation_workspace import GenerationContext

        batch_dto = BatchExecutionRequestDto(
            items=[
                BatchExecutionItemDto(
                    row_index=i,
                    args={
                        "prompt": f"row-{i}",
                        "workspace_id": "1",
                        "images": [
                            f"gs://bucket/row-{i}-a.png",
                            f"gs://bucket/row-{i}-b.png",
                        ],
                    },
                )
                for i in range(50)
            ]
        )

        with patch(
            "src.workflows.workflow_service.resolve_generation_context",
            new=AsyncMock(
                return_value=GenerationContext(
                    output_workspace_id=1,
                    brand_workspace_id=1,
                    resolved_folder_id=None,
                )
            ),
        ):
            response = await workflow_service.batch_execute_workflow(
                workflow_id="id-123",
                batch_dto=batch_dto,
                user=sample_user,
            )

        assert len(response.results) == 50
        assert [r.row_index for r in response.results] == list(range(50))
        assert all(r.status == "SUCCESS" for r in response.results)
        assert dispatched == [("batch_submit", sample_user.id)]

    @pytest.mark.anyio
    async def test_batch_execute_rolls_back_session_on_row_failure_and_continues(
        self,
        workflow_service,
        mock_run_repo,
        sample_user,
        sample_workflow_model,
    ):
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )

        workflow_service.get_by_id = AsyncMock(
            return_value=sample_workflow_model
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        needs_rollback = False

        async def rollback():
            nonlocal needs_rollback
            needs_rollback = False

        mock_run_repo.db.rollback = AsyncMock(side_effect=rollback)

        call_count = 0

        async def flaky_create(model):
            nonlocal call_count, needs_rollback
            call_count += 1
            if needs_rollback:
                raise RuntimeError("PendingRollbackError: session poisoned")
            if call_count == 2:
                needs_rollback = True
                raise RuntimeError("Transient DB error on row 1")
            return model

        mock_run_repo.create = AsyncMock(side_effect=flaky_create)

        workspace_id = "1"
        batch_dto = BatchExecutionRequestDto(
            items=[
                BatchExecutionItemDto(
                    row_index=index,
                    args={
                        "prompt": f"row{index}",
                        "workspace_id": workspace_id,
                    },
                )
                for index in range(3)
            ]
        )

        response = await workflow_service.batch_execute_workflow(
            workflow_id="id-123",
            batch_dto=batch_dto,
            user=sample_user,
        )

        assert [r.status for r in response.results] == [
            "SUCCESS",
            "FAILED",
            "SUCCESS",
        ]
        assert "Transient DB error on row 1" in (
            response.results[1].error or ""
        )
        mock_run_repo.db.rollback.assert_awaited_once()

    @pytest.mark.anyio
    async def test_batch_execute_gcs_ingestion_targets_personal_workspace_keeps_run_workspace(
        self,
        workflow_service,
        sample_user,
        sample_workflow_model,
    ):
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )
        from src.workspaces.generation_workspace import GenerationContext

        workflow_service.get_by_id = AsyncMock(
            return_value=sample_workflow_model
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        workflow_service.submit_run = AsyncMock(
            wraps=workflow_service.submit_run
        )
        mock_asset = MagicMock(id=222)
        workflow_service.source_asset_service.create_from_gcs_uri = AsyncMock(
            return_value=mock_asset
        )
        batch_dto = BatchExecutionRequestDto(
            items=[
                BatchExecutionItemDto(
                    row_index=0,
                    args={"image": "gs://bucket/a.png", "workspace_id": "1"},
                ),
            ]
        )
        with patch(
            "src.workflows.workflow_service.resolve_generation_context",
            new=AsyncMock(
                return_value=GenerationContext(
                    output_workspace_id=10,
                    brand_workspace_id=1,
                    resolved_folder_id=None,
                )
            ),
        ):
            response = await workflow_service.batch_execute_workflow(
                workflow_id="id-123",
                batch_dto=batch_dto,
                user=sample_user,
            )

        assert response.results[0].status == "SUCCESS"
        ingest_kwargs = (
            workflow_service.source_asset_service.create_from_gcs_uri.await_args.kwargs
        )
        assert ingest_kwargs["workspace_id"] == 10
        submitted_args = workflow_service.submit_run.await_args.kwargs["args"]
        assert submitted_args["workspace_id"] == "1"
        assert submitted_args["image"]["sourceAssetId"] == 222


class TestBatchFolderArgs:
    """Folder-typed batch args are checked and resolved per row."""

    @staticmethod
    def _folder_workflow() -> WorkflowModel:
        return WorkflowModel(
            id="wf-folder",
            user_id=1,
            name="Folder Workflow",
            steps=[
                UserInputStep(
                    step_id="user_input",
                    type=NodeTypes.USER_INPUT,
                    outputs={
                        "target": {"type": "folder"},
                        "prompt": {"type": "text"},
                    },
                ),
            ],
        )

    @staticmethod
    def _folder(folder_id: int, workspace_id: int) -> MagicMock:
        folder = MagicMock()
        folder.id = folder_id
        folder.workspace_id = workspace_id
        return folder

    @staticmethod
    async def _run_batch(service, user, rows: list[dict]):
        from src.workflows.dto.batch_execution_dto import (
            BatchExecutionItemDto,
            BatchExecutionRequestDto,
        )

        batch_dto = BatchExecutionRequestDto(
            items=[
                BatchExecutionItemDto(row_index=index, args=args)
                for index, args in enumerate(rows)
            ]
        )
        return await service.batch_execute_workflow(
            workflow_id="wf-folder", batch_dto=batch_dto, user=user
        )

    @pytest.fixture(name="folder_service")
    def fixture_folder_service(self, workflow_service):
        workflow_service.get_by_id = AsyncMock(
            return_value=self._folder_workflow()
        )
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()
        workflow_service._trigger_dispatch = AsyncMock()
        run = MagicMock(
            id="run-1",
            status=WorkflowRunStatusEnum.QUEUED.value,
            queue_reason=None,
        )
        workflow_service.submit_run = AsyncMock(return_value=run)
        return workflow_service

    def test_folder_arg_names_reads_user_input_folder_outputs(self):
        from src.workflows.workflow_service import _folder_arg_names

        assert _folder_arg_names(self._folder_workflow()) == frozenset(
            {"target"}
        )
        assert _folder_arg_names(None) == frozenset()

    def test_folder_arg_names_ignores_other_steps_and_types(
        self, sample_workflow_model
    ):
        from src.workflows.workflow_service import _folder_arg_names

        assert _folder_arg_names(sample_workflow_model) == frozenset()

    @pytest.mark.anyio
    async def test_int_id_in_row_workspace_is_submitted(
        self, folder_service, mock_folder_repo, mock_workspace_auth, sample_user
    ):
        mock_folder_repo.get_folder_by_id.return_value = self._folder(42, 5)

        response = await self._run_batch(
            folder_service,
            sample_user,
            [{"target": 42, "prompt": "p", "workspace_id": 5}],
        )

        assert response.results[0].status == "SUCCESS"
        mock_workspace_auth.authorize.assert_awaited_once_with(5, sample_user)
        mock_folder_repo.get_folder_by_id.assert_awaited_once_with(42)
        submitted_args = folder_service.submit_run.await_args.kwargs["args"]
        assert submitted_args["target"] == 42
        assert submitted_args["prompt"] == "p"

    @pytest.mark.anyio
    async def test_path_string_is_resolved_to_id(
        self, folder_service, mock_folder_repo, sample_user
    ):
        mock_folder_repo.resolve_folder_path.return_value = 77

        response = await self._run_batch(
            folder_service,
            sample_user,
            [{"target": "Campaign/Shoes", "workspace_id": "5"}],
        )

        assert response.results[0].status == "SUCCESS"
        mock_folder_repo.resolve_folder_path.assert_awaited_once_with(
            5, "Campaign/Shoes"
        )
        submitted_args = folder_service.submit_run.await_args.kwargs["args"]
        assert submitted_args["target"] == 77

    @pytest.mark.anyio
    async def test_digits_only_string_is_treated_as_path(
        self, folder_service, mock_folder_repo, sample_user
    ):
        mock_folder_repo.resolve_folder_path.return_value = 9

        response = await self._run_batch(
            folder_service, sample_user, [{"target": "2024", "workspace_id": 5}]
        )

        assert response.results[0].status == "SUCCESS"
        mock_folder_repo.resolve_folder_path.assert_awaited_once_with(5, "2024")
        mock_folder_repo.get_folder_by_id.assert_not_awaited()

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "folder",
        [None, "foreign"],
        ids=["missing_or_deleted", "other_workspace"],
    )
    async def test_unusable_int_id_fails_with_generic_message(
        self, folder_service, mock_folder_repo, sample_user, folder
    ):
        mock_folder_repo.get_folder_by_id.return_value = (
            self._folder(42, 99) if folder == "foreign" else None
        )

        response = await self._run_batch(
            folder_service, sample_user, [{"target": 42, "workspace_id": 5}]
        )

        result = response.results[0]
        assert result.status == "FAILED"
        assert result.error == "Folder not found for 'target'."
        folder_service.submit_run.assert_not_awaited()

    @pytest.mark.anyio
    async def test_unmatched_path_fails_row_and_other_rows_continue(
        self, folder_service, mock_folder_repo, sample_user
    ):
        mock_folder_repo.resolve_folder_path.side_effect = [None, 11]

        response = await self._run_batch(
            folder_service,
            sample_user,
            [
                {"target": "Nope", "workspace_id": 5},
                {"target": "Campaign", "workspace_id": 5},
            ],
        )

        assert [r.status for r in response.results] == ["FAILED", "SUCCESS"]
        assert response.results[0].error == "Folder not found for 'target'."
        folder_service.submit_run.assert_awaited_once()

    @pytest.mark.anyio
    @pytest.mark.parametrize("value", [None, "", 0, -3, True, 1.5, [1]])
    async def test_invalid_values_fail_the_row(
        self, folder_service, mock_folder_repo, sample_user, value
    ):
        response = await self._run_batch(
            folder_service, sample_user, [{"target": value, "workspace_id": 5}]
        )

        result = response.results[0]
        assert result.status == "FAILED"
        assert result.error == "Folder not found for 'target'."
        mock_folder_repo.get_folder_by_id.assert_not_awaited()
        folder_service.submit_run.assert_not_awaited()

    @pytest.mark.anyio
    async def test_missing_folder_arg_is_skipped_without_lookups(
        self, folder_service, mock_folder_repo, mock_workspace_auth, sample_user
    ):
        response = await self._run_batch(
            folder_service, sample_user, [{"prompt": "only text"}]
        )

        assert response.results[0].status == "SUCCESS"
        mock_workspace_auth.authorize.assert_not_awaited()
        mock_folder_repo.get_folder_by_id.assert_not_awaited()
        mock_folder_repo.resolve_folder_path.assert_not_awaited()

    @pytest.mark.anyio
    async def test_denied_workspace_fails_before_any_folder_lookup(
        self, folder_service, mock_folder_repo, mock_workspace_auth, sample_user
    ):
        from fastapi import HTTPException

        mock_workspace_auth.authorize.side_effect = HTTPException(
            status_code=403, detail="nope"
        )

        response = await self._run_batch(
            folder_service, sample_user, [{"target": 42, "workspace_id": 5}]
        )

        result = response.results[0]
        assert result.status == "FAILED"
        assert result.error == "Workspace not found or not accessible."
        mock_folder_repo.get_folder_by_id.assert_not_awaited()
        mock_folder_repo.resolve_folder_path.assert_not_awaited()

    @pytest.mark.anyio
    @pytest.mark.parametrize("workspace_id", [None, "abc", 0, True, "-1"])
    async def test_invalid_workspace_id_fails_without_auth_or_lookup(
        self,
        folder_service,
        mock_folder_repo,
        mock_workspace_auth,
        sample_user,
        workspace_id,
    ):
        response = await self._run_batch(
            folder_service,
            sample_user,
            [{"target": 42, "workspace_id": workspace_id}],
        )

        result = response.results[0]
        assert result.status == "FAILED"
        assert result.error == "Workspace not found or not accessible."
        mock_workspace_auth.authorize.assert_not_awaited()
        mock_folder_repo.get_folder_by_id.assert_not_awaited()

    @pytest.mark.anyio
    async def test_workspace_is_authorized_once_per_batch(
        self, folder_service, mock_folder_repo, mock_workspace_auth, sample_user
    ):
        mock_folder_repo.get_folder_by_id.return_value = self._folder(42, 5)

        response = await self._run_batch(
            folder_service,
            sample_user,
            [
                {"target": 42, "workspace_id": 5},
                {"target": 42, "workspace_id": "5"},
            ],
        )

        assert [r.status for r in response.results] == ["SUCCESS", "SUCCESS"]
        mock_workspace_auth.authorize.assert_awaited_once_with(5, sample_user)


class TestEnsureGcpWorkflowIsCurrent:
    """Tests for the pre-execution self-heal of the deployed Cloud Workflow.

    The executor URL / service account are compiled into the Cloud Workflow
    at save time, so a migration that changes either leaves old workflows
    pointing at a dead backend (HTTP 404). These tests pin the re-sync logic.
    """

    @staticmethod
    def _deployed(source_contents: str, service_account: str = ""):
        deployed = MagicMock()
        deployed.source_contents = source_contents
        deployed.service_account = service_account
        return deployed

    @pytest.mark.anyio
    async def test_noop_when_yaml_and_sa_match(
        self, workflow_service, sample_workflow_model
    ):
        from src.config.config_service import config_service

        config_service.BACKEND_SERVICE_ACCOUNT_EMAIL = "run@p.iam"
        expected_yaml = workflow_service._generate_workflow_yaml(
            sample_workflow_model
        )
        workflow_service._get_gcp_workflow = MagicMock(
            return_value=self._deployed(
                expected_yaml, "projects/p/serviceAccounts/run@p.iam"
            )
        )
        workflow_service._update_gcp_workflow = MagicMock()
        workflow_service._create_gcp_workflow = MagicMock()

        await workflow_service._ensure_gcp_workflow_is_current(
            sample_workflow_model
        )

        workflow_service._update_gcp_workflow.assert_not_called()
        workflow_service._create_gcp_workflow.assert_not_called()

    @pytest.mark.anyio
    async def test_updates_when_executor_url_is_stale(
        self, workflow_service, sample_workflow_model
    ):
        from src.config.config_service import config_service

        config_service.BACKEND_SERVICE_ACCOUNT_EMAIL = ""
        expected_yaml = workflow_service._generate_workflow_yaml(
            sample_workflow_model
        )
        # What an old deployment left behind: the legacy host compiled in.
        stale_yaml = expected_yaml.replace(
            "/api/workflows-executor/",
            "https://cstudio-be-abc123-uc.a.run.app/api/workflows-executor/",
        )
        if stale_yaml == expected_yaml:
            stale_yaml = expected_yaml + "\n# compiled by an older backend\n"
        workflow_service._get_gcp_workflow = MagicMock(
            return_value=self._deployed(stale_yaml)
        )
        workflow_service._update_gcp_workflow = MagicMock()
        workflow_service._create_gcp_workflow = MagicMock()

        await workflow_service._ensure_gcp_workflow_is_current(
            sample_workflow_model
        )

        workflow_service._update_gcp_workflow.assert_called_once_with(
            expected_yaml, sample_workflow_model.id
        )
        workflow_service._create_gcp_workflow.assert_not_called()

    @pytest.mark.anyio
    async def test_updates_when_service_account_is_stale(
        self, workflow_service, sample_workflow_model
    ):
        from src.config.config_service import config_service

        config_service.BACKEND_SERVICE_ACCOUNT_EMAIL = "new-run@p.iam"
        expected_yaml = workflow_service._generate_workflow_yaml(
            sample_workflow_model
        )
        workflow_service._get_gcp_workflow = MagicMock(
            return_value=self._deployed(
                expected_yaml, "projects/p/serviceAccounts/old-run@p.iam"
            )
        )
        workflow_service._update_gcp_workflow = MagicMock()

        await workflow_service._ensure_gcp_workflow_is_current(
            sample_workflow_model
        )

        workflow_service._update_gcp_workflow.assert_called_once_with(
            expected_yaml, sample_workflow_model.id
        )

    @pytest.mark.anyio
    async def test_recreates_when_workflow_missing(
        self, workflow_service, sample_workflow_model
    ):
        expected_yaml = workflow_service._generate_workflow_yaml(
            sample_workflow_model
        )
        workflow_service._get_gcp_workflow = MagicMock(return_value=None)
        workflow_service._update_gcp_workflow = MagicMock()
        workflow_service._create_gcp_workflow = MagicMock()

        await workflow_service._ensure_gcp_workflow_is_current(
            sample_workflow_model
        )

        workflow_service._create_gcp_workflow.assert_called_once_with(
            expected_yaml, sample_workflow_model.id
        )
        workflow_service._update_gcp_workflow.assert_not_called()

    @pytest.mark.anyio
    async def test_errors_are_swallowed(
        self, workflow_service, sample_workflow_model
    ):
        workflow_service._get_gcp_workflow = MagicMock(
            side_effect=RuntimeError("workflows api down")
        )

        # Must not raise: execution proceeds even if the heal fails.
        await workflow_service._ensure_gcp_workflow_is_current(
            sample_workflow_model
        )

    @patch("src.workflows.workflow_service.workflows_v1.WorkflowsClient")
    def test_get_gcp_workflow_returns_none_on_not_found(
        self, mock_client_class, workflow_service
    ):
        from google.api_core.exceptions import NotFound

        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.workflow_path.return_value = "projects/p/l/w/id-1"
        mock_client.get_workflow.side_effect = NotFound("gone")

        assert workflow_service._get_gcp_workflow("id-1") is None

    @patch("src.workflows.workflow_service.workflows_v1.WorkflowsClient")
    def test_get_gcp_workflow_returns_deployed(
        self, mock_client_class, workflow_service
    ):
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        deployed = MagicMock()
        mock_client.get_workflow.return_value = deployed

        assert workflow_service._get_gcp_workflow("id-1") is deployed


class TestListRuns:
    """Tests for DB-only list_runs method."""

    @pytest.mark.anyio
    async def test_list_runs_attaches_queue_positions(
        self, workflow_service, mock_run_repo
    ):
        now = datetime.datetime(2026, 6, 15, 12, 0, 0, tzinfo=datetime.UTC)
        queued_run = WorkflowRunModel(
            id="run-q1",
            workflow_id="id-123",
            user_id=1,
            status=WorkflowRunStatusEnum.QUEUED,
            started_at=now,
            queued_at=now,
            queue_reason=QueueReasonEnum.WAITING_FOR_SLOT,
            workflow_snapshot={"name": "WF", "steps": []},
        )
        completed_run = WorkflowRunModel(
            id="run-c1",
            workflow_id="id-123",
            user_id=1,
            status=WorkflowRunStatusEnum.COMPLETED,
            started_at=now,
            completed_at=now,
            workflow_snapshot={"name": "WF", "steps": []},
        )
        mock_run_repo.list_by_workflow.return_value = (
            [queued_run, completed_run],
            2,
        )
        mock_run_repo.compute_queue_positions.return_value = {"run-q1": 3}

        result = await workflow_service.list_runs(
            workflow_id="id-123",
            user_id=1,
            limit=20,
            offset=0,
            workspace_id=5,
        )

        assert (
            mock_run_repo.list_by_workflow.await_args.kwargs["workspace_id"]
            == 5
        )

        assert result.count == 2
        assert len(result.data) == 2
        assert result.data[0].id == "run-q1"
        assert result.data[0].queue_position == 3
        assert result.data[1].id == "run-c1"
        assert result.data[1].queue_position is None


class TestUpdateAndUpdateMethods:
    """Tests for update, delete, 409 active-run guards, resume_run, and cancel_run."""

    @pytest.mark.anyio
    @patch("src.workflows.workflow_service.workflows_v1.WorkflowsClient")
    async def test_update_workflow_success(
        self,
        mock_client_class,
        workflow_service,
        mock_workflow_repo,
        sample_workflow_create_dto,
        sample_user,
    ):
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.result.return_value = MagicMock()
        mock_client.update_workflow.return_value = mock_operation

        updated_model = WorkflowModel(
            id="id-123",
            user_id=1,
            name="Updated",
            steps=sample_workflow_create_dto.steps,
        )
        mock_workflow_repo.update.return_value = updated_model

        result = await workflow_service.update_workflow(
            workflow_id="id-123",
            workflow_dto=sample_workflow_create_dto,
            user=sample_user,
        )

        assert result.name == "Updated"
        mock_workflow_repo.update.assert_called_once()
        mock_client.update_workflow.assert_called_once()

    @pytest.mark.anyio
    async def test_update_and_delete_raise_409_when_active_runs_exist(
        self,
        workflow_service,
        mock_run_repo,
        sample_workflow_create_dto,
        sample_user,
    ):
        mock_run_repo.count_active_by_workflow.return_value = 2
        with pytest.raises(
            WorkflowConflictError, match="while runs are queued or running"
        ):
            await workflow_service.update_workflow(
                workflow_id="id-123",
                workflow_dto=sample_workflow_create_dto,
                user=sample_user,
            )
        with pytest.raises(
            WorkflowConflictError, match="while runs are queued or running"
        ):
            await workflow_service.delete_by_id(workflow_id="id-123")

    @pytest.mark.anyio
    @patch("src.workflows.workflow_service.workflows_v1.WorkflowsClient")
    async def test_delete_by_id_success(
        self,
        mock_client_class,
        workflow_service,
        mock_workflow_repo,
    ):
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.result.return_value = MagicMock()
        mock_client.delete_workflow.return_value = mock_operation
        mock_client.workflow_path.return_value = "parent_path"

        mock_workflow_repo.delete.return_value = True

        result = await workflow_service.delete_by_id(workflow_id="id-123")

        assert result is True
        mock_workflow_repo.delete.assert_called_once()
        mock_client.delete_workflow.assert_called_once()


class TestWorkflowValidation:
    """Tests for validate_workflow method."""

    def test_validate_workflow_success(
        self,
        workflow_service,
        sample_workflow_create_dto,
        sample_user,
    ):
        result = workflow_service.validate_workflow(
            sample_workflow_create_dto,
            sample_user,
        )
        assert result["valid"] is True
        assert "valid" in result["message"].lower()

    def test_validate_workflow_cycle_raises_value_error(
        self,
        workflow_service,
        sample_user,
    ):
        cycle_dto = WorkflowCreateDto(
            name="Cyclic",
            steps=[
                GenerateTextStep(
                    step_id="step_a",
                    type=NodeTypes.GENERATE_TEXT,
                    inputs=GenerateTextInputs(
                        prompt=StepOutputReference(
                            step="step_b", output="generated_text"
                        )
                    ),
                    settings=GenerateTextSettings(
                        model="gemini-1.5", temperature=0.7
                    ),
                ),
                GenerateTextStep(
                    step_id="step_b",
                    type=NodeTypes.GENERATE_TEXT,
                    inputs=GenerateTextInputs(
                        prompt=StepOutputReference(
                            step="step_a", output="generated_text"
                        )
                    ),
                    settings=GenerateTextSettings(
                        model="gemini-1.5", temperature=0.7
                    ),
                ),
            ],
        )
        with pytest.raises(ValueError, match="Cycle detected"):
            workflow_service.validate_workflow(cycle_dto, sample_user)

    def test_validate_workflow_does_not_persist_or_call_gcp(
        self,
        workflow_service,
        sample_workflow_create_dto,
        sample_user,
        mock_workflow_repo,
    ):
        workflow_service.validate_workflow(
            sample_workflow_create_dto,
            sample_user,
        )
        mock_workflow_repo.create.assert_not_called()
        mock_workflow_repo.update.assert_not_called()


class TestWorkflowCollapsedState:
    """Tests for persisting and retrieving collapsed node state in workflows."""

    @pytest.mark.anyio
    @patch("src.workflows.workflow_service.workflows_v1.WorkflowsClient")
    async def test_create_update_get_workflow_preserves_collapsed_state(
        self,
        mock_client_class,
        workflow_service,
        mock_workflow_repo,
        sample_user,
    ):
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_operation = MagicMock()
        mock_operation.result.return_value = MagicMock()
        mock_client.create_workflow.return_value = mock_operation
        mock_client.update_workflow.return_value = mock_operation

        step_collapsed = GenerateTextStep(
            step_id="step_collapsed",
            type=NodeTypes.GENERATE_TEXT,
            collapsed=True,
            inputs=GenerateTextInputs(prompt="Collapsed step prompt"),
            settings=GenerateTextSettings(model="gemini-1.5", temperature=0.7),
        )
        dto = WorkflowCreateDto(
            name="Collapsed Workflow",
            description="Workflow with a collapsed node",
            steps=[step_collapsed],
        )

        # Create
        mock_workflow_repo.create.side_effect = lambda model: model
        created = await workflow_service.create_workflow(dto, sample_user)
        assert len(created.steps) == 1
        assert created.steps[0].collapsed is True

        # Update
        step_updated = GenerateTextStep(
            step_id="step_collapsed",
            type=NodeTypes.GENERATE_TEXT,
            collapsed=True,
            inputs=GenerateTextInputs(prompt="Updated prompt"),
            settings=GenerateTextSettings(model="gemini-1.5", temperature=0.7),
        )
        update_dto = WorkflowCreateDto(
            name="Collapsed Workflow Updated",
            description="Updated description",
            steps=[step_updated],
        )
        mock_workflow_repo.update.side_effect = lambda wf_id, model: model
        updated = await workflow_service.update_workflow(
            created.id, update_dto, sample_user
        )
        assert updated is not None
        assert updated.steps[0].collapsed is True

        # Retrieve
        mock_workflow_repo.get_by_id.return_value = updated
        fetched = await workflow_service.get_workflow(
            sample_user.id, created.id
        )
        assert fetched is not None
        assert fetched.steps[0].collapsed is True


class TestWorkflowBrandGuidelinePinning:
    """Tests for pre-flight pinned brand guideline validation and template portability."""

    @pytest.mark.anyio
    async def test_submit_run_validates_pinned_brand_guidelines_deduplicated(
        self, workflow_service, mock_run_repo, sample_user
    ):
        from src.workflows.schema.workflow_model import (
            GenerateVideoInputs,
            GenerateVideoSettings,
            GenerateVideoStep,
            ImageInputs,
            ImageSettings,
            ImageStep,
        )

        wf = WorkflowModel(
            id="wf-pinned",
            user_id=sample_user.id,
            name="Pinned Brand Workflow",
            steps=[
                ImageStep(
                    step_id="img_gen",
                    inputs=ImageInputs(prompt="Hero banner"),
                    settings=ImageSettings(
                        mode="generate_image",
                        brand_guidelines=True,
                        brand_guideline_id=12,
                    ),
                ),
                ImageStep(
                    step_id="img_upscale",
                    inputs=ImageInputs(input_image=99),
                    settings=ImageSettings(
                        mode="upscale_image",
                        brand_guidelines=True,
                        brand_guideline_id=999,  # ignored for upscale mode
                    ),
                ),
                GenerateVideoStep(
                    step_id="vid_gen",
                    inputs=GenerateVideoInputs(prompt="Promo clip"),
                    settings=GenerateVideoSettings(
                        model="veo-3.1-generate-001",
                        brand_guidelines=True,
                        brand_guideline_id=12,  # duplicate ID
                    ),
                ),
                ImageStep(
                    step_id="img_edit",
                    inputs=ImageInputs(prompt="Tweak logo", input_images=5),
                    settings=ImageSettings(
                        mode="edit_image",
                        brand_guidelines=True,
                        brand_guideline_id=25,
                    ),
                ),
            ],
        )
        workflow_service.get_by_id = AsyncMock(return_value=wf)
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()

        with patch(
            "src.workflows.workflow_service.ensure_can_use_brand_guideline",
            new=AsyncMock(),
        ) as mock_ensure:
            await workflow_service.submit_run(
                workflow_id="wf-pinned",
                args={"workspace_id": 7},
                user=sample_user,
                trigger_dispatch=False,
                ensure_current=False,
            )

        assert mock_ensure.await_count == 2
        assert mock_ensure.await_args_list[0].args == (
            workflow_service.workflow_repository.db,
            sample_user,
            12,
            7,
        )
        assert mock_ensure.await_args_list[1].args == (
            workflow_service.workflow_repository.db,
            sample_user,
            25,
            7,
        )
        mock_run_repo.create.assert_awaited_once()

    @pytest.mark.anyio
    async def test_submit_run_rejects_pinned_kit_without_workspace_id(
        self, workflow_service, mock_run_repo, sample_user
    ):
        from fastapi import HTTPException

        from src.workflows.schema.workflow_model import (
            ImageInputs,
            ImageSettings,
            ImageStep,
        )

        wf = WorkflowModel(
            id="wf-pinned-no-ws",
            user_id=sample_user.id,
            name="Pinned No WS",
            steps=[
                ImageStep(
                    step_id="img_1",
                    inputs=ImageInputs(prompt="Banner"),
                    settings=ImageSettings(
                        mode="generate_image",
                        brand_guidelines=True,
                        brand_guideline_id=42,
                    ),
                )
            ],
        )
        workflow_service.get_by_id = AsyncMock(return_value=wf)
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()

        with pytest.raises(HTTPException) as exc_info:
            await workflow_service.submit_run(
                workflow_id="wf-pinned-no-ws",
                args={},
                user=sample_user,
                trigger_dispatch=False,
                ensure_current=False,
            )

        assert exc_info.value.status_code == 400
        mock_run_repo.create.assert_not_called()

    @pytest.mark.anyio
    async def test_submit_run_propagates_brand_guideline_access_error(
        self, workflow_service, mock_run_repo, sample_user
    ):
        from fastapi import HTTPException

        from src.workflows.schema.workflow_model import (
            GenerateVideoInputs,
            GenerateVideoSettings,
            GenerateVideoStep,
        )

        wf = WorkflowModel(
            id="wf-pinned-denied",
            user_id=sample_user.id,
            name="Pinned Denied",
            steps=[
                GenerateVideoStep(
                    step_id="vid_1",
                    inputs=GenerateVideoInputs(prompt="Trailer"),
                    settings=GenerateVideoSettings(
                        model="veo-3.1-generate-001",
                        brand_guidelines=True,
                        brand_guideline_id=77,
                    ),
                )
            ],
        )
        workflow_service.get_by_id = AsyncMock(return_value=wf)
        workflow_service._ensure_gcp_workflow_is_current = AsyncMock()

        with patch(
            "src.workflows.workflow_service.ensure_can_use_brand_guideline",
            new=AsyncMock(
                side_effect=HTTPException(
                    status_code=400,
                    detail="Brand guideline does not belong to the active workspace.",
                )
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await workflow_service.submit_run(
                    workflow_id="wf-pinned-denied",
                    args={"workspace_id": 7},
                    user=sample_user,
                    trigger_dispatch=False,
                    ensure_current=False,
                )

        assert exc_info.value.status_code == 400
        mock_run_repo.create.assert_not_called()

    @pytest.mark.anyio
    async def test_create_template_strips_pinned_brand_guideline_ids(
        self, workflow_service, sample_user
    ):
        from src.workflows.schema.workflow_model import (
            GenerateVideoInputs,
            GenerateVideoSettings,
            GenerateVideoStep,
            ImageInputs,
            ImageSettings,
            ImageStep,
        )
        from src.workflows.schema.workflow_template_model import (
            WorkflowTemplateCreateDto,
        )

        workflow_service.workflow_template_repository = AsyncMock()
        workflow_service.workflow_template_repository.get_by_user_and_name.return_value = (
            None
        )
        workflow_service.workflow_template_repository.create.side_effect = (
            lambda model: model
        )

        dto = WorkflowTemplateCreateDto(
            name="Portable Brand Template",
            description="Template with pinned kits stripped",
            steps=[
                ImageStep(
                    step_id="img_1",
                    inputs=ImageInputs(prompt="Hero"),
                    settings=ImageSettings(
                        mode="generate_image",
                        brand_guidelines=True,
                        brand_guideline_id=15,
                    ),
                ),
                GenerateVideoStep(
                    step_id="vid_1",
                    inputs=GenerateVideoInputs(prompt="Teaser"),
                    settings=GenerateVideoSettings(
                        model="veo-3.1-generate-001",
                        brand_guidelines=True,
                        brand_guideline_id=19,
                    ),
                ),
            ],
        )

        created = await workflow_service.create_template(dto, sample_user)
        assert created.steps[0].settings.brand_guidelines is True
        assert created.steps[0].settings.brand_guideline_id is None
        assert created.steps[1].settings.brand_guidelines is True
        assert created.steps[1].settings.brand_guideline_id is None

    @pytest.mark.anyio
    async def test_text_and_audio_step_brand_guideline_pin_validation_and_template_strip(
        self, workflow_service, sample_user
    ):
        from pydantic import ValidationError
        from src.workflows.schema.workflow_model import (
            GenerateAudioInputs,
            GenerateAudioSettings,
            GenerateAudioStep,
            GenerateTextInputs,
            GenerateTextSettings,
            GenerateTextStep,
        )
        from src.workflows.schema.workflow_template_model import (
            WorkflowTemplateCreateDto,
        )

        # Contradictory pin rejected with ValidationError on both text and audio
        with pytest.raises(ValidationError):
            GenerateTextSettings(
                model="gemini-3.8-flash",
                temperature=0.7,
                brand_guidelines=False,
                brand_guideline_id=12,
            )
        with pytest.raises(ValidationError):
            GenerateAudioSettings(
                model="lyria-002",
                brand_guidelines=False,
                brand_guideline_id=12,
            )

        steps = [
            GenerateTextStep(
                step_id="txt_1",
                inputs=GenerateTextInputs(prompt="Write tagline"),
                settings=GenerateTextSettings(
                    model="gemini-3.8-flash",
                    temperature=0.7,
                    brand_guidelines=True,
                    brand_guideline_id=21,
                ),
            ),
            GenerateAudioStep(
                step_id="aud_1",
                inputs=GenerateAudioInputs(prompt="Brand jingle"),
                settings=GenerateAudioSettings(
                    model="lyria-3-clip-preview",
                    brand_guidelines=True,
                    brand_guideline_id=22,
                ),
            ),
        ]

        assert workflow_service._collect_pinned_brand_guideline_ids(steps) == [
            21,
            22,
        ]

        workflow_service.workflow_template_repository = AsyncMock()
        workflow_service.workflow_template_repository.get_by_user_and_name.return_value = (
            None
        )
        workflow_service.workflow_template_repository.create.side_effect = (
            lambda model: model
        )

        dto = WorkflowTemplateCreateDto(
            name="Portable Copy & Audio Template",
            description="Strips pinned kits from text and audio steps",
            steps=steps,
        )
        created = await workflow_service.create_template(dto, sample_user)
        assert created.steps[0].settings.brand_guidelines is True
        assert created.steps[0].settings.brand_guideline_id is None
        assert created.steps[1].settings.brand_guidelines is True
        assert created.steps[1].settings.brand_guideline_id is None
