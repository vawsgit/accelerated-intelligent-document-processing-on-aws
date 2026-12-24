# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A section the agent could not extract fails once, with the agent's reason and usage."""

import json

from harness.verdict import failed_states


def test_the_reason_and_the_usage_are_kept(scenario, external_agent):
    profile = scenario.install_profile(external_agent.settings)
    key = scenario.upload("w2", profile)

    scenario.wait(key, "FAILED")
    # The workflow tracker adds the usage of the failed step.
    scenario.deployment.worker.wait_until_idle()
    row = scenario.tracking_row(key)

    (failure,) = failed_states(scenario.history(key))[:1]
    assert failure["state"] == "ExtractionStep"
    assert failure["error"] == "ExternalExtractionError"
    assert "schema_unsupported" in failure["cause"]
    assert len(external_agent.requests(row["WorkflowExecutionArn"], "1")) == 1
    metering = json.loads(row["Metering"])
    agent_usage = metering["Extraction/bedrock/us.anthropic.claude-sonnet-5"]
    assert agent_usage["inputTokens"] == 50
