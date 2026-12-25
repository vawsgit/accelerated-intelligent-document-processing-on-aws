# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Answer the accelerator's extraction requests on Amazon Bedrock AgentCore Runtime.

This file follows the agent contract, version 1: docs/external-extraction/contract-v1.md.
The extraction itself is in ``extract.py``.
"""

import json
import os
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone

import boto3
from bedrock_agentcore import BedrockAgentCoreApp
from extract import Extraction, ExtractionFailed

OUTPUT_BUCKET = os.environ["OUTPUT_BUCKET"]

# Time kept free before the deadline, so that the answer still arrives.
SECONDS_TO_ANSWER = 15

app = BedrockAgentCoreApp()
s3 = boto3.client("s3")

# The response to every request of this session. A retry reaches the same session, because
# the accelerator uses the request ID as the session ID.
runs: dict[str, Future] = {}
runs_lock = threading.Lock()
# A session gets one request and its retries, so these threads never run out.
workers = ThreadPoolExecutor(max_workers=32)


@app.entrypoint
def handle(request):
    """Answer one request."""
    try:
        check(request)
    except ExtractionFailed as e:
        return response(request, usage=[], **failed(e.code, e))

    request_id = request["request_id"]
    with runs_lock:
        repeated = request_id in runs
        if not repeated:
            runs[request_id] = workers.submit(run, request)

    if request["mode"] == "async":
        # The health check says HealthyBusy until complete_async_task. AgentCore ends a
        # session that says Healthy for 15 minutes.
        task = app.add_async_task("extraction")
        workers.submit(write_response, request, task)
        return response(request, status="accepted")

    answer = runs[request_id].result()
    return {**answer, "replayed": True} if repeated else answer


def check(request):
    """Raise ExtractionFailed for a request that this agent cannot or must not serve."""
    if request.get("contract_version") != "1":
        raise ExtractionFailed(
            "unsupported_contract", "this agent supports contract version 1"
        )
    try:
        section = request["section"]
        locations = [page["text_uri"] for page in section["pages"]]
        locations += [page["image_uri"] for page in section["pages"]]
        if request["mode"] == "async":
            locations.append(request["result_uri"])
        seconds_left(request)
        valid = (
            section["pages"]
            and re.fullmatch("[0-9a-f]{64}", request["request_id"])
            and request["mode"] in ("sync", "async")
            and isinstance(section["class_schema"], dict)
        )
        foreign = [
            uri for uri in locations if not uri.startswith(f"s3://{OUTPUT_BUCKET}/")
        ]
    except (AttributeError, KeyError, TypeError, ValueError):
        valid, foreign = False, []
    if not valid:
        raise ExtractionFailed(
            "invalid_request", "the request does not follow the contract"
        )
    if foreign:
        raise ExtractionFailed(
            "invalid_request", "a location is not in the bucket this agent serves"
        )


def run(request):
    """Extract the section, and return the response before the request's deadline."""
    started = time.monotonic()
    extraction = None
    try:
        extraction = Extraction(request["section"])
        work = workers.submit(extraction.run)
        wait([work], timeout=max(0, seconds_left(request) - SECONDS_TO_ANSWER))
        if not work.done():
            extraction.cancel()
            raise ExtractionFailed("deadline_exceeded", "the run took too long")
        outcome = {"status": "succeeded", "result": work.result()}
    except ExtractionFailed as e:
        outcome = failed(e.code, e)
    except Exception as e:
        # Only the kind of error, because its text can quote the document.
        outcome = failed("extraction_failed", type(e).__name__)
    answer = response(
        request,
        **outcome,
        usage=extraction.usage() if extraction else [],
        latency_ms=round((time.monotonic() - started) * 1000),
    )
    reason = answer.get("error", {}).get("code", "")
    app.logger.info("%s: %s %s", answer["request_id"], answer["status"], reason)
    return answer


def write_response(request, task):
    """Write the response of a background run to the location that the request names."""
    try:
        answer = runs[request["request_id"]].result()
        bucket, key = request["result_uri"].removeprefix("s3://").split("/", 1)
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=json.dumps(answer).encode(),
            ContentType="application/json",
        )
    except Exception as e:
        app.logger.error("%s: response not written: %s", request["request_id"], e)
    finally:
        app.complete_async_task(task)


def seconds_left(request):
    deadline = datetime.fromisoformat(request["deadline"])
    return (deadline - datetime.now(timezone.utc)).total_seconds()


def failed(code, message):
    return {"status": "failed", "error": {"code": code, "message": str(message)}}


def response(request, **fields):
    return {
        "contract_version": "1",
        "request_id": request.get("request_id"),
        **fields,
    }


if __name__ == "__main__":
    app.run()
