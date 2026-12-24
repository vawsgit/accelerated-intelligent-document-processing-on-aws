# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The rows that let an S3 event end the wait of a workflow step."""

from __future__ import annotations

import json
import logging
import time

import boto3
import pytest
from moto import mock_aws

from idp_common.utils import task_tokens

pytestmark = pytest.mark.unit

KEY = "doc.pdf/sections/1/external/abc.response.json"


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("TRACKING_TABLE", "tracking")
    with mock_aws():
        yield boto3.resource("dynamodb").create_table(
            TableName="tracking",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
        )


def test_a_token_is_found_by_the_key_it_waits_for(table):
    before = time.time()
    task_tokens.store_task_token(KEY, "first", 7200)

    stored = task_tokens.read_task_token(KEY)
    assert stored is not None
    assert stored.token == "first"
    assert before - 1 <= stored.stored_at.timestamp() <= time.time() + 1
    assert task_tokens.read_task_token("another.response.json") is None

    (row,) = table.scan()["Items"]
    assert (row["PK"], row["SK"]) == (f"tasktoken#{KEY}", "none")
    # DynamoDB removes the row a day after the wait.
    assert int(row["ExpiresAfter"]) == pytest.approx(before + 7200 + 86400, abs=5)


def test_a_retry_replaces_the_token(table):
    task_tokens.store_task_token(KEY, "first", 7200)
    task_tokens.store_task_token(KEY, "second", 7200)
    stored = task_tokens.read_task_token(KEY)
    assert stored is not None and stored.token == "second"


class _States:
    class exceptions:
        class TaskTimedOut(Exception):
            pass

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.sent: list[dict] = []

    def send_task_success(self, **kwargs):
        self.sent.append(kwargs)
        if self.error:
            raise self.error


@pytest.mark.parametrize(
    ("error", "continued"), [(None, True), (_States.exceptions.TaskTimedOut(), False)]
)
def test_ending_a_wait_says_whether_the_step_was_still_waiting(
    monkeypatch, error, continued
):
    states = _States(error)
    monkeypatch.setattr(task_tokens.boto3, "client", lambda _name: states)
    assert task_tokens.end_wait("token") is continued
    (sent,) = states.sent
    assert sent["taskToken"] == "token"
    assert json.loads(sent["output"]) == {}


def test_another_error_is_raised_so_that_the_event_is_retried(monkeypatch):
    states = _States(ConnectionError("reset"))
    monkeypatch.setattr(task_tokens.boto3, "client", lambda _name: states)
    with pytest.raises(ConnectionError):
        task_tokens.end_wait("token")


def test_the_token_is_in_no_log_line_at_debug(table, caplog):
    """The AWS SDK logs each request with its content at DEBUG."""
    caplog.set_level(logging.DEBUG)
    task_tokens.store_task_token(KEY, "secret-token", 7200)
    task_tokens.read_task_token(KEY)
    task_tokens.end_wait("secret-token")
    assert "secret-token" not in caplog.text

    # The SDK's own logs are back afterwards, and would have shown it.
    table.put_item(Item={"PK": "x", "SK": "y", "TaskToken": "secret-token"})
    assert "secret-token" in caplog.text
