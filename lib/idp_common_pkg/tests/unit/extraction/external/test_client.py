# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The call to an external extraction agent, through the real boto3 client.

Only urllib3's ``urlopen`` is replaced, so the request on the wire, the timeout and the
number of attempts are botocore's own and not read back from a mock.
"""

from __future__ import annotations

import io
import json
from urllib.parse import unquote, urlsplit

import pytest
import urllib3
from botocore.httpsession import URLLib3Session

from idp_common.extraction.external import (
    ExternalExtractionError,
    ExternalExtractionTimeout,
    ExternalResult,
    invoke_external_extraction,
)
from idp_common.utils import failure_metering
from idp_common.utils.transient_errors import TransientError, is_transient_error

pytestmark = pytest.mark.unit

#: botocore's real transport, captured before the suite's autouse no-outbound fixture
#: replaces it. It is put back only while ``urlopen`` is replaced, so nothing can leave
#: the process (as in ``tests/unit/bedrock/test_retry_ladder_bounds.py``).
_REAL_SEND = URLLib3Session.send

RUNTIME_ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/GENAIIDP_a-1"
REQUEST_ID = "b" * 64
MODEL = "us.anthropic.claude-sonnet-5"
MODEL_KEY = f"Extraction/bedrock/{MODEL}"


class _StalledBody(io.RawIOBase):
    """A response body whose first read times out."""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        raise TimeoutError("timed out")


class FakeRuntime:
    """What AgentCore Runtime answers, and every request that reached it."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.status = 200
        self.headers = {"content-type": "application/json"}
        self.body: io.IOBase = io.BytesIO()
        self.silent = False
        self.broken = False

    def urlopen(self, pool, method, url, body=None, headers=None, **_kwargs):
        self.requests.append(
            {
                "url": url,
                "body": body,
                "headers": headers,
                "read_timeout": pool.timeout.read_timeout,
            }
        )
        if self.silent:
            raise urllib3.exceptions.ReadTimeoutError(pool, url, "Read timed out.")
        if self.broken:
            raise urllib3.exceptions.ProtocolError("Connection aborted.")
        return urllib3.HTTPResponse(
            body=self.body,
            status=self.status,
            headers=self.headers,
            preload_content=False,
        )

    def answer(self, **overrides) -> None:
        usage = {
            "model_id": MODEL,
            "inputTokens": 100,
            "outputTokens": 20,
            "totalTokens": 120,
            "cacheReadInputTokens": 0,
            "cacheWriteInputTokens": 0,
        }
        response = {
            "contract_version": "1",
            "request_id": REQUEST_ID,
            "status": "succeeded",
            "result": {"Employer": "Example Corp"},
            "usage": [usage],
            **overrides,
        }
        self.body = io.BytesIO(json.dumps(response).encode())

    def refuse(self, status: int, code: str) -> None:
        self.status = status
        self.headers["x-amzn-ErrorType"] = code
        self.body = io.BytesIO(b'{"message": "refused by the test"}')


@pytest.fixture
def runtime(monkeypatch) -> FakeRuntime:
    fake = FakeRuntime()
    monkeypatch.setattr(
        urllib3.connectionpool.HTTPConnectionPool,
        "urlopen",
        lambda pool, *args, **kwargs: fake.urlopen(pool, *args, **kwargs),
    )
    monkeypatch.setattr(URLLib3Session, "send", _REAL_SEND)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAIOSFODNN7EXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    return fake


def _invoke(mode: str = "sync") -> ExternalResult:
    request = {"request_id": REQUEST_ID, "mode": mode}
    return invoke_external_extraction(RUNTIME_ARN, "v1", request, read_timeout=77)


def test_the_request_reaches_the_named_runtime_and_the_answer_comes_back(runtime):
    runtime.answer()
    result = _invoke()

    (sent,) = runtime.requests
    url = urlsplit(sent["url"])
    assert unquote(url.path) == f"/runtimes/{RUNTIME_ARN}/invocations"
    assert url.query == "qualifier=v1"
    headers = {k.lower(): v for k, v in sent["headers"].items()}
    session = headers["x-amzn-bedrock-agentcore-runtime-session-id"]
    assert session in (REQUEST_ID, REQUEST_ID.encode())
    assert json.loads(sent["body"]) == {"request_id": REQUEST_ID, "mode": "sync"}
    assert sent["read_timeout"] == 77
    assert result.result == {"Employer": "Example Corp"}
    assert result.metering[MODEL_KEY]["inputTokens"] == 100


def test_an_async_request_returns_the_acceptance(runtime):
    runtime.answer(status="accepted", result={}, usage=[])
    assert _invoke("async").status == "accepted"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (429, "ThrottlingException"),
        (500, "InternalServerException"),
        (503, "ServiceUnavailableException"),
        (409, "RetryableConflictException"),
    ],
)
def test_a_temporary_refusal_is_retryable_and_was_tried_once(runtime, status, code):
    """Each attempt can start a paid agent run, so only the workflow retries."""
    runtime.refuse(status, code)
    with pytest.raises(TransientError, match=code):
        _invoke()
    assert len(runtime.requests) == 1


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (403, "AccessDeniedException"),
        (404, "ResourceNotFoundException"),
        (400, "ValidationException"),
        (424, "RuntimeClientError"),
    ],
)
def test_a_permanent_refusal_is_not_retryable_and_names_its_code(runtime, status, code):
    runtime.refuse(status, code)
    with pytest.raises(ExternalExtractionError) as caught:
        _invoke()
    assert caught.value.code == code


def test_an_agent_that_does_not_answer_in_time_is_a_timeout(runtime):
    runtime.silent = True
    with pytest.raises(ExternalExtractionTimeout, match="within 77 seconds") as caught:
        _invoke()
    assert len(runtime.requests) == 1
    # The Extraction handler renames what this calls transient to TransientError,
    # which the workflow retries many times instead of once.
    assert not is_transient_error(caught.value)


def test_an_answer_that_stalls_after_its_headers_is_a_timeout(runtime):
    """The body is read after the call returns, so its failure is a separate path."""
    runtime.body = _StalledBody()
    with pytest.raises(ExternalExtractionTimeout):
        _invoke()


def test_a_connection_that_breaks_is_retryable(runtime):
    runtime.broken = True
    with pytest.raises(TransientError, match="ConnectionClosedError"):
        _invoke()


@pytest.mark.parametrize(
    ("mode", "overrides", "message"),
    [
        ("sync", {"request_id": "c" * 64}, "another request"),
        ("sync", {"status": "accepted"}, "'accepted', not 'succeeded'"),
        ("async", {}, "'succeeded', not 'accepted'"),
    ],
)
def test_an_answer_that_does_not_fit_the_request_fails_and_is_metered(
    runtime, mode, overrides, message
):
    runtime.answer(**overrides)
    with pytest.raises(ExternalExtractionError, match=message) as caught:
        _invoke(mode)
    assert caught.value.code == "invalid_response"
    assert failure_metering(caught.value)[MODEL_KEY]["totalTokens"] == 120
