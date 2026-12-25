# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The agent against the contract's schema files, with Amazon Bedrock and S3 replaced."""

import functools
import io
import json
import logging
import threading
import time
from concurrent.futures import wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import app
import extract
import pytest
from botocore.exceptions import ClientError
from jsonschema import Draft202012Validator
from starlette.testclient import TestClient
from strands.models import BedrockModel

SCHEMAS = (
    Path(__file__).resolve().parents[3]
    / "lib/idp_common_pkg/idp_common/extraction/external/schemas/v1"
)
MODEL = "us.anthropic.claude-sonnet-5"
PAGE_TEXT = "Employee Jane Roe earned 48500"

W2 = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "W2",
    "x-aws-idp-document-type": "W2",
    "type": "object",
    "properties": {
        "wages": {"type": "number", "x-aws-idp-evaluation-method": "NUMERIC_EXACT"}
    },
}


def follows_contract(value, name):
    schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text())
    Draft202012Validator(schema).validate(value)
    return value


def reply(*tool_calls, stop="tool_use", tokens=(900, 100)):
    """One streamed answer of the model. A tool call is ``(name, input)``."""
    events = [{"messageStart": {"role": "assistant"}}]
    for number, (name, tool_input) in enumerate(tool_calls):
        tool = {"toolUseId": f"call-{number}", "name": name}
        delta = {"toolUse": {"input": json.dumps(tool_input)}}
        events += [
            {"contentBlockStart": {"start": {"toolUse": tool}}},
            {"contentBlockDelta": {"delta": delta}},
            {"contentBlockStop": {}},
        ]
    if not tool_calls:
        events += [
            {"contentBlockDelta": {"delta": {"text": "I read the page."}}},
            {"contentBlockStop": {}},
        ]
    usage = {
        "inputTokens": tokens[0],
        "outputTokens": tokens[1],
        "totalTokens": sum(tokens),
    }
    metadata = {"usage": usage, "metrics": {"latencyMs": 1}}
    return [*events, {"messageStop": {"stopReason": stop}}, {"metadata": metadata}]


def fields(**values):
    return reply(("return_fields", {"fields": values}))


class Bedrock:
    """Gives the prepared answers in order. An exception among them is raised."""

    meta = SimpleNamespace(region_name="us-east-1")

    def __init__(self):
        self.answers = []
        self.requests = []
        self.may_answer = threading.Event()
        self.may_answer.set()

    def converse_stream(self, **request):
        # A copy, because Strands appends to the same list of messages later.
        self.requests.append({**request, "messages": list(request["messages"])})
        self.may_answer.wait(10)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"stream": answer}


