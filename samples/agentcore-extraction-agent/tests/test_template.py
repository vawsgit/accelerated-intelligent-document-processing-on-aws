# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""What the agent may do. A wider role would let a page that steers the model do more."""

from pathlib import Path

import pytest
import yaml


class Loader(yaml.SafeLoader):
    """Reads ``!Sub x`` as ``x`` and ``!If [..]`` as the list."""


def plain(loader, _, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    return loader.construct_sequence(node, deep=True)


Loader.add_multi_constructor("!", plain)


@pytest.fixture(scope="module")
def resources():
    text = (Path(__file__).parents[1] / "template.yaml").read_text()
    return yaml.load(text, Loader)["Resources"]  # noqa: S506 - a SafeLoader


def test_the_role_allows_only_what_the_agent_needs(resources):
    role = resources["AgentRole"]["Properties"]
    assert "ManagedPolicyArns" not in role
    [policy] = role["Policies"]
    statements = [
        # The encryption key's statement is ["HasEncryptionKey", statement, NoValue].
        statement[1] if isinstance(statement, list) else statement
        for statement in policy["PolicyDocument"]["Statement"]
    ]
    allowed = {}
    for statement in statements:
        actions = statement["Action"]
        for action in [actions] if isinstance(actions, str) else actions:
            allowed.setdefault(action, []).append(
                statement["Resource"].removeprefix("arn:${AWS::Partition}:")
            )
    bucket = "s3:::${OutputBucketName}"
    here = "${AWS::Region}:${AWS::AccountId}"
    models = [
        f"bedrock:{here}:inference-profile/${{ModelId}}",
        "bedrock:*::foundation-model/*",
    ]
    logs = "log-group:/aws/bedrock-agentcore/runtimes/GENAIIDP_${AgentName}-*"
    assert allowed == {
        "s3:GetObject": [f"{bucket}/*/pages/*"],
        "s3:PutObject": [f"{bucket}/*/sections/*/external/*.response.json"],
        "kms:Decrypt": ["CustomerManagedEncryptionKeyArn"],
        "kms:GenerateDataKey": ["CustomerManagedEncryptionKeyArn"],
        "bedrock:InvokeModel": models,
        "bedrock:InvokeModelWithResponseStream": models,
        "logs:CreateLogStream": [f"logs:{here}:{logs}"],
        "logs:PutLogEvents": [f"logs:{here}:{logs}"],
    }
    # Any model, but only through the one profile.
    [through] = [s for s in statements if "foundation-model" in s["Resource"]]
    assert "bedrock:InferenceProfileArn" in through["Condition"]["StringEquals"]


def test_the_accelerator_may_call_the_runtime_and_logs_expire(resources):
    runtime = resources["AgentRuntime"]["Properties"]
    assert runtime["AgentRuntimeName"].startswith("GENAIIDP_")
    endpoint = resources["AgentEndpoint"]["Properties"]
    assert endpoint["AgentRuntimeVersion"] == "AgentRuntime.AgentRuntimeVersion"
    logs = resources["AgentLogGroup"]["Properties"]
    assert logs["LogGroupName"].endswith(f"-{endpoint['Name']}")
    assert logs["RetentionInDays"] == "LogRetentionDays"
    assert logs["KmsKeyId"][:2] == [
        "HasEncryptionKey",
        "CustomerManagedEncryptionKeyArn",
    ]
