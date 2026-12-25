# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A section with many pages is extracted while the workflow waits, and a short one is not."""

import json

from harness.templates import REPO
from jsonschema import Draft202012Validator

REQUEST_SCHEMA = (
    REPO
    / "lib/idp_common_pkg/idp_common/extraction/external/schemas/v1/request.schema.json"
)
WAIT = "ExternalExtractionWaitStep"


def _agent_usage(row):
    metering = json.loads(row["Metering"])
    return metering["Extraction/bedrock/us.anthropic.claude-sonnet-5"]


def test_only_a_long_section_waits_for_the_agent_s_response(scenario, external_agent):
    profile = scenario.install_profile(external_agent.settings)
    a_long_section_waits(scenario, external_agent, profile)
    a_short_section_does_not_wait(scenario, external_agent, profile)


def a_long_section_waits(scenario, external_agent, profile):
    key = scenario.upload("bank_statement", profile)

    request = external_agent.wait_for_request(scenario, key, "1")
    Draft202012Validator(json.loads(REQUEST_SCHEMA.read_text())).validate(request)
    assert request["mode"] == "async"
    assert len(request["section"]["pages"]) == 5
    # Nothing goes on before the response is there.
    scenario.deployment.worker.wait_until_idle()
    assert scenario.tracking_row(key)["ObjectStatus"] == "EXTRACTING"
    assert scenario.results(key) == []

    external_agent.finish(request)
    row = scenario.wait(key)

    states = scenario.states_entered(key)
    assert states.index(WAIT) < states.index("ExtractionStep")
    assert scenario.results(key) == [
        {
            "Account Number": "1090001004290",
            "Transactions": [
                {"Date": "2020-02-06", "Description": "Food Purchase", "Amount": -171},
                {"Date": "2020-07-28", "Description": "Transport", "Amount": -150},
                {"Date": "2020-04-01", "Description": "Transport", "Amount": -238},
                {"Date": "2020-02-02", "Description": "Food Purchase", "Amount": -82},
            ],
        }
    ]
    assert _agent_usage(row)["inputTokens"] == 4000
    # The step after the wait reads the response, and does not ask again.
    assert len(external_agent.requests(row["WorkflowExecutionArn"], "1")) == 1


def a_short_section_does_not_wait(scenario, external_agent, profile):
    key = scenario.upload("w2", profile)

    row = scenario.wait(key)

    assert WAIT not in scenario.states_entered(key)
    (request,) = external_agent.requests(row["WorkflowExecutionArn"], "1")
    assert request["mode"] == "sync"
    assert scenario.results(key) == [{"box_1_wages": 55151.93}]
    assert _agent_usage(row)["inputTokens"] == 100
