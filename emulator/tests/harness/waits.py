# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Runs a step that waits for a task token inside a Map, which the emulator refuses.

The emulator fails such a state with ``waits for a task token inside a 'Map' iteration``.
It does run a nested workflow to its end there. So the state moves, with its parameters,
retries and limit, to a workflow of its own, and the state in the Map waits for that
workflow. The token, the event that ends the wait and the permission to send it stay real.

One thing differs from AWS: an error in the moved state reaches the Map as
``States.TaskFailed``, so a ``Catch`` for another error is not taken.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from typing import Any

#: A definition has ``${ }`` where a number goes, which is not JSON.
_BARE = re.compile(r'("\s*:\s*)(\$\{[^}]+\})')
_QUOTED = re.compile(r'"bare (\$\{[^}]+\})"')
_TOKEN = ".waitForTaskToken"


def _states_in_maps(states: dict[str, Any], inside: bool = False) -> Iterator[Any]:
    """``(states, name)`` of each state that waits for a token inside a Map."""
    for name, state in list(states.items()):
        if inside and state.get("Resource", "").endswith(_TOKEN):
            yield states, name
        for branch in state.get("Branches", []):
            yield from _states_in_maps(branch["States"], inside)
        for part in ("ItemProcessor", "Iterator"):
            if part in state:
                yield from _states_in_maps(state[part]["States"], True)


def move_out(definition: str) -> tuple[str, dict[str, str]]:
    """``definition`` without such states, and the definition each one moved to."""
    parsed = json.loads(_BARE.sub(r'\1"bare \2"', definition))
    moved = {}
    for states, name in list(_states_in_maps(parsed["States"])):
        state = states[name]
        own = {k: v for k, v in state.items() if k not in ("Next", "Catch", "End")}
        own.pop("ResultPath", None)
        moved[name] = _text({"StartAt": name, "States": {name: {**own, "End": True}}})
        partition = state["Resource"].split(":")[1]
        states[name] = {
            "Type": "Task",
            "Resource": f"arn:{partition}:states:::states:startExecution.sync:2",
            "Parameters": {"StateMachineArn": f"${{{name}Workflow}}", "Input.$": "$"},
            **{
                k: state[k]
                for k in ("ResultPath", "Catch", "Next", "End")
                if k in state
            },
        }
    return (_text(parsed) if moved else definition), moved


def _text(definition: dict[str, Any]) -> str:
    return _QUOTED.sub(r"\1", json.dumps(definition))


def _arn(name: str, kind: str, suffix: str = "") -> dict[str, str]:
    prefix = "arn:${AWS::Partition}:states:${AWS::Region}:${AWS::AccountId}"
    return {"Fn::Sub": f"{prefix}:{kind}:${{AWS::StackName}}-{name}{suffix}"}


def add_workflows(
    resources: dict[str, Any], workflow: str, moved: dict[str, str]
) -> None:
    """Add the workflow of each moved state to a template, beside ``workflow``.

    ``moved`` has the S3 key of each one's definition. It gets the settings and the role
    of ``workflow``, and whoever may send a token to ``workflow`` may send one to it.
    """
    original = resources[workflow]
    role = original["Properties"]["RoleArn"]["Fn::GetAtt"][0]
    for name, key in moved.items():
        # Named and not referenced in the policies, because the workflow needs the role.
        arn = _arn(name, "stateMachine")
        body = copy.deepcopy(original)
        body["Properties"]["StateMachineName"] = {
            "Fn::Sub": f"${{AWS::StackName}}-{name}"
        }
        body["Properties"]["DefinitionS3Location"]["Key"] = key
        for statement in _statements(resources):
            sends = "states:SendTaskSuccess" in _listed(statement.get("Action"))
            if sends and {"Fn::GetAtt": [workflow, "Arn"]} in _listed(
                statement["Resource"]
            ):
                statement["Resource"] = [*_listed(statement["Resource"]), arn]
        resources[role]["Properties"].setdefault("Policies", []).append(
            {
                "PolicyName": f"run-{name}",
                "PolicyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": ["states:StartExecution"],
                            "Resource": arn,
                        },
                        {
                            "Effect": "Allow",
                            "Action": [
                                "states:DescribeExecution",
                                "states:StopExecution",
                            ],
                            "Resource": _arn(name, "execution", ":*"),
                        },
                        {
                            "Effect": "Allow",
                            "Action": [
                                "events:PutTargets",
                                "events:PutRule",
                                "events:DescribeRule",
                            ],
                            "Resource": "*",
                        },
                    ],
                },
            }
        )
        resources[f"{name}Workflow"] = body
        original["Properties"].setdefault("DefinitionSubstitutions", {})[
            f"{name}Workflow"
        ] = {"Fn::GetAtt": [f"{name}Workflow", "Arn"]}


def _listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _statements(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        if "Effect" in value:
            yield value
        for item in value.values():
            yield from _statements(item)
    elif isinstance(value, list):
        for item in value:
            yield from _statements(item)
