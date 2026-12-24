# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The function that wakes a workflow when an external agent has written its response."""

from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

from idp_common.utils.task_tokens import StoredToken
from tests.unit._handler_loading import load_with_xray_stubbed

pytestmark = pytest.mark.unit

completion = load_with_xray_stubbed(
    "external_completion_handler",
    os.path.join(
        os.path.dirname(__file__),
        "../../../../../patterns/unified/src/extraction_function/"
        "external_completion_handler.py",
    ),
)

KEY = "my doc.pdf/sections/1/external/abc.response.json"
EVENT = {"detail": {"bucket": {"name": "out"}, "object": {"key": KEY}}}


@pytest.fixture
def ended(monkeypatch) -> list[str]:
    """The tokens the handler returned. Only ``KEY`` has one."""
    tokens: list[str] = []
    rows = {KEY: StoredToken("token", datetime.now(timezone.utc))}
    monkeypatch.setattr(completion, "read_task_token", rows.get)
    monkeypatch.setattr(completion, "end_wait", lambda t: tokens.append(t) or True)
    return tokens


def test_the_workflow_that_waits_for_the_object_continues(ended):
    completion.handler(EVENT, None)
    assert ended == ["token"]


def test_an_object_nobody_waits_for_is_ignored(ended):
    event = {"detail": {"object": {"key": "other/external/abc.response.json"}}}
    completion.handler(event, None)
    assert ended == []


def test_a_response_after_the_wait_is_ignored(ended, monkeypatch, caplog):
    monkeypatch.setattr(completion, "end_wait", lambda _token: False)
    with caplog.at_level("INFO"):
        completion.handler(EVENT, None)
    assert "no longer waits" in caplog.text


def test_a_failure_is_raised_so_that_lambda_retries_the_event(ended, monkeypatch):
    def fail(_token):
        raise ConnectionError("reset")

    monkeypatch.setattr(completion, "end_wait", fail)
    with pytest.raises(ConnectionError):
        completion.handler(EVENT, None)
