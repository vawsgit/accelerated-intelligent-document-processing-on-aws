# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The extraction step may call agents whose name starts with GENAIIDP_, and no others."""

import boto3
import pytest
from botocore.exceptions import ClientError
from harness import agent


def extraction_session(deployment):
    """The role session the Extraction function ran with."""
    for session in reversed(list(deployment.worker.sessions.values())):
        candidate = boto3.Session(
            aws_access_key_id=session["AWS_ACCESS_KEY_ID"],
            aws_secret_access_key=session["AWS_SECRET_ACCESS_KEY"],
            aws_session_token=session["AWS_SESSION_TOKEN"],
        )
        role = candidate.client("sts").get_caller_identity()["Arn"].split("/")[1]
        if "-ExtractionFunction" in role:
            return candidate
    raise AssertionError("the Extraction function did not run")


def test_the_role_reaches_only_the_agreed_names(scenario, external_agent):
    deployment = scenario.deployment
    other = agent.deploy(deployment.session, f"OTHER_agent_{deployment.run}", [])
    profile = scenario.install_profile(external_agent.settings)
    key = scenario.upload("w2", profile)
    row = scenario.wait(key, "COMPLETED", "FAILED")
    # The function reached this agent with the same role.
    assert external_agent.requests(row["WorkflowExecutionArn"], "1")

    with pytest.raises(ClientError) as refused:
        agent.invoke(extraction_session(deployment), other.arn, "0" * 64, {})

    assert refused.value.response["Error"]["Code"] == "AccessDeniedException"
