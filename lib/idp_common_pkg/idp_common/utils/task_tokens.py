# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Task tokens of workflow steps that wait for an object in Amazon S3.

A state started with ``.waitForTaskToken`` continues when somebody returns its token. The
function that starts the outside work stores the token here under the key of the object
that will end the wait, and the function that sees the object looks it up.

A token lets its holder end the step, so nothing here logs one, and the AWS SDK, which
logs whole requests at DEBUG, is held above that level during each call.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator

import boto3

from idp_common.dynamodb.client import DynamoDBClient

#: How long a row outlives the wait. A response that comes late is then still recognised.
_KEEP_AFTER_WAIT = timedelta(days=1)


@dataclass(frozen=True)
class StoredToken:
    token: str
    stored_at: datetime


@contextmanager
def _no_request_logs() -> Iterator[None]:
    loggers = [logging.getLogger(name) for name in ("boto3", "botocore")]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(max(logging.INFO, logger.getEffectiveLevel()))
    try:
        yield
    finally:
        for logger, level in zip(loggers, levels):
            logger.setLevel(level)


def _key(object_key: str) -> dict[str, str]:
    # The key and attributes of Blueprint mode's rows (``bda_invoke_function``).
    return {"PK": f"tasktoken#{object_key}", "SK": "none"}


def store_task_token(object_key: str, token: str, wait_seconds: int) -> None:
    """Store the token of a step that waits for ``object_key``, replacing an earlier one."""
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=wait_seconds) + _KEEP_AFTER_WAIT
    with _no_request_logs():
        DynamoDBClient().put_item(
            {
                **_key(object_key),
                "TaskToken": token,
                "TaskTokenTime": now.isoformat(),
                "ExpiresAfter": int(expires.timestamp()),
            }
        )


def read_task_token(object_key: str) -> StoredToken | None:
    """The token stored for ``object_key``, or None."""
    with _no_request_logs():
        item = DynamoDBClient().get_item(_key(object_key), consistent_read=True)
    if not item:
        return None
    return StoredToken(item["TaskToken"], datetime.fromisoformat(item["TaskTokenTime"]))


def end_wait(token: str) -> bool:
    """Let the waiting step continue. False when it has already continued or ended."""
    states = boto3.client("stepfunctions")
    with _no_request_logs():
        try:
            states.send_task_success(taskToken=token, output="{}")
        except states.exceptions.TaskTimedOut:
            return False
    return True
