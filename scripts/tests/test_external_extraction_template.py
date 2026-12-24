# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""External extraction in the unified template: the form, the IAM grants, the event."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from idp_common.extraction.external.contract import RESPONSE_SUFFIX

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
UNIFIED = "patterns/unified/template.yaml"
INVOKE = "bedrock-agentcore:InvokeAgentRuntime"


class _Loader(yaml.SafeLoader):
    """Reads an intrinsic such as ``!Sub`` as its own value."""


def _intrinsic(loader: yaml.SafeLoader, _suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    assert isinstance(node, yaml.MappingNode)
    return loader.construct_mapping(node, deep=True)


_Loader.add_multi_constructor("!", _intrinsic)


def _resources(template: str) -> dict[str, Any]:
    document = yaml.load((REPO / template).read_text(encoding="utf-8"), Loader=_Loader)
    return document.get("Resources") or {}


def _extraction_fields() -> dict[str, Any]:
    schema = _resources(UNIFIED)["UpdateSchemaConfigG2"]["Properties"]["Schema"]
    return schema["properties"]["extraction"]["properties"]


def _shown(field: dict[str, Any], mode: str) -> bool:
    """Whether the form's conditions on ``extraction.mode`` let ``field`` be shown.

    A condition on another setting is taken to hold. ``ConfigBuilder.tsx`` has the rules.
    """

    def about_mode(condition: Any) -> bool:
        return bool(condition) and condition["field"] == "extraction.mode"

    depends = field.get("dependsOn")
    if about_mode(depends) and mode not in depends.get(
        "values", [depends.get("value")]
    ):
        return False
    hide = field.get("hideWhen")
    if about_mode(hide) and hide["value"] == mode:
        return False
    return not any(
        about_mode(c)
        and (mode in c.get("notValues", []) or mode not in c.get("values", [mode]))
        for c in field.get("showWhen", [])
    )


def test_the_form_shows_the_fields_of_the_selected_mode():
    fields = _extraction_fields()
    assert fields["mode"]["enum"] == ["simple", "advanced", "external"]
    shown = {
        mode: {name for name, field in fields.items() if _shown(field, mode)}
        for mode in fields["mode"]["enum"]
    }

    assert set(fields) - shown["external"] == {
        "agentic",
        "custom_prompt_lambda_arn",
        "forced_tool",
        "image",
        "model",
        "model_lambda_hook_arn",
        "model_params",
        "multi_instance_detection",
        "prompt_cache",
        "structured_output",
        "system_prompt",
        "task_prompt",
        "task_prompt_extraction_with_confidence",
        "task_prompt_extraction_with_confidence_topk",
    }
    assert {"external", "coercion", "validation", "confidence", "geometry"} <= shown[
        "external"
    ]
    assert "external" not in shown["simple"] | shown["advanced"]
    assert "coercion" in shown["simple"] - shown["advanced"]
    escalation_model = fields["validation"]["properties"]["escalation_model"]
    assert not _shown(escalation_model, "external")
    assert _shown(escalation_model, "simple")


def _statements(node: Any) -> list[dict[str, Any]]:
    """Every IAM statement anywhere under ``node``."""
    if isinstance(node, list):
        return [s for item in node for s in _statements(item)]
    if not isinstance(node, dict):
        return []
    own = [node] if "Effect" in node else []
    return own + [s for value in node.values() for s in _statements(value)]


def test_only_the_extraction_step_may_call_an_agent_and_only_by_the_prefix():
    """``patterns/unified`` holds every function of the document workflow."""
    grants = {
        name: statement["Resource"]
        for name, resource in _resources(UNIFIED).items()
        for statement in _statements(resource)
        if INVOKE in json.dumps(statement.get("Action", []))
    }
    assert grants == {
        "ExtractionFunction": (
            "arn:${AWS::Partition}:bedrock-agentcore:${AWS::Region}:"
            "${AWS::AccountId}:runtime/GENAIIDP_*"
        )
    }


def test_the_function_that_ends_a_wait_can_do_nothing_else():
    """Anyone who can write to the output bucket can start it."""
    function = _resources(UNIFIED)["ExternalExtractionCompletionFunction"]
    allowed = {
        str(statement["Action"]): statement
        for statement in _statements(function["Properties"]["Policies"])
        if statement["Effect"] == "Allow"
    }
    assert set(allowed) == {
        "dynamodb:GetItem",
        "states:SendTaskSuccess",
        "kms:Decrypt",
    }
    assert allowed["dynamodb:GetItem"]["Condition"] == {
        "ForAllValues:StringLike": {"dynamodb:LeadingKeys": "tasktoken#*"}
    }
    resource = allowed["states:SendTaskSuccess"]["Resource"]
    assert resource == "DocumentProcessingStateMachine.Arn"


def test_the_event_rule_matches_the_key_the_agent_is_given():
    rule = _resources(UNIFIED)["ExternalResultWrittenRule"]["Properties"]
    detail = rule["EventPattern"]["detail"]
    assert detail["object"]["key"] == [{"suffix": RESPONSE_SUFFIX}]
    assert detail["bucket"]["name"] == ["OutputBucket"]
    (target,) = rule["Targets"]
    assert target["Arn"] == "ExternalExtractionCompletionFunction.Arn"