class S3:
    def __init__(self):
        self.objects = {}
        self.reads = []
        self.writes = []

    def get_object(self, Bucket, Key):
        self.reads.append(Key)
        if Key not in self.objects:
            error = {"Error": {"Code": "AccessDenied", "Message": PAGE_TEXT}}
            raise ClientError(error, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.writes.append((f"s3://{Bucket}/{Key}", json.loads(Body)))


@pytest.fixture(autouse=True)
def forget_runs():
    app.runs.clear()


@pytest.fixture
def bedrock(monkeypatch):
    fake = Bedrock()
    session = SimpleNamespace(region_name="us-east-1", client=lambda **_: fake)
    model = functools.partial(BedrockModel, boto_session=session)
    monkeypatch.setattr(extract, "BedrockModel", model)
    yield fake
    # A failed test can leave a run behind, which must not meet the real clients.
    fake.may_answer.set()
    wait(app.runs.values(), timeout=10)


@pytest.fixture
def s3(monkeypatch):
    fake = S3()
    monkeypatch.setattr(extract, "s3", fake)
    monkeypatch.setattr(app, "s3", fake)
    return fake


@pytest.fixture
def make_request(s3):
    def make(pages=1, mode="sync", schema=W2):
        root = "docs/w2.pdf"
        for number in range(1, pages + 1):
            page = f"{root}/pages/{number}"
            s3.objects[f"{page}/result.json"] = json.dumps({"text": PAGE_TEXT}).encode()
            s3.objects[f"{page}/image.jpg"] = b"image %d" % number
        deadline = datetime.now(timezone.utc) + timedelta(minutes=10)
        request = {
            "contract_version": "1",
            "request_id": "1234abcd" * 8,
            "deadline": deadline.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": mode,
            "section": {
                "document_id": root,
                "section_id": "1",
                "class_name": "W2",
                "class_schema": schema,
                "pages": [
                    {
                        "page_id": str(number),
                        "text_uri": f"s3://idp-output/{root}/pages/{number}/result.json",
                        "image_uri": f"s3://idp-output/{root}/pages/{number}/image.jpg",
                    }
                    for number in range(1, pages + 1)
                ],
            },
        }
        if mode == "async":
            request["result_uri"] = (
                f"s3://idp-output/{root}/sections/1/external/x.response.json"
            )
        return follows_contract(request, "request")

    return make


def handle(request):
    return follows_contract(app.handle(request), "response")


def until(condition):
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end, "nothing happened for 10 seconds"
        time.sleep(0.005)


def content(message, kind):
    return [block[kind] for block in message["content"] if kind in block]


# --- A result in the call -----------------------------------------------------------


def test_one_page_form_over_http(bedrock, make_request):
    bedrock.answers = [fields(wages=48500)]

    http = TestClient(app.app).post("/invocations", json=make_request())

    answer = follows_contract(http.json(), "response")
    assert (http.status_code, answer["status"]) == (200, "succeeded")
    assert answer["result"] == {"wages": 48500}
    assert answer["usage"] == [
        {
            "model_id": MODEL,
            "inputTokens": 900,
            "outputTokens": 100,
            "totalTokens": 1000,
            "cacheReadInputTokens": 0,
            "cacheWriteInputTokens": 0,
        }
    ]
    assert "replayed" not in answer
    assert bedrock.requests[0]["modelId"] == MODEL
    assert bedrock.requests[0]["inferenceConfig"]["maxTokens"] == 32000
    question = bedrock.requests[0]["messages"][0]
    assert PAGE_TEXT in content(question, "text")[0]
    assert content(question, "image")[0]["source"]["bytes"] == b"image 1"


def test_a_page_image_is_opened_on_request_and_all_calls_are_counted(
    bedrock, make_request
):
    bedrock.answers = [reply(("view_page", {"page_id": "2"})), fields(wages=1)]

    answer = handle(make_request(pages=3))

    assert answer["usage"][0]["inputTokens"] == 1800
    first, second = bedrock.requests
    assert content(first["messages"][0], "image") == []
    result = content(second["messages"][-1], "toolResult")[0]
    assert content(result, "image")[0]["source"]["bytes"] == b"image 2"


def test_the_model_gets_the_class_with_its_references(bedrock, make_request):
    address = {"type": "object", "properties": {"ZIP Code": {"type": "string"}}}
    schema = {
        **W2,
        "$defs": {"Address": {**address, "x-aws-idp-evaluation-method": "LLM"}},
        "properties": {
            # Claude refuses a name with a space at the top level of a tool's input.
            "Account Number": {
                "type": "string",
                "x-aws-idp-evaluation-method": "EXACT",
            },
            "Addresses": {"type": "array", "items": {"$ref": "#/$defs/Address"}},
        },
    }
    bedrock.answers = [fields()]

    handle(make_request(schema=schema))

    tools = {
        tool["toolSpec"]["name"]: tool["toolSpec"]["inputSchema"]["json"]
        for tool in bedrock.requests[0]["toolConfig"]["tools"]
        if "toolSpec" in tool
    }
    # A page that tells the model to do something else finds no other tool.
    assert set(tools) == {"view_page", "return_fields"}
    tool = tools["return_fields"]
    assert tool["$defs"] == {"Address": address}
    properties = tool["properties"]["fields"]["properties"]
    assert properties["Account Number"]["type"] == "string"
    assert properties["Addresses"]["items"] == {"$ref": "#/$defs/Address"}
    for key in ("x-aws-idp-", "$id", "$schema"):
        assert key not in json.dumps(tool)


def test_the_image_limit_and_an_unknown_page_open_nothing(bedrock, make_request, s3):
    looks = [("view_page", {"page_id": "s3://idp-output/other"})]
    looks += [("view_page", {"page_id": "1"})] * (extract.MAX_IMAGES + 1)
    bedrock.answers = [reply(*looks), fields(wages=1)]

    handle(make_request(pages=2))

    assert len([key for key in s3.reads if key.endswith(".jpg")]) == extract.MAX_IMAGES
    results = content(bedrock.requests[1]["messages"][-1], "toolResult")
    assert [r["status"] for r in results].count("error") == 2


def test_the_model_is_reminded_once_to_return_fields(bedrock, make_request):
    bedrock.answers = [reply(stop="end_turn"), fields(wages=1)]
    assert handle(make_request())["result"] == {"wages": 1}

    app.runs.clear()
    bedrock.answers = [reply(stop="end_turn"), reply(stop="end_turn")]
    answer = handle(make_request())
    assert answer["error"]["code"] == "no_fields_returned"
    assert answer["usage"][0]["inputTokens"] == 1800


@pytest.mark.parametrize("wrong", ["48500", {"fields": {"wages": 1}}, None])
def test_fields_in_the_wrong_shape_are_asked_for_again(bedrock, make_request, wrong):
    bedrock.answers = [reply(("return_fields", {"fields": wrong})), fields(wages=1)]
    assert handle(make_request())["result"] == {"wages": 1}


def test_a_page_without_any_field_gives_an_empty_result(bedrock, make_request):
    bedrock.answers = [fields()]
    assert handle(make_request())["result"] == {}


# --- Failures -----------------------------------------------------------------------


def test_output_limit(bedrock, make_request):
    bedrock.answers = [reply(stop="max_tokens")]
    answer = handle(make_request())
    assert answer["error"]["code"] == "output_limit_reached"
    assert answer["usage"][0]["outputTokens"] == 100


def test_section_that_does_not_fit_into_the_model(bedrock, make_request):
    error = {
        "Code": "ValidationException",
        "Message": "Input is too long for requested model",
    }
    bedrock.answers = [ClientError({"Error": error}, "ConverseStream")]
    answer = handle(make_request())
    assert answer["error"]["code"] == "section_too_large"
    assert answer["usage"] == []


def test_no_error_or_log_quotes_the_document(bedrock, make_request, s3, caplog, capfd):
    caplog.set_level(logging.DEBUG, logger="bedrock_agentcore")
    error = {"Code": "ValidationException", "Message": f"Bad text: {PAGE_TEXT}"}
    bedrock.answers = [
        reply(("view_page", {"page_id": "1"})),
        ClientError({"Error": error}, "ConverseStream"),
    ]
    answer = handle(make_request(pages=2))
    assert answer["error"] == {
        "code": "extraction_failed",
        "message": "ConverseStream failed with ValidationException",
    }
    assert answer["usage"][0]["inputTokens"] == 900

    app.runs.clear()
    request = make_request()
    s3.objects.clear()
    answer = handle(request)
    assert answer["error"]["message"] == "GetObject failed with AccessDenied"

    # Strands logs the error of a tool that fails, and the run goes on.
    app.runs.clear()
    bedrock.answers = [reply(("view_page", {"page_id": "1"})), fields(wages=48500)]
    request = make_request(pages=2)
    del s3.objects["docs/w2.pdf/pages/1/image.jpg"]
    assert handle(request)["status"] == "succeeded"

    printed = "".join(capfd.readouterr()) + caplog.text
    assert "1234abcd" in printed
    for secret in ("Jane Roe", "48500"):
        assert secret not in printed


def test_an_agent_that_cannot_start_is_a_failed_run(make_request, monkeypatch):
    def broken(*_):
        raise RuntimeError(PAGE_TEXT)

    monkeypatch.setattr(app, "Extraction", broken)
    answer = handle(make_request())
    assert answer["error"] == {"code": "extraction_failed", "message": "RuntimeError"}


def test_another_contract_version(bedrock, make_request, s3):
    answer = handle({**make_request(), "contract_version": "2"})
    assert answer["error"]["code"] == "unsupported_contract"
    assert (s3.reads, bedrock.requests) == ([], [])


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.pop("section"),
        lambda r: r.pop("result_uri"),
        lambda r: r.update(mode="batch"),
        lambda r: r.update(deadline="soon"),
        lambda r: r["section"].update(pages=[]),
        lambda r: r["section"].update(class_schema=None),
        lambda r: r.update(result_uri="s3://other/x.response.json"),
        lambda r: r["section"]["pages"][0].update(text_uri="s3://other/result.json"),
        lambda r: r["section"]["pages"][0].update(image_uri="s3://idp-output-2/1.jpg"),
    ],
)
def test_a_wrong_request_is_refused_in_the_call(bedrock, make_request, s3, change):
    request = make_request(mode="async")
    change(request)
    assert handle(request)["error"]["code"] == "invalid_request"
    assert (s3.reads, bedrock.requests, app.runs) == ([], [], {})


