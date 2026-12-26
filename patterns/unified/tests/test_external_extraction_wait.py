# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The wait for an external agent that extracts a large section in the background."""

from __future__ import annotations

from typing import Any

import pytest
from _workflow_definition import load_definition

pytestmark = pytest.mark.unit

WAIT = "ExternalExtractionWaitStep"


@pytest.fixture(scope="module")
def states() -> dict[str, Any]:
    return load_definition()["States"]["ProcessSections"]["ItemProcessor"]["States"]


def _next(choice: dict[str, Any], plan: dict[str, Any]) -> str:
    """The state that ``CheckShardMode`` goes to for a plan step's result."""

    def holds(rule: dict[str, Any]) -> bool:
        if "And" in rule:
            return all(holds(part) for part in rule["And"])
        name = rule["Variable"].removeprefix("$.ShardPlan.")
        if "IsPresent" in rule:
            return (name in plan) is rule["IsPresent"]
        return plan[name] is rule["BooleanEquals"]

    for rule in choice["Choices"]:
        if holds(rule):
            return rule["Next"]
    return choice["Default"]


@pytest.mark.parametrize(
    ("plan", "expected"),
    [
        ({"shard_mode": False, "external_callback": True}, WAIT),
        ({"shard_mode": False, "external_callback": False}, "ExtractionStep"),
        ({"shard_mode": True}, "ExtractionShardMap"),
        ({"shard_mode": False}, "ExtractionStep"),
    ],
)
def test_only_a_section_planned_for_the_background_waits(states, plan, expected):
    assert _next(states["CheckShardMode"], plan) == expected


def test_the_wait_has_a_limit_and_the_section_goes_on_to_the_extraction_step(states):
    wait = states[WAIT]
    assert wait["Resource"].endswith(":states:::lambda:invoke.waitForTaskToken")
    assert isinstance(wait["TimeoutSeconds"], int)
    assert wait["Parameters"]["Payload"]["taskToken.$"] == "$$.Task.Token"
    # Its result replaces nothing that the next state reads.
    assert wait["ResultPath"] == "$.ExternalExtractionWait"
    assert wait["Next"] == "ExtractionStep"


def test_the_end_of_the_wait_is_not_a_second_wait(states):
    """A second one could pay for a second agent run. The extraction step looks for the
    response once more, because the event that ends the wait can be lost."""
    wait = states[WAIT]
    retried = {name for r in wait["Retry"] for name in r["ErrorEquals"]}
    assert not retried & {"States.Timeout", "States.ALL", "States.TaskFailed"}
    (catch,) = wait["Catch"]
    assert catch["ErrorEquals"] == ["States.Timeout"]
    assert catch["Next"] == "ExtractionStep"
