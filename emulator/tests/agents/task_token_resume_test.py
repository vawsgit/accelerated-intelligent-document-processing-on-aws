# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A step that waits for a task token resumes when a result reaches the output bucket.

The workflow is this test's own (``data/task_token_resume/stack.yaml``), and the bucket is
the application's. It shows what the emulator can do, so that a test of the application's
own waiting step fails only for the application's reasons.
"""

import json
import time
from contextlib import contextmanager

from harness import stack
from harness.scenario import SETTLE_SECONDS
from harness.verdict import failed_states

RESULT = "spike/sections/1/external/result.json"
#: In the same bucket, and not what the rule asks for.
ANOTHER_OBJECT = "spike/sections/1/result.json"
#: How long an object the rule should refuse gets to resume the step anyway.
REFUSED_SECONDS = 3
#: Longer than the step's own timeout, so that a token nobody sends ends the workflow.
WORKFLOW_SECONDS = 150


@contextmanager
def waiting_workflow(scenario):
    """The outputs of the workflow's stack, which is removed again."""
    deployment = scenario.deployment
    cloudformation = deployment.client("cloudformation")
    name = f"task-token-resume-{deployment.run}"
    every_second = {"Delay": 1, "MaxAttempts": 60}
    cloudformation.create_stack(
        StackName=name,
        TemplateBody=(scenario.data / "stack.yaml").read_text(),
        Parameters=[
            {
                "ParameterKey": "OutputBucket",
                "ParameterValue": deployment.outputs["S3OutputBucketName"],
            }
        ],
        Capabilities=["CAPABILITY_IAM"],
    )
    try:
        created = cloudformation.get_waiter("stack_create_complete")
        created.wait(StackName=name, WaiterConfig=every_second)
        yield stack.outputs(deployment.session, name)
    finally:
        # A rule left behind would answer the results of later tests on a kept stack.
        cloudformation.delete_stack(StackName=name)
        deleted = cloudformation.get_waiter("stack_delete_complete")
        deleted.wait(StackName=name, WaiterConfig=every_second)


def wait_for_token(deployment, table):
    rows = deployment.session.resource("dynamodb").Table(table)
    deadline = time.monotonic() + SETTLE_SECONDS
    while "Item" not in rows.get_item(Key={"PK": "token"}, ConsistentRead=True):
        assert time.monotonic() < deadline, "the step did not store its token"
        time.sleep(0.25)


def ended(states, execution):
    """The execution once it has ended, or as it is when the time is up."""
    deadline = time.monotonic() + WORKFLOW_SECONDS
    while True:
        found = states.describe_execution(executionArn=execution)
        if found["status"] != "RUNNING" or time.monotonic() > deadline:
            return found
        time.sleep(0.25)


def test_a_waiting_step_resumes_from_an_s3_event(scenario):
    deployment = scenario.deployment
    states = deployment.client("stepfunctions")
    s3 = deployment.client("s3")
    bucket = deployment.outputs["S3OutputBucketName"]

    with waiting_workflow(scenario) as outputs:
        execution = states.start_execution(stateMachineArn=outputs["Workflow"])[
            "executionArn"
        ]
        wait_for_token(deployment, outputs["Tokens"])
        s3.put_object(Bucket=bucket, Key=ANOTHER_OBJECT, Body=b"{}")
        time.sleep(REFUSED_SECONDS)
        waiting = states.describe_execution(executionArn=execution)["status"]
        s3.put_object(Bucket=bucket, Key=RESULT, Body=b"{}")
        end = ended(states, execution)
        history = states.get_execution_history(executionArn=execution)["events"]

    assert waiting == "RUNNING", f"{ANOTHER_OBJECT} resumed the step"
    assert end["status"] == "SUCCEEDED", failed_states(history)
    assert json.loads(end["output"]) == {"resumed_by": RESULT}
