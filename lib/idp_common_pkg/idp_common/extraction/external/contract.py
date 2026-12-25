# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Contract v1 between the accelerator and an external extraction agent.

The two JSON Schema files in ``schemas/v1`` are the definition. This module builds a
request that follows the first and reads a response that must follow the second. The
agent's answer is untrusted input: nothing in it is used before it validates.
"""

from __future__ import annotations

import functools
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import resources
from typing import Any, Literal

from jsonschema import Draft202012Validator, ValidationError

from idp_common.bedrock.model_utils import metering_model_id
from idp_common.models import Document, Section
from idp_common.utils.metering import attach_failure_metering

CONTRACT_VERSION = "1"

#: ``ExternalExtractionError.code`` when the agent's answer breaks the contract.
INVALID_RESPONSE = "invalid_response"

#: ``ExternalExtractionError.code`` when a background run wrote nothing.
NO_RESPONSE = "no_response"

#: Ends the key of every response to an ``async`` request. ``ExternalResultWrittenRule``
#: in ``patterns/unified/template.yaml`` matches it. It is not ``/result.json``, by which
#: other features find the results of a document's sections.
RESPONSE_SUFFIX = ".response.json"

_USAGE_UNITS = (
    "inputTokens",
    "outputTokens",
    "totalTokens",
    "cacheReadInputTokens",
    "cacheWriteInputTokens",
)


class ExternalExtractionError(Exception):
    """The external agent did not extract the section, and a retry will not help.

    ``code`` is the AWS error code of a refused call, the agent's own error code, or
    ``invalid_response``. Usage the agent reported is attached and read with
    ``idp_common.utils.failure_metering``.
    """

    #: Read by ``utils.transient_errors``. The message can hold the agent's own words,
    #: and without this verdict a "read timed out" in them would count as transient and
    #: repeat a paid run.
    retry_later = False

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class ExternalResult:
    """A validated ``succeeded`` or ``accepted`` response."""

    request_id: str
    status: Literal["succeeded", "accepted"]
    result: dict[str, Any] | None
    metering: dict[str, dict[str, int]]
    replayed: bool
    latency_ms: float | None


@functools.cache
def _validator(name: Literal["request", "response"]) -> Draft202012Validator:
    schema = (
        resources.files(__package__)
        .joinpath(f"schemas/v{CONTRACT_VERSION}/{name}.schema.json")
        .read_text(encoding="utf-8")
    )
    return Draft202012Validator(json.loads(schema))


def _describe(errors: list[ValidationError]) -> str:
    """The location and the broken rule of each error, without the offending value.

    ``ValidationError.message`` quotes the value, which can be document content, and
    this text reaches the logs and the Step Functions history.
    """
    return "; ".join(
        f"{e.json_path} ({e.validator}: {e.validator_value})" for e in errors
    )


def request_id(document: Document, section: Section) -> str:
    """The ID of a section's request, the same on every retry of one workflow run.

    Raises:
        ValueError: The document has no ``workflow_execution_arn``.
    """
    if not document.workflow_execution_arn:
        # Hashing an empty ARN would give every such document the same request ID for
        # its section 1, and an agent that replays stored answers would return one
        # document's data for another.
        raise ValueError(
            f"Document {document.id} has no workflow_execution_arn, so no request ID "
            "can be made for its external extraction"
        )
    return hashlib.sha256(
        f"{document.workflow_execution_arn}|{section.section_id}".encode()
    ).hexdigest()


def response_key(document: Document, section: Section) -> str:
    """Where in the output bucket the agent writes its response to an ``async`` request.

    The request ID is in the key, so a response from an earlier run of the document never
    answers a later one.
    """
    return (
        f"{document.input_key}/sections/{section.section_id}/external/"
        f"{request_id(document, section)}{RESPONSE_SUFFIX}"
    )


def build_request(
    document: Document,
    section: Section,
    class_schema: dict[str, Any],
    mode: Literal["sync", "async"],
    deadline: datetime,
    result_uri: str | None = None,
) -> dict[str, Any]:
    """Build the request for one whole section.

    Args:
        document: The document. It needs ``workflow_execution_arn``, and an image and a
            parsed-text URI on every page of the section.
        section: The section to extract.
        class_schema: The JSON Schema of the section's class.
        mode: ``sync`` for an answer in the call, ``async`` for one at ``result_uri``.
        deadline: When the accelerator stops waiting, as a timezone-aware datetime.
        result_uri: Where an ``async`` run writes its response. Only for ``async``.

    Raises:
        ValueError: The document or the arguments cannot make a valid request.
    """
    request: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "request_id": request_id(document, section),
        "deadline": deadline.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "section": {
            "document_id": document.id,
            "section_id": section.section_id,
            "class_name": section.classification,
            "class_schema": class_schema,
            "pages": [
                {
                    "page_id": page_id,
                    "image_uri": document.pages[page_id].image_uri,
                    "text_uri": document.pages[page_id].parsed_text_uri,
                }
                for page_id in sorted(section.page_ids, key=int)
            ],
        },
    }
    if document.trace_id:
        request["trace_id"] = document.trace_id
    if result_uri is not None:
        request["result_uri"] = result_uri

    errors = list(_validator("request").iter_errors(request))
    if errors:
        raise ValueError(f"Invalid external extraction request: {_describe(errors)}")
    return request


def usage_to_metering(usage: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Convert the ``usage`` of a validated response to a metering map.

    The keys are those of the accelerator's own extraction calls, so pricing and
    reporting treat both alike. Entries that name one priced model are summed.
    """
    metering: dict[str, dict[str, int]] = {}
    for entry in usage:
        key = f"Extraction/bedrock/{metering_model_id(entry['model_id'])}"
        units = metering.setdefault(key, dict.fromkeys(_USAGE_UNITS, 0))
        for unit in _USAGE_UNITS:
            units[unit] += entry[unit]
    return metering


