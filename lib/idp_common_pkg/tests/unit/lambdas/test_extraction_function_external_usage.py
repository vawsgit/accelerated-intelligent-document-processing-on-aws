# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The Extraction Lambda in external mode: which attempt's usage is recorded.

An agent that replays its answer reports the same usage to each attempt. The usage of a
failed attempt is therefore recorded only when the workflow will not try again.
"""

from __future__ import annotations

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


def _run(monkeypatch, extraction: dict[str, Any], error: Exception | None):
    """Run the handler over a service that spends ``USAGE`` and then ends in ``error``.

    Returns the document service and the document that the extraction service got.
    """
    received = []

    def process(document: Document, **_kwargs: Any) -> Document:
        received.append(document)
        document.metering = dict(USAGE)
        if error:
            raise error
        return document

    documents = MagicMock()
    monkeypatch.setenv("WORKING_BUCKET", "")
    monkeypatch.setattr(
        index, "get_config", lambda **_kw: IDPConfig(extraction=extraction)
    )
    monkeypatch.setattr(index, "create_document_service", lambda: documents)
    monkeypatch.setattr(
        index,
        "extraction",
        SimpleNamespace(
            ExtractionService=lambda **_kw: SimpleNamespace(
                process_document_section=process
            )
        ),
    )
    document = Document(
        id="doc.pdf",
        input_bucket="in",
        input_key="doc.pdf",
        output_bucket="out",
        status=Status.CLASSIFYING,
        sections=[Section(section_id="1", classification="W2", page_ids=["1"])],
    )
    event = {
        "document": document.to_dict(),
        "section_id": "1",
        "execution_arn": EXECUTION_ARN,
    }
    if error:
        with pytest.raises(type(error)):
            index.handler(event, CONTEXT)
    else:
        index.handler(event, CONTEXT)
    return documents, received[0]


def test_the_usage_of_a_failure_without_a_retry_is_recorded(monkeypatch):
    error = ExternalExtractionError("schema_unsupported", "no")
    documents, _ = _run(monkeypatch, EXTERNAL, error)
    documents.record_failed_attempt_usage.assert_called_once_with(
        "doc.pdf", EXECUTION_ARN, "attempt-1", USAGE
    )


def test_the_usage_of_a_failure_before_a_retry_is_not_recorded(monkeypatch):
    """Such as an answer that could not be saved because S3 was busy."""
    documents, _ = _run(monkeypatch, EXTERNAL, TransientError(OSError("SlowDown")))
    documents.record_failed_attempt_usage.assert_not_called()


def test_simple_mode_records_nothing(monkeypatch):
    documents, _ = _run(monkeypatch, {"mode": "simple"}, ValueError("bad schema"))
    documents.record_failed_attempt_usage.assert_not_called()


def test_a_timeout_keeps_the_name_the_workflow_retries_once(monkeypatch):
    _run(monkeypatch, EXTERNAL, ExternalExtractionTimeout("no answer: timed out"))


def test_the_request_id_can_be_made_when_only_the_event_names_the_execution(
    monkeypatch,
):
    _, document = _run(monkeypatch, EXTERNAL, None)
    assert document.workflow_execution_arn == EXECUTION_ARN
