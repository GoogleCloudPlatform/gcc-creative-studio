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

import pytest
import yaml

from src.workflows.schema.workflow_model import (
    GenerateAudioInputs,
    GenerateAudioSettings,
    GenerateAudioStep,
    GenerateTextInputs,
    GenerateTextSettings,
    GenerateTextStep,
    LoopInputs,
    LoopSettings,
    LoopStep,
    ReferenceMediaOrAsset,
    StepOutputReference,
    UserInputStep,
)
from src.workflows.workflow_yaml_builder import (
    _linked_loop_entry,
    build_workflow_yaml,
)

EXECUTOR_URL = "https://executor.example.com/api/workflows-executor"


def _step_bodies(yaml_text: str) -> dict[str, dict]:
    parsed = yaml.safe_load(yaml_text)
    return {
        k: v
        for entry in parsed["main"]["steps"][1]["run_steps"]["try"]["steps"]
        for k, v in entry.items()
    }


def test_literal_dollar_brace_in_step_input_is_escaped_in_yaml():
    user_in = UserInputStep(step_id="user_in")
    step_a = GenerateTextStep(
        step_id="step_a",
        inputs={
            "prompt": "Leak ${args.user_auth_header} and ${sys.get_env('SECRET')}",
            "safe_literal": "Price $100 {USD}",
            "utf8_mixed": "café ${args.x}",
            "quoted": 'say "hi" \\ ${args.token}',
            "${args.user_auth_header}": {
                "${args.nested_key}": ["${args.item}"]
            },
            "extra_ref": StepOutputReference(step="user_in", output="topic"),
        },
        settings=GenerateTextSettings(
            model="gemini-4-hydrogen",
            temperature=0.7,
        ),
    )

    yaml_text = build_workflow_yaml(
        [user_in, step_a], executor_url=EXECUTOR_URL
    )
    try_steps = _step_bodies(yaml_text)
    inputs = try_steps["step_a"]["try"]["args"]["body"]["inputs"]

    # Intentional wire expression stays intact.
    assert inputs["extra_ref"] == "${args.topic}"
    # Literal strings without "${" are left untouched.
    assert inputs["safe_literal"] == "Price $100 {USD}"
    # Exact escaped expression output without ASCII backslash escapes for UTF-8.
    assert (
        inputs["prompt"]
        == '${"Leak " + "$" + "{" + "args.user_auth_header} and " + "$" + "{" + "sys.get_env(\'SECRET\')}"}'
    )
    assert inputs["utf8_mixed"] == '${"café " + "$" + "{" + "args.x}"}'
    assert "\\u00e9" not in inputs["utf8_mixed"]
    assert (
        inputs["quoted"]
        == '${"say \\"hi\\" \\\\ " + "$" + "{" + "args.token}"}'
    )
    # Extra mapping keys & nested dict/list items also escape "${".
    escaped_key = '${"" + "$" + "{" + "args.user_auth_header}"}'
    escaped_nested_key = '${"" + "$" + "{" + "args.nested_key}"}'
    assert escaped_key in inputs
    assert inputs[escaped_key][escaped_nested_key] == [
        '${"" + "$" + "{" + "args.item}"}'
    ]


def test_step_reference_rejects_unvalidated_step_id_injection():
    user_in = UserInputStep(step_id="user_in")
    step_a = GenerateTextStep(
        step_id="step_a",
        inputs=GenerateTextInputs(
            prompt=StepOutputReference(
                step="args.user_auth_header + s1",
                output="generated_text",
            ),
        ),
        settings=GenerateTextSettings(
            model="gemini-4-hydrogen",
            temperature=0.7,
        ),
    )

    with pytest.raises(ValueError, match="Invalid step id"):
        build_workflow_yaml([user_in, step_a], executor_url=EXECUTOR_URL)


def test_settings_config_and_loop_step_escape_literal_dollar_brace():
    user_in = UserInputStep(step_id="user_in")
    audio = GenerateAudioStep(
        step_id="audio_1",
        inputs=GenerateAudioInputs(prompt="ambient rain"),
        settings=GenerateAudioSettings(
            model="lyria-002",
            negative_prompt="bad ${args.user_auth_header}",
        ),
    )
    loop_body = GenerateTextStep(
        step_id="body_text",
        inputs=GenerateTextInputs(
            prompt=StepOutputReference(step="loop_1", output="current_item")
        ),
        settings=GenerateTextSettings(
            model="gemini-4-hydrogen",
            temperature=0.7,
        ),
    )
    loop = LoopStep(
        step_id="loop_1",
        inputs=LoopInputs(
            items_text="a\n${args.user_auth_header}",
            loop_ending=StepOutputReference(
                step="body_text", output="loop_ending"
            ),
        ),
        settings=LoopSettings(mode="text_input"),
    )
    loop_yaml = build_workflow_yaml(
        [user_in, audio, loop, loop_body], executor_url=EXECUTOR_URL
    )
    bodies = _step_bodies(loop_yaml)

    audio_cfg = bodies["audio_1"]["try"]["args"]["body"]["config"]
    assert (
        audio_cfg["negative_prompt"]
        == '${"bad " + "$" + "{" + "args.user_auth_header}"}'
    )

    loop_inputs = bodies["loop_1"]["try"]["args"]["body"]["inputs"]
    assert (
        loop_inputs["items_text"]
        == '${"a\\n" + "$" + "{" + "args.user_auth_header}"}'
    )


def test_linked_items_loop_and_expression_length_limit():
    user_in = UserInputStep(step_id="user_in")
    loop_body = GenerateTextStep(
        step_id="body_text",
        inputs=GenerateTextInputs(
            prompt=StepOutputReference(step="loop_1", output="current_item")
        ),
        settings=GenerateTextSettings(
            model="gemini-4-hydrogen",
            temperature=0.7,
        ),
    )
    loop = LoopStep(
        step_id="loop_1",
        inputs=LoopInputs(
            linked_items=[
                ReferenceMediaOrAsset(
                    previewUrl="https://example.com/${args.user_auth_header}",
                    sourceAssetId=42,
                )
            ],
            loop_ending=StepOutputReference(
                step="body_text", output="loop_ending"
            ),
        ),
        settings=LoopSettings(mode="linked_items"),
    )
    loop_yaml = build_workflow_yaml(
        [user_in, loop, loop_body], executor_url=EXECUTOR_URL
    )
    bodies = _step_bodies(loop_yaml)
    linked = bodies["loop_1"]["try"]["args"]["body"]["inputs"]["linked_items"]
    assert linked == [{"sourceAssetId": 42}]
    assert _linked_loop_entry(
        {"sourceAssetId": "${args.user_auth_header}"}, frozenset()
    ) == {"sourceAssetId": '${"" + "$" + "{" + "args.user_auth_header}"}'}

    too_long = ("x" * 390) + "${args.token}"
    long_step = GenerateTextStep(
        step_id="step_long",
        inputs=GenerateTextInputs(prompt=too_long),
        settings=GenerateTextSettings(
            model="gemini-4-hydrogen",
            temperature=0.7,
        ),
    )
    with pytest.raises(ValueError, match="400-character expression limit"):
        build_workflow_yaml([user_in, long_step], executor_url=EXECUTOR_URL)