def test_the_run_ends_before_the_deadline(bedrock, make_request, monkeypatch):
    request = make_request(pages=2)
    # Half a second is left for the run.
    monkeypatch.setattr(app, "SECONDS_TO_ANSWER", app.seconds_left(request) - 0.5)
    bedrock.answers = [reply(("view_page", {"page_id": "1"})), fields(wages=1)]
    ready = bedrock.converse_stream

    def slow_second_call(**call):
        if len(bedrock.requests) == 1:
            bedrock.may_answer.clear()
        return ready(**call)

    bedrock.converse_stream = slow_second_call
    try:
        answer = handle(request)
    finally:
        bedrock.may_answer.set()

    assert app.seconds_left(request) > 0
    assert answer["error"]["code"] == "deadline_exceeded"
    assert answer["usage"][0]["inputTokens"] == 900


def test_a_cancelled_run_calls_the_model_no_more(bedrock, make_request):
    bedrock.may_answer.clear()
    bedrock.answers = [reply(("view_page", {"page_id": "1"})), fields(wages=1)]
    run = extract.Extraction(make_request(pages=2)["section"])
    work = app.workers.submit(run.run)
    until(lambda: bedrock.requests)
    run.cancel()
    bedrock.may_answer.set()
    assert work.exception(10).code == "no_fields_returned"
    assert len(bedrock.requests) == 1


