# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Contract v1 with an external extraction agent: requests, responses and metering."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import idp_common
from idp_common.extraction.external import (
    ExternalExtractionError,
    build_request,
    parse_answer,
    parse_response,
    response_key,
    usage_to_metering,
)
from idp_common.models import Document, Page, Section
from idp_common.utils import failure_metering
from idp_common.utils.transient_errors import is_transient_error

pytestmark = pytest.mark.unit

PACKAGE_DIR = Path(idp_common.__file__).resolve().parents[1]
SCHEMA_DIR = "idp_common/extraction/external/schemas/v1"
EXECUTION_ARN = "arn:aws:states:us-east-1:123456789012:execution:idp:run-1"
DEADLINE = datetime(2026, 12, 24, 10, 15, tzinfo=timezone.utc)
RESULT_URI = "s3://out/doc.pdf/sections/1/external/result.json"
MODEL = "us.anthropic.claude-sonnet-5"
REQUEST_ID = "a" * 64


def _usage(model_id: str = MODEL, **counts: int) -> dict:
    return {
        "model_id": model_id,
        "inputTokens": 0,
        "outputTokens": 0,
        "totalTokens": 0,
        "cacheReadInputTokens": 0,
        "cacheWriteInputTokens": 0,
        **counts,
    }


def _document(**overrides) -> tuple[Document, Section]:
    pages = {
        p: Page(
            page_id=p,
            image_uri=f"s3://out/doc.pdf/pages/{p}/image.jpg",
            parsed_text_uri=f"s3://out/doc.pdf/pages/{p}/result.json",
        )
        for p in ("10", "9", "2")
    }
    section = Section(section_id="1", classification="W2", page_ids=["10", "9", "2"])
    fields = {
        "id": "doc.pdf",
        "workflow_execution_arn": EXECUTION_ARN,
        "trace_id": "1-abc-def",
        "pages": pages,
        "sections": [section],
        **overrides,
    }
    return Document(**fields), section


def _request(mode="sync", result_uri=None, **overrides) -> dict:
    document, section = _document(**overrides)
    return build_request(
        document, section, {"type": "object"}, mode, DEADLINE, result_uri
    )


def _response(**overrides) -> dict:
    """A valid ``succeeded`` response. An override of None removes the field."""
    fields = {
        "contract_version": "1",
        "request_id": REQUEST_ID,
        "status": "succeeded",
        "result": {"Employer": "Example Corp"},
        "usage": [_usage(inputTokens=1200, outputTokens=300, totalTokens=1500)],
        **overrides,
    }
    return {k: v for k, v in fields.items() if v is not None}


def _refused(response) -> ExternalExtractionError:
    with pytest.raises(ExternalExtractionError) as caught:
        parse_response(json.dumps(response))
    return caught.value


class TestBuildRequest:
    def test_a_sync_request_describes_the_section_by_reference_in_page_order(self):
        assert _request() == {
            "contract_version": "1",
            "request_id": hashlib.sha256(f"{EXECUTION_ARN}|1".encode()).hexdigest(),
            "trace_id": "1-abc-def",
            "deadline": "2026-12-24T10:15:00Z",
            "mode": "sync",
            "section": {
                "document_id": "doc.pdf",
                "section_id": "1",
                "class_name": "W2",
                "class_schema": {"type": "object"},
                "pages": [
                    {
                        "page_id": p,
                        "image_uri": f"s3://out/doc.pdf/pages/{p}/image.jpg",
                        "text_uri": f"s3://out/doc.pdf/pages/{p}/result.json",
                    }
                    for p in ("2", "9", "10")
                ],
            },
        }

    def test_an_async_request_names_the_result_location(self):
        assert _request("async", RESULT_URI)["result_uri"] == RESULT_URI

    @pytest.mark.parametrize(
        ("mode", "result_uri"), [("async", None), ("sync", RESULT_URI)]
    )
    def test_the_result_location_belongs_to_async_only(self, mode, result_uri):
        with pytest.raises(ValueError, match="result_uri"):
            _request(mode, result_uri)

    def test_the_deadline_is_sent_in_utc(self):
        document, section = _document()
        local = datetime(2026, 12, 24, 5, 15, tzinfo=timezone(timedelta(hours=-5)))
        request = build_request(document, section, {}, "sync", local)
        assert request["deadline"] == "2026-12-24T10:15:00Z"

    @pytest.mark.parametrize(
        ("missing", "field"),
        [("image_uri", "image_uri"), ("parsed_text_uri", "text_uri")],
    )
    def test_a_page_without_a_reference_is_refused(self, missing, field):
        document, section = _document()
        setattr(document.pages["9"], missing, None)
        with pytest.raises(ValueError, match=rf"pages\[1\]\.{field}"):
            build_request(document, section, {}, "sync", DEADLINE)

    def test_the_request_id_changes_with_the_execution_only(self):
        other_run = _request(workflow_execution_arn=EXECUTION_ARN + "-again")
        assert _request()["request_id"] == _request()["request_id"]
        assert _request()["request_id"] != other_run["request_id"]

    def test_a_document_without_an_execution_is_refused(self):
        """Its request ID would be shared with every other such document."""
        with pytest.raises(ValueError, match="workflow_execution_arn"):
            _request(workflow_execution_arn=None)

    def test_a_document_without_a_trace_sends_none(self):
        assert "trace_id" not in _request(trace_id=None)


