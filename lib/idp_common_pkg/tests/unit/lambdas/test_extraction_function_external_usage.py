# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The Extraction Lambda in external mode: background runs, and whose usage is recorded.

An agent that replays its answer reports the same usage to each attempt. The usage of a
failed attempt is therefore recorded only when the workflow will not try again.
"""

from __future__ import annotations

import logging
import os
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from idp_common.config.models import IDPConfig
from idp_common.extraction.external import (
    ExternalExtractionError,
    ExternalExtractionTimeout,
)
from idp_common.models import Document, Section, Status
from idp_common.utils.transient_errors import TransientError
from tests.unit._handler_loading import load_with_xray_stubbed

pytestmark = pytest.mark.unit

index = load_with_xray_stubbed(
    "extraction_index_external",
    os.path.join(
        os.path.dirname(__file__),
        "../../../../../patterns/unified/src/extraction_function/index.py",
    ),
)

EXECUTION_ARN = "arn:aws:states:us-east-1:123456789012:execution:workflow:1"
USAGE = {"Extraction/bedrock/us.anthropic.claude-sonnet-5": {"inputTokens": 50}}
EXTERNAL = {
    "mode": "external",
    "external": {
        "runtime_arn": (
            "arn:aws:bedrock-agentcore:us-east-1:123456789012:"
            "runtime/GENAIIDP_a-AbCdEf1234"
        ),
        "qualifier": "v1",
    },
}

CONTEXT = SimpleNamespace(
    function_name="extraction",
    memory_limit_in_mb=2048,
    invoked_function_arn="arn:aws:lambda:us-east-1:123456789012:function:extraction",
    aws_request_id="attempt-1",
    get_remaining_time_in_millis=lambda: 300_000,
)


def _run(
    monkeypatch,
    extraction: dict[str, Any],
    error: Exception | None,
    result_uri: str | None = None,
    **event: Any,
):
    """Run the handler over a service that spends ``USAGE`` and then ends in ``error``.

    Returns the document service and what the extraction service got: the document, and
    the arguments of the call.
    """
    received = []

    def process(document: Document, **kwargs: Any) -> Document:
        received.append((document, kwargs))
        document.metering = dict(USAGE)
        if error:
            raise error
        return document

    def start(document: Document, **kwargs: Any) -> None:
        process(document, **kwargs)

    documents = MagicMock()
    monkeypatch.setenv("WORKING_BUCKET", "")
    monkeypatch.setenv("EXTERNAL_EXTRACTION_CALLBACK_TIMEOUT_SECONDS", "7200")
    monkeypatch.setattr(
        index, "get_config", lambda **_kw: IDPConfig(extraction=extraction)
    )
    monkeypatch.setattr(index, "create_document_service", lambda: documents)
    monkeypatch.setattr(
        index,
        "extraction",
        SimpleNamespace(
            ExtractionService=lambda **_kw: SimpleNamespace(
                process_document_section=process, start_external_run=start
            )
        ),
    )
    document = Document(
        id="doc.pdf",
        input_bucket="in",
        input_key="doc.pdf",
        output_bucket="out",
        status=Status.CLASSIFYING,
        sections=[
            Section(
                section_id="1",
                classification="W2",
                page_ids=["1"],
                extraction_result_uri=result_uri,
            )
        ],
    )
    event = {
        "document": document.to_dict(),
        "section_id": "1",
        "execution_arn": EXECUTION_ARN,
        **event,
    }
    if error:
        with pytest.raises(type(error)):
            index.handler(event, CONTEXT)
    else:
        index.handler(event, CONTEXT)
    return documents, *received[0]


def test_the_usage_of_a_failure_without_a_retry_is_recorded(monkeypatch):
    error = ExternalExtractionError("schema_unsupported", "no")
    documents, *_ = _run(monkeypatch, EXTERNAL, error)
    documents.record_failed_attempt_usage.assert_called_once_with(
        "doc.pdf", EXECUTION_ARN, "attempt-1", USAGE
    )


def test_the_usage_of_a_failure_before_a_retry_is_not_recorded(monkeypatch):
    """Such as an answer that could not be saved because S3 was busy."""
    documents, *_ = _run(monkeypatch, EXTERNAL, TransientError(OSError("SlowDown")))
    documents.record_failed_attempt_usage.assert_not_called()


def test_simple_mode_records_nothing(monkeypatch):
    documents, *_ = _run(monkeypatch, {"mode": "simple"}, ValueError("bad schema"))
    documents.record_failed_attempt_usage.assert_not_called()


def test_a_timeout_keeps_the_name_the_workflow_retries_once(monkeypatch):
    _run(monkeypatch, EXTERNAL, ExternalExtractionTimeout("no answer: timed out"))


def test_the_request_id_can_be_made_when_only_the_event_names_the_execution(
    monkeypatch,
):
    _, document, _ = _run(monkeypatch, EXTERNAL, None)
    assert document.workflow_execution_arn == EXECUTION_ARN


def test_a_step_that_waits_starts_the_agent_and_its_token_is_not_logged(
    monkeypatch, caplog
):
    with caplog.at_level(logging.DEBUG):
        _, document, call = _run(
            monkeypatch, EXTERNAL, None, taskToken="the-secret-token"
        )
    assert (call["task_token"], call["wait_seconds"]) == ("the-secret-token", 7200)
    assert document.workflow_execution_arn == EXECUTION_ARN
    assert "doc.pdf" in caplog.text
    assert "the-secret-token" not in caplog.text


@pytest.mark.parametrize(
    ("in_background", "waited"), [(True, 7200), (False, None), (None, None)]
)
def test_the_section_is_read_from_the_response_only_after_a_wait(
    monkeypatch, in_background, waited
):
    plan = {} if in_background is None else {"external_callback": in_background}
    *_, call = _run(
        monkeypatch, EXTERNAL, None, ShardPlan={"shard_mode": False, **plan}
    )
    assert call["background_wait_seconds"] == waited


def test_the_usage_of_a_failed_start_is_recorded(monkeypatch):
    """The step catches only its timeout, so this failure ends the document."""
    error = ExternalExtractionError("busy", "no capacity")
    documents, *_ = _run(monkeypatch, EXTERNAL, error, taskToken="the-token")
    documents.record_failed_attempt_usage.assert_called_once()


def test_a_section_that_has_a_result_fails_the_step_that_waits(monkeypatch):
    """A return would leave the workflow waiting for a response nobody writes."""
    with pytest.raises(ValueError, match="has a result already"):
        _run(
            monkeypatch,
            EXTERNAL,
            None,
            result_uri="s3://out/doc.pdf/sections/1/result.json",
            taskToken="the-token",
        )
