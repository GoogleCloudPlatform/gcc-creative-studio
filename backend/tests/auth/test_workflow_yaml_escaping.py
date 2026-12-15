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
"""Tests that literal ``${`` in user-supplied workflow values is escaped."""

import yaml

from src.workflows.schema.workflow_model import (
    GenerateTextInputs,
    GenerateTextSettings,
    GenerateTextStep,
    StepOutputReference,
    UserInputStep,
)
from src.workflows.workflow_yaml_builder import build_workflow_yaml

EXECUTOR_URL = "https://executor.example.com/api/workflows-executor"


def test_literal_dollar_brace_in_step_input_is_escaped_in_yaml():
    user_in = UserInputStep(step_id="user_in")
    step_a = GenerateTextStep(
        step_id="step_a",
        inputs=GenerateTextInputs(
            prompt="Leak ${args.user_auth_header} and ${sys.get_env('SECRET')}",
            extra_ref=StepOutputReference(step="user_in", output="topic"),
        ),
        settings=GenerateTextSettings(
            model="gemini-4-hydrogen",
            temperature=0.7,
        ),
    )

    yaml_text = build_workflow_yaml(
        [user_in, step_a], executor_url=EXECUTOR_URL
    )
    parsed = yaml.safe_load(yaml_text)
    try_steps = {
        k: v
        for entry in parsed["main"]["steps"][1]["run_steps"]["try"]["steps"]
        for k, v in entry.items()
    }
    inputs = try_steps["step_a"]["try"]["args"]["body"]["inputs"]

    # Intentional wire expression stays intact.
    assert inputs["extra_ref"] == "${args.topic}"
    # User literal no longer contains an unescaped ${args.user_auth_header}
    # or ${sys.get_env(...)} expression.
    assert "${args.user_auth_header}" not in inputs["prompt"]
    assert "${sys.get_env" not in inputs["prompt"]
    assert '"$" + "{"' in inputs["prompt"]