class TestParseResponse:
    def test_a_succeeded_response_returns_the_result_and_its_metering(self):
        parsed = parse_response(json.dumps(_response(latency_ms=12)).encode())
        assert parsed.status == "succeeded"
        assert parsed.request_id == REQUEST_ID
        assert parsed.result == {"Employer": "Example Corp"}
        assert parsed.latency_ms == 12
        assert parsed.replayed is False
        assert parsed.metering[f"Extraction/bedrock/{MODEL}"]["inputTokens"] == 1200

    def test_an_accepted_response_needs_no_result_or_usage(self):
        parsed = parse_response(
            json.dumps(_response(status="accepted", result=None, usage=None))
        )
        assert (parsed.status, parsed.result, parsed.metering) == ("accepted", None, {})

    def test_a_replayed_response_is_metered_like_any_other(self):
        usage = [_usage(inputTokens=500, totalTokens=500)]
        parsed = parse_response(json.dumps(_response(replayed=True, usage=usage)))
        assert parsed.replayed is True
        assert parsed.metering[f"Extraction/bedrock/{MODEL}"]["inputTokens"] == 500

    @pytest.mark.parametrize(
        ("override", "location"),
        [
            ({"contract_version": "2"}, "$.contract_version"),
            ({"request_id": "short"}, "$.request_id"),
            ({"status": "done"}, "$.status"),
            ({"confidence": 0.9}, "$ (additionalProperties"),
            ({"result": None}, "$ (required"),
            ({"usage": None}, "$ (required"),
            ({"status": "failed"}, "$ (required"),
            ({"usage": [_usage(inputTokens=-1)]}, "$.usage[0].inputTokens"),
            ({"usage": [_usage(inputTokens=1.5)]}, "$.usage[0].inputTokens"),
            ({"usage": [{"model_id": MODEL, "inputTokens": 1}]}, "$.usage[0]"),
        ],
        ids=lambda value: str(value)[:40],
    )
    def test_a_response_that_breaks_the_contract_is_refused(self, override, location):
        error = _refused(_response(**override))
        assert error.code == "invalid_response"
        assert location in str(error)

    @pytest.mark.parametrize("body", [b"", b"data: {}\n\n", b"\xff\xfe\xfa", b"[]"])
    def test_a_body_that_is_not_a_json_object_is_refused(self, body):
        with pytest.raises(ExternalExtractionError) as caught:
            parse_response(body)
        assert caught.value.code == "invalid_response"
        assert failure_metering(caught.value) == {}

    def test_the_error_does_not_repeat_document_content(self):
        error = _refused(_response(result="Jane Doe, SSN 078-05-1120"))
        assert "$.result (type: object)" in str(error)
        assert "Jane" not in str(error)

    def test_a_failed_response_raises_with_its_code_and_metering(self):
        error = _refused(
            _response(
                status="failed",
                result=None,
                error={"code": "schema_unsupported", "message": "no oneOf"},
                usage=[_usage(inputTokens=800, totalTokens=800)],
            )
        )
        assert error.code == "schema_unsupported"
        assert "no oneOf" in str(error)
        metering = failure_metering(error)
        assert metering[f"Extraction/bedrock/{MODEL}"]["inputTokens"] == 800

    def test_a_failed_response_is_never_retried_whatever_it_says(self):
        """Transient classification reads message text, and this is the agent's own."""
        error = _refused(
            _response(
                status="failed",
                result=None,
                error={"code": "tool_error", "message": "read timed out"},
            )
        )
        assert is_transient_error(error) is False

    def test_an_invalid_response_keeps_its_valid_usage(self):
        error = _refused(_response(result=None))
        metering = failure_metering(error)
        assert metering[f"Extraction/bedrock/{MODEL}"]["totalTokens"] == 1500

    def test_an_invalid_usage_is_not_metered(self):
        error = _refused(_response(usage=[_usage(inputTokens=-5)]))
        assert failure_metering(error) == {}


