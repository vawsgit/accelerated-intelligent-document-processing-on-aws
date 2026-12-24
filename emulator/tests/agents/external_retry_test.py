# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A section whose extraction step fails and is retried is extracted once."""

import json

EXTRACTION = "patterns/unified/template.yaml#ExtractionFunction"


def test_the_retry_asks_the_agent_with_the_same_request_id(scenario, external_agent):
    profile = scenario.install_profile(external_agent.settings)

    for error in ("TransientError", "ExternalExtractionTimeout"):
        scenario.deployment.worker.fail_next(
            EXTRACTION, "the agent did not answer", error
        )
        key = scenario.upload_bytes(f"w2-{error}.pdf", scenario.pdf("w2"), profile)

        row = scenario.wait(key)
        failed_attempts = [
            event
            for event in scenario.history(key)
            if event.get("lambdaFunctionFailedEventDetails", {}).get("error") == error
        ]
        assert len(failed_attempts) == 1
        # Asking by the execution and the section finds the request only when its ID is
        # made from those two, which a retry does not change.
        assert len(external_agent.requests(row["WorkflowExecutionArn"], "1")) == 1
        metering = json.loads(row["Metering"])
        agent_usage = metering["Extraction/bedrock/us.anthropic.claude-sonnet-5"]
        assert agent_usage["inputTokens"] == 100
