# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Which configurations may select ``extraction.mode: external``."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from idp_common.config.merge_utils import validate_config
from idp_common.config.models import ExtractionConfig

pytestmark = pytest.mark.unit

_ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/"
RUNTIME_ARN = f"{_ARN}GENAIIDP_invoices-AbCdEf1234"


def _external(**overrides: Any) -> dict[str, Any]:
    settings = {"runtime_arn": RUNTIME_ARN, "qualifier": "v1", **overrides}
    return {"mode": "external", "external": settings}


def test_external_mode_runs_no_agentic_extraction():
    config = ExtractionConfig(**{**_external(), "mode": "External"})
    assert config.mode == "external"
    assert config.agentic.enabled is False
    assert config.external.contract_version == "1"


@pytest.mark.parametrize("agentic", [True, False])
def test_an_omitted_mode_is_never_external(agentic):
    config = ExtractionConfig(
        agentic={"enabled": agentic}, external=_external()["external"]
    )
    assert config.mode == ("advanced" if agentic else "simple")


def test_an_unknown_mode_is_refused_with_the_three_values():
    with pytest.raises(ValidationError, match="'simple', 'advanced' or 'external'"):
        ExtractionConfig(mode="agentcore")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"runtime_arn": None}, "extraction.external.runtime_arn is required"),
        ({"qualifier": "  "}, "extraction.external.qualifier is required"),
        ({"runtime_arn": f"{_ARN}OTHER_agent-AbCdEf1234"}, "starts with GENAIIDP_"),
        (
            {
                "runtime_arn": "arn:aws:lambda:us-east-1:123456789012:function:GENAIIDP_a"
            },
            "must be the ARN of an AgentCore runtime",
        ),
        # An endpoint's ARN. The endpoint is named by the qualifier.
        (
            {"runtime_arn": f"{RUNTIME_ARN}/runtime-endpoint/v1"},
            "must be the ARN of an AgentCore runtime",
        ),
        ({"contract_version": "2"}, "contract_version must be '1'"),
    ],
)
def test_external_mode_refuses_an_agent_the_stack_cannot_call(overrides, message):
    with pytest.raises(ValidationError, match=message):
        ExtractionConfig(**_external(**overrides))


@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_an_incomplete_agent_is_kept_in_the_other_modes(mode):
    config = ExtractionConfig(mode=mode, external={"runtime_arn": RUNTIME_ARN})
    assert config.external.runtime_arn == RUNTIME_ARN


def _validate(extraction: dict[str, Any]) -> dict[str, Any]:
    result = validate_config({"extraction": extraction, "classes": []})
    assert result["valid"], result["errors"]
    return result


def _warnings(extraction: dict[str, Any], about: str) -> list[str]:
    return [w for w in _validate(extraction)["warnings"] if about in w]


def test_a_complete_external_profile_has_no_warning_of_its_own():
    assert _warnings(_external(), "external") == []


def test_the_default_qualifier_is_accepted_with_a_warning():
    (warning,) = _warnings(_external(qualifier="DEFAULT"), "external.qualifier")
    assert "Name an endpoint" in warning


def test_escalation_is_accepted_with_a_warning_that_no_model_is_called():
    extraction = {**_external(), "validation": {"fail_action": "escalate"}}
    (warning,) = _warnings(extraction, "fail_action is 'escalate'")
    assert "calls no extraction model" in warning


def test_the_agentic_flag_is_reported_with_the_mode_that_runs():
    extraction = {**_external(), "agentic": {"enabled": True}}
    (warning,) = _warnings(extraction, "agentic.enabled is true")
    assert "extraction will run in external mode" in warning


def test_no_section_runs_in_the_background_by_default():
    config = ExtractionConfig(**_external())
    assert config.external.long_run_page_threshold == 0


@pytest.mark.parametrize("value", [3, "3"])
def test_a_page_threshold_is_accepted(value):
    config = ExtractionConfig(**_external(long_run_page_threshold=value))
    assert config.external.long_run_page_threshold == 3


@pytest.mark.parametrize("value", [-1, 2.5, "many"])
def test_a_page_threshold_that_is_no_whole_number_is_refused(value):
    with pytest.raises(ValidationError, match="long_run_page_threshold"):
        ExtractionConfig(**_external(long_run_page_threshold=value))