class TestUsageToMetering:
    def test_every_token_count_is_kept(self):
        counts = {
            "inputTokens": 1200,
            "outputTokens": 300,
            "totalTokens": 1550,
            "cacheReadInputTokens": 40,
            "cacheWriteInputTokens": 10,
        }
        assert usage_to_metering([_usage(**counts)]) == {
            f"Extraction/bedrock/{MODEL}": counts
        }

    def test_entries_of_one_priced_model_are_summed(self):
        metering = usage_to_metering(
            [
                _usage(inputTokens=100, cacheReadInputTokens=7),
                _usage(f"{MODEL}:1m", inputTokens=20, cacheReadInputTokens=3),
                _usage("us.amazon.nova-2-lite-v1:0", inputTokens=5),
            ]
        )
        assert set(metering) == {
            f"Extraction/bedrock/{MODEL}",
            "Extraction/bedrock/us.amazon.nova-2-lite-v1:0",
        }
        assert metering[f"Extraction/bedrock/{MODEL}"]["inputTokens"] == 120
        assert metering[f"Extraction/bedrock/{MODEL}"]["cacheReadInputTokens"] == 10


def test_the_wheel_ships_both_schema_files(tmp_path):
    """Built as ``tests/unit/config/test_default_prompt_files.py`` does: from a copy,
    offline. A Lambda image installs the package, so a file the wheel lacks is a
    Lambda that cannot validate anything."""
    source = tmp_path / "src"
    shutil.copytree(
        PACKAGE_DIR,
        source,
        ignore=shutil.ignore_patterns(
            "build", "dist", "*.egg-info", "__pycache__", ".pytest_cache", "tests"
        ),
    )
    out = tmp_path / "wheel"
    out.mkdir()
    proc = subprocess.run(  # nosec B603 - fixed argv, no shell
        [
            sys.executable,
            "-c",
            "import sys; from setuptools import build_meta; "
            "build_meta.build_wheel(sys.argv[1])",
            str(out),
        ],
        cwd=source,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(source)},
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    (wheel,) = out.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        for name in ("request", "response"):
            schema = json.loads(archive.read(f"{SCHEMA_DIR}/{name}.schema.json"))
            Draft202012Validator.check_schema(schema)


class TestABackgroundResponse:
    def test_its_key_names_the_section_and_the_request(self):
        document, section = _document(input_key="doc.pdf")
        request = build_request(
            document, section, {}, "async", DEADLINE, result_uri=RESULT_URI
        )
        assert response_key(document, section) == (
            f"doc.pdf/sections/1/external/{request['request_id']}.response.json"
        )

    def test_another_run_of_the_document_has_another_key(self):
        document, section = _document()
        first = response_key(document, section)
        document.workflow_execution_arn = EXECUTION_ARN + "-again"
        assert response_key(document, section) != first

    def test_the_answer_must_be_to_the_request_with_the_expected_status(self):
        body = json.dumps(_response()).encode()
        assert parse_answer(body, REQUEST_ID, "succeeded").request_id == REQUEST_ID
        with pytest.raises(ExternalExtractionError, match="another request"):
            parse_answer(body, "b" * 64, "succeeded")
        with pytest.raises(ExternalExtractionError, match="not 'accepted'"):
            parse_answer(body, REQUEST_ID, "accepted")