def parse_response(body: bytes | str) -> ExternalResult:
    """Validate an agent's response and return it.

    Raises:
        ExternalExtractionError: The body breaks the contract, or its status is
            ``failed``. It carries the metering of the reported usage whenever the
            ``usage`` field itself is valid.
    """
    try:
        response = json.loads(body)
    except ValueError:
        # ``from None``: the decoder's error holds the whole body.
        raise ExternalExtractionError(
            INVALID_RESPONSE, "the agent's response is not JSON"
        ) from None

    errors = list(_validator("response").iter_errors(response))
    metering: dict[str, dict[str, int]] = {}
    if (
        isinstance(response, dict)
        and "usage" in response
        and not any(list(e.absolute_path)[:1] == ["usage"] for e in errors)
    ):
        metering = usage_to_metering(response["usage"])

    if errors:
        raise attach_failure_metering(
            ExternalExtractionError(
                INVALID_RESPONSE,
                f"the agent's response breaks the contract: {_describe(errors)}",
            ),
            metering,
        )
    if response["status"] == "failed":
        error = response["error"]
        raise attach_failure_metering(
            ExternalExtractionError(error["code"], error["message"]), metering
        )
    return ExternalResult(
        request_id=response["request_id"],
        status=response["status"],
        result=response.get("result"),
        metering=metering,
        replayed=response.get("replayed", False),
        latency_ms=response.get("latency_ms"),
    )


def parse_answer(
    body: bytes | str, request_id: str, status: Literal["succeeded", "accepted"]
) -> ExternalResult:
    """:func:`parse_response`, for an answer that must be to ``request_id``.

    Raises:
        ExternalExtractionError: As :func:`parse_response`, and also when the response is
            to another request or has another status than ``status``.
    """
    result = parse_response(body)
    problem = None
    if result.request_id != request_id:
        problem = "the agent answered another request"
    elif result.status != status:
        problem = f"the agent answered '{result.status}', not '{status}'"
    if problem:
        raise attach_failure_metering(
            ExternalExtractionError(INVALID_RESPONSE, problem), result.metering
        )
    return result
