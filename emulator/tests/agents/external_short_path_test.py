# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""An external agent extracts a section, and the pipeline checks, prices and scores it."""

import json

from harness.templates import REPO
from jsonschema import Draft202012Validator

REQUEST_SCHEMA = (
    REPO
    / "lib/idp_common_pkg/idp_common/extraction/external/schemas/v1/request.schema.json"
)


def test_the_agent_s_answer_is_saved_and_scored(scenario, external_agent):
    profile = scenario.install_profile(external_agent.settings)
    key = scenario.upload("w2", profile)

    row = scenario.wait(key)

    assert scenario.results(key) == [
        {
            "box_a_employee_ssn": "077-49-4905",
            "box_b_employer_identification_number": "37-2766773",
            "box_e_employee_name": "April Hensley",
            "box_1_wages": 55151.93,
            "box_2_federal_tax_withheld": 16606.17,
        }
    ]
    metering = json.loads(row["Metering"])
    agent_usage = metering["Extraction/bedrock/us.anthropic.claude-sonnet-5"]
    assert agent_usage["inputTokens"] == 100
    assert "AssessmentStep" in scenario.states_entered(key)
    assert scenario.model.steps() == ["Classification", "Assessment", "Summarization"]

    (request,) = external_agent.requests(row["WorkflowExecutionArn"], "1")
    Draft202012Validator(json.loads(REQUEST_SCHEMA.read_text())).validate(request)
    assert request["section"]["class_name"] == "W2"
    assert request["mode"] == "sync"
