# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Call an external extraction agent on Amazon Bedrock AgentCore Runtime."""

from __future__ import annotations

import json
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ReadTimeoutError

from idp_common.extraction.external.contract import (
    INVALID_RESPONSE,
    ExternalExtractionError,
    ExternalResult,
    parse_response,
)
from idp_common.timeout_budget import BOTOCORE_TOTAL_MAX_ATTEMPTS
from idp_common.utils.metering import attach_failure_metering
from idp_common.utils.transient_errors import TransientError, raise_if_transient

_WHERE = "external extraction"

#: The status that answers each mode. A failed run raises before this is consulted.
_EXPECTED_STATUS = {"sync": "succeeded", "async": "accepted"}


class ExternalExtractionTimeout(Exception):
    """The agent did not answer before the read timeout.

    The class NAME is the contract: ``ExtractionStep`` in ``workflow.asl.json`` lists it
    with the Lambda timeouts, which are retried once. The transient errors are retried
    many times, and here each retry waits the whole read timeout again.
    """

    #: Read by ``utils.transient_errors``. Without it the "timed out" in the message
    #: makes the Extraction handler rename this error to ``TransientError``.
    retry_later = False


def invoke_external_extraction(
    runtime_arn: str,
    qualifier: str,
    request: dict[str, Any],
    read_timeout: float,
) -> ExternalResult:
    """Send ``request`` to the agent once and return its validated answer.

    Args:
        runtime_arn: ARN of the AgentCore runtime.
        qualifier: The runtime endpoint, which selects the agent's version.
        request: A request from :func:`~.contract.build_request`.
        read_timeout: Seconds to wait for data from the agent. For a ``sync`` request
            it must end at the request's ``deadline``, or one side gives up while the
            other still works.

    Raises:
        ExternalExtractionTimeout: The agent did not answer within ``read_timeout``.
            The workflow retries it once, with the same request ID.
        TransientError: Throttling, a service-side fault, a retryable conflict or any
            other transport failure. The workflow retries it with the same request ID.
        ExternalExtractionError: Anything a retry will not change. It carries the
            metering of any usage the agent reported.
    """
    # A client per call, because the read timeout differs per call. One attempt: each
    # attempt can start a paid agent run, and the workflow owns the retries.
    client = boto3.client(
        "bedrock-agentcore",
        config=Config(
            connect_timeout=10,
            read_timeout=read_timeout,
            retries={
                "total_max_attempts": BOTOCORE_TOTAL_MAX_ATTEMPTS,
                "mode": "standard",
            },
        ),
    )
    try:
        body = client.invoke_agent_runtime(
            agentRuntimeArn=runtime_arn,
            qualifier=qualifier,
            runtimeSessionId=request["request_id"],
            contentType="application/json",
            accept="application/json",
            payload=json.dumps(request).encode("utf-8"),
        )["response"].read()
    except ReadTimeoutError as e:
        raise ExternalExtractionTimeout(
            f"the agent did not answer within {read_timeout:.0f} seconds"
        ) from e
    except (ClientError, BotoCoreError) as e:
        code = type(e).__name__
        if isinstance(e, ClientError):
            code = e.response.get("Error", {}).get("Code") or code
        # AWS documents this one as temporary. It is not in the shared vocabulary of
        # ``transient_errors``, which would change retries for every service.
        if code == "RetryableConflictException":
            raise TransientError(e, _WHERE) from e
        raise_if_transient(e, _WHERE)
        raise ExternalExtractionError(code, str(e)) from e

    result = parse_response(body)
    expected = _EXPECTED_STATUS[request["mode"]]
    problem = None
    if result.request_id != request["request_id"]:
        problem = "the agent answered another request"
    elif result.status != expected:
        problem = (
            f"the agent answered '{result.status}' to a '{request['mode']}' request, "
            f"which needs '{expected}'"
        )
    if problem:
        raise attach_failure_metering(
            ExternalExtractionError(INVALID_RESPONSE, problem), result.metering
        )
    return result