# --- Background runs ----------------------------------------------------------------


def health():
    return TestClient(app.app).get("/ping").json()["status"]


@pytest.mark.parametrize("outcome", ["succeeded", "failed"])
def test_a_background_run(bedrock, make_request, s3, outcome):
    bedrock.may_answer.clear()
    last = fields(wages=1) if outcome == "succeeded" else RuntimeError("no")
    bedrock.answers = [reply(("view_page", {"page_id": "1"})), last]
    request = make_request(pages=3, mode="async")

    assert handle(request) == {
        "contract_version": "1",
        "request_id": request["request_id"],
        "status": "accepted",
    }
    assert (health(), s3.writes) == ("HealthyBusy", [])

    bedrock.may_answer.set()
    until(lambda: health() == "Healthy")
    [(uri, answer)] = s3.writes
    assert uri == request["result_uri"]
    assert follows_contract(answer, "response")["status"] == outcome
    assert answer["usage"][0]["inputTokens"] == (
        1800 if outcome == "succeeded" else 900
    )


def test_a_response_that_cannot_be_written_ends_the_busy_state(
    bedrock, make_request, s3, monkeypatch, caplog
):
    def refused(**_):
        raise ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")

    monkeypatch.setattr(s3, "put_object", refused)
    bedrock.answers = [fields(wages=1)]
    handle(make_request(mode="async"))
    until(lambda: health() == "Healthy")
    assert "response not written" in caplog.text


# --- A repeated request -------------------------------------------------------------


def test_a_retry_after_the_run_returns_the_same_answer(bedrock, make_request):
    bedrock.answers = [fields(wages=1)]
    first = handle(make_request())
    assert handle(make_request()) == {**first, "replayed": True}
    assert len(bedrock.requests) == 1


def test_a_retry_during_the_run_waits_for_it(bedrock, make_request):
    bedrock.may_answer.clear()
    bedrock.answers = [fields(wages=1)]
    first = app.workers.submit(handle, make_request())
    until(lambda: bedrock.requests)
    second = app.workers.submit(handle, make_request())
    time.sleep(0.05)
    assert not second.done()
    bedrock.may_answer.set()
    assert second.result(10) == {**first.result(10), "replayed": True}
    assert len(bedrock.requests) == 1


def test_a_repeated_background_request_writes_the_response_again(
    bedrock, make_request, s3
):
    bedrock.answers = [fields(wages=1)]
    for writes in (1, 2):
        assert handle(make_request(mode="async"))["status"] == "accepted"
        until(lambda: len(s3.writes) == writes)
    assert s3.writes[0] == s3.writes[1]
    assert len(bedrock.requests) == 1
