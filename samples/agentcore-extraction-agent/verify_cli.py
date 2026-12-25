#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["boto3==1.44.22"]
# ///
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Check that a deployed accelerator stack and its external agent work together.

Uploads one document under a configuration profile, waits until it is processed, and
checks how every section was extracted. Exits with 0 when every check passes, else with 1.
It changes no configuration and deletes nothing.
"""

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import boto3

SECONDS_BETWEEN_LOOKS = 5
# Every section is extracted. With the second status, a person must review the document.
EXTRACTED = {"COMPLETED", "HITL_IN_PROGRESS"}
ENDED_WITHOUT_RESULT = {"FAILED", "ABORTED", "REJECTED", "REDACTED_SUPERSEDED"}


def main(arguments=None):
    options = parse(arguments)
    session = boto3.Session(profile_name=options.profile, region_name=options.region)
    stacks = session.client("cloudformation").describe_stacks(
        StackName=options.stack_name
    )["Stacks"]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stacks[0]["Outputs"]}
    s3 = session.client("s3")

    # A new key each time, so that no document is replaced.
    now = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run = uuid.uuid4().hex[:6]
    key = f"verify-external-agent/{now}-{run}-{options.document.name}"
    s3.upload_file(
        str(options.document),
        outputs["S3InputBucketName"],
        key,
        ExtraArgs={"Metadata": {"config-version": options.config_profile}},
    )
    print(f"Document: {key}")

    table = session.resource("dynamodb").Table(outputs["TrackingTableName"])
    record = wait_for(table, key, options.timeout_minutes * 60)
    status = record.get("ObjectStatus", "not picked up yet")
    if status in ENDED_WITHOUT_RESULT:
        return finish([f"the document ended as {status}: {error_of(session, record)}"])
    if status not in EXTRACTED:
        limit = options.timeout_minutes
        return finish([f"after {limit} minutes the document's status is {status}"])

    problems = []
    for section in record.get("Sections", []):
        problems += check_section(s3, outputs, key, section, options.background_from)
    if not record.get("Sections"):
        problems.append("the document has no section")
    problems += check_usage(json.loads(record.get("Metering") or "{}"))
    return finish(problems)


def parse(arguments):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stack-name", required=True, help="the accelerator's stack")
    parser.add_argument("--document", required=True, type=Path, help="a file to upload")
    parser.add_argument(
        "--config-profile",
        required=True,
        help="configuration profile that uses the external agent",
    )
    parser.add_argument(
        "--background-from",
        type=int,
        metavar="PAGES",
        help="the profile's long_run_page_threshold: sections with at least this many "
        "pages must run in the background. Leave it out when the profile has none. "
        "Works for an agent that writes a response file only for background runs, "
        "as the sample does",
    )
    parser.add_argument("--timeout-minutes", type=int, default=30, help="default: 30")
    parser.add_argument("--profile", help="AWS profile")
    parser.add_argument("--region", help="AWS Region of the stack")
    options = parser.parse_args(arguments)
    if not options.document.is_file():
        parser.error(f"no such file: {options.document}")
    return options


def wait_for(table, key, seconds):
    """The document's record, when processing has ended or the time is over."""
    end = time.monotonic() + seconds
    shown = None
    while True:
        found = table.get_item(Key={"PK": f"doc#{key}", "SK": "none"})
        record = found.get("Item", {})
        status = record.get("ObjectStatus")
        if status != shown:
            print(f"Status:   {status}")
            shown = status
        if status in EXTRACTED | ENDED_WITHOUT_RESULT:
            return record
        if time.monotonic() > end:
            return record
        time.sleep(SECONDS_BETWEEN_LOOKS)


def error_of(session, record):
    arn = record.get("WorkflowExecutionArn")
    if not arn:
        return "no workflow was started"
    run = session.client("stepfunctions").describe_execution(executionArn=arn)
    cause = run.get("cause", "")
    try:
        # A failed function gives JSON that also holds its stack trace.
        cause = json.loads(cause)["errorMessage"]
    except (KeyError, TypeError, ValueError):
        pass
    return f"{run.get('error', 'no error')} {cause}".strip()


def check_section(s3, outputs, key, section, background_from):
    """Print one line about the section, and return what is wrong with it."""
    name = f"section {section['Id']}"
    pages = len(section["PageIds"])
    if not section.get("OutputJSONUri"):
        return [f"{name} has no result"]
    result = json.loads(read(s3, section["OutputJSONUri"]))
    files = s3.list_objects_v2(
        Bucket=outputs["S3OutputBucketName"],
        Prefix=f"{key}/sections/{section['Id']}/external/",
    ).get("Contents", [])
    background = any(file["Key"].endswith(".response.json") for file in files)
    values = count_values(result.get("inference_result"))
    way = "in the background" if background else "in the call"
    print(f"{name}: {section['Class']}, {pages} page(s), {values} value(s), {way}")

    problems = []
    if result.get("metadata", {}).get("extraction_method") != "external":
        return [f"no external agent extracted {name}"]
    if not values:
        problems.append(f"{name} has no value")
    expected = background_from is not None and pages >= background_from
    if expected and not background:
        problems.append(f"{name} did not run in the background")
    if background and not expected:
        problems.append(f"{name} ran in the background, which was not expected")
    return problems


def check_usage(metering):
    tokens = {
        name.removeprefix("Extraction/bedrock/"): units.get("totalTokens", 0)
        for name, units in metering.items()
        if name.startswith("Extraction/bedrock/")
    }
    for model, count in tokens.items():
        print(f"Usage:    {count} tokens of {model}")
    return [] if any(tokens.values()) else ["the agent's usage is missing"]


def count_values(node):
    if isinstance(node, dict):
        return sum(count_values(value) for value in node.values())
    if isinstance(node, list):
        return sum(count_values(value) for value in node)
    return node not in (None, "")


def read(s3, uri):
    bucket, key = uri.removeprefix("s3://").split("/", 1)
    return s3.get_object(Bucket=bucket, Key=key)["Body"].read()


def finish(problems):
    for problem in problems:
        print(f"FAILED:   {problem}")
    if not problems:
        print("PASSED")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
