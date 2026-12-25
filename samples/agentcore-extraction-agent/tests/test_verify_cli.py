# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""The check script, with a stack that processes the uploaded document at once."""

import io
import json
from types import SimpleNamespace

import pytest
import verify_cli

OUTPUTS = {
    "S3InputBucketName": "in",
    "S3OutputBucketName": "out",
    "TrackingTableName": "documents",
}


class Stack:
    """What a run leaves behind. Each test changes one part of it."""

    def __init__(self):
        self.status = ["RUNNING", "COMPLETED"]
        self.pages = {"1": 2, "2": 5}
        self.background = {"2"}
        self.method = "external"
        self.fields = {"wages": 0, "names": [None, "Jane"]}
        self.metering = {"Extraction/bedrock/some-model": {"totalTokens": 1000}}
        self.uploads = []

    def client(self, name):
        return self

    def resource(self, name):
        return SimpleNamespace(Table=lambda table: self)

    def describe_stacks(self, StackName):
        outputs = [{"OutputKey": k, "OutputValue": v} for k, v in OUTPUTS.items()]
        return {"Stacks": [{"Outputs": outputs}]}

    def upload_file(self, path, bucket, key, ExtraArgs):
        self.uploads.append((bucket, key, ExtraArgs["Metadata"]))

    def get_item(self, Key):
        [(_, key, _)] = self.uploads
        assert Key == {"PK": f"doc#{key}", "SK": "none"}
        status = self.status.pop(0) if len(self.status) > 1 else self.status[0]
        if status is None:
            return {}
        sections = [
            {
                "Id": number,
                "Class": "W2",
                "PageIds": list(range(pages)),
                "OutputJSONUri": f"s3://out/{key}/sections/{number}/result.json",
            }
            for number, pages in self.pages.items()
        ]
        record = {"ObjectStatus": status, "WorkflowExecutionArn": "arn"}
        record["Sections"] = sections
        record["Metering"] = json.dumps(self.metering)
        return {"Item": record}

    def get_object(self, Bucket, Key):
        metadata = {"extraction_method": self.method}
        result = {"inference_result": self.fields, "metadata": metadata}
        return {"Body": io.BytesIO(json.dumps(result).encode())}

    def list_objects_v2(self, Bucket, Prefix):
        [(_, key, _)] = self.uploads
        found = [
            n for n in self.background if Prefix == f"{key}/sections/{n}/external/"
        ]
        return {"Contents": [{"Key": f"{Prefix}x.response.json"} for _ in found]}

    def describe_execution(self, executionArn):
        cause = {"errorMessage": "section_too_large: no", "stackTrace": ["line 1"]}
        return {"error": "ExternalExtractionError", "cause": json.dumps(cause)}


@pytest.fixture
def stack(monkeypatch):
    stack = Stack()
    monkeypatch.setattr(verify_cli.boto3, "Session", lambda **_: stack)
    monkeypatch.setattr(verify_cli.time, "sleep", lambda _: None)
    return stack


@pytest.fixture
def check(stack, tmp_path, capsys):
    document = tmp_path / "w2.pdf"
    document.write_bytes(b"%PDF")

    def run(*more):
        arguments = ["--stack-name", "idp", "--config-profile", "external-agent"]
        code = verify_cli.main([*arguments, "--document", str(document), *more])
        return code, capsys.readouterr().out

    return run


def test_everything_works(stack, check):
    code, out = check("--background-from", "3")
    assert code == 0
    assert "section 1: W2, 2 page(s), 2 value(s), in the call\n" in out
    assert "section 2: W2, 5 page(s), 2 value(s), in the background\n" in out
    assert "1000 tokens of some-model" in out
    [(bucket, key, metadata)] = stack.uploads
    assert (bucket, metadata) == ("in", {"config-version": "external-agent"})
    assert key.startswith("verify-external-agent/") and key.endswith("-w2.pdf")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"method": "traditional"}, "no external agent extracted section 1"),
        ({"fields": {"wages": None, "names": []}}, "section 1 has no value"),
        ({"background": set()}, "section 2 did not run in the background"),
        ({"background": {"1", "2"}}, "section 1 ran in the background, which was not"),
        (
            {"metering": {"OCR/textract/pages": {"pages": 1}}},
            "the agent's usage is mis",
        ),
        ({"pages": {}}, "the document has no section"),
        (
            {"status": ["FAILED"]},
            "the document ended as FAILED: ExternalExtractionError section_too_large: no\n",
        ),
    ],
)
def test_each_reason_to_fail_is_named(stack, check, change, reason):
    vars(stack).update(change)
    code, out = check("--background-from", "3")
    assert code == 1
    assert f"FAILED:   {reason}" in out
    assert "PASSED" not in out


@pytest.mark.parametrize(("method", "code"), [("external", 0), ("traditional", 1)])
def test_a_document_that_waits_for_a_person_is_checked(stack, check, method, code):
    # A script that waits for the review reads the last status.
    stack.status = ["RUNNING", "HITL_IN_PROGRESS", "FAILED"]
    stack.method = method
    found, out = check("--background-from", "3")
    assert found == code
    assert "section 2: W2, 5 page(s), 2 value(s), in the background\n" in out


def test_two_checks_at_the_same_moment_use_two_documents(stack, check):
    keys = set()
    for _ in range(2):
        stack.uploads.clear()
        stack.status = ["COMPLETED"]
        check("--background-from", "3")
        keys.add(stack.uploads[0][1])
    assert len(keys) == 2


def test_without_a_threshold_every_section_must_run_in_the_call(stack, check):
    code, out = check()
    assert code == 1
    assert "section 2 ran in the background, which was not expected" in out


@pytest.mark.parametrize(
    ("status", "last"), [("RUNNING", "RUNNING"), (None, "not picked up yet")]
)
def test_a_document_that_does_not_finish(stack, check, status, last):
    stack.status = [status]
    code, out = check("--timeout-minutes", "0")
    assert code == 1
    assert f"after 0 minutes the document's status is {last}" in out
