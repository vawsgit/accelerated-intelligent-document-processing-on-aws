# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""``ExtractionService`` in external mode, with only S3 and the agent replaced.

The fake agent answers with response bodies, which the real ``parse_response`` reads. Any
model call of the accelerator's own fails the test that made it.
"""

from __future__ import annotations

import io
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError

from idp_common import metrics
from idp_common.config.models import IDPConfig
from idp_common.extraction.external import (
    ExternalExtractionError,
    ExternalExtractionTimeout,
    parse_answer,
    response_key,
)
from idp_common.extraction.service import ExtractionOutputIncomplete, ExtractionService
from idp_common.models import Document, Page, Section
from idp_common.utils.task_tokens import StoredToken
from idp_common.utils.transient_errors import TransientError, is_transient_error

pytestmark = pytest.mark.unit

#: Taken before ``world`` replaces it.
PUT_METRIC = metrics.put_metric

RUNTIME_ARN = (
    "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/GENAIIDP_a-AbCdEf1234"
)
MODEL = "us.anthropic.claude-sonnet-5"
MODEL_KEY = f"Extraction/bedrock/{MODEL}"

INVOICE: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "Invoice",
    "x-aws-idp-document-type": "Invoice",
    "type": "object",
    "description": "An invoice",
    "properties": {
        "number": {"type": "string", "description": "The invoice number"},
        "total": {"type": "number", "description": "The total"},
        "due": {"type": "string", "format": "date", "description": "The due date"},
    },
}


def _usage(tokens: int) -> list[dict[str, Any]]:
    return [
        {
            "model_id": MODEL,
            "inputTokens": tokens,
            "outputTokens": 20,
            "totalTokens": tokens + 20,
            "cacheReadInputTokens": 7,
            "cacheWriteInputTokens": 3,
        }
    ]


REQUESTED_AT = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


class NoSuchKey(Exception):
    pass


class World:
    """The agent, the S3 objects and the metrics of one test."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.answer: dict[str, Any] = {
            "status": "succeeded",
            "result": {"number": "A-1", "total": 12.5, "due": "2026-01-31"},
            "usage": _usage(100),
        }
        self.error: Exception | None = None
        self.page_text = "Invoice A-1"
        self.saved: dict[str, Any] | None = None
        self.save_error: Exception | None = None
        self.read_error: Exception | None = None
        self.metrics: dict[str, list[float]] = {}
        #: Key in the output bucket -> (body, time written).
        self.stored: dict[str, tuple[bytes, datetime]] = {}
        self.tokens: dict[str, StoredToken] = {}

    def invoke(self, runtime_arn, qualifier, request, read_timeout):
        self.calls.append(
            {
                "runtime_arn": runtime_arn,
                "qualifier": qualifier,
                "request": request,
                "read_timeout": read_timeout,
            }
        )
        if self.error:
            raise self.error
        body = {
            "contract_version": "1",
            "request_id": request["request_id"],
            **self.answer,
        }
        status = "accepted" if request["mode"] == "async" else "succeeded"
        return parse_answer(json.dumps(body), request["request_id"], status)

    def fail(self, code: str, message: str, usage: list | None = None) -> None:
        self.answer = {
            "status": "failed",
            "error": {"code": code, "message": message},
            "usage": usage or [],
        }

    def write(self, content, bucket, key, content_type=None):
        if self.save_error:
            raise self.save_error
        self.saved = content

    def put_metric(self, name, value, unit="Count", **_kwargs):
        self.metrics.setdefault(name, []).append(value)

    def store_token(self, key, token, wait_seconds):
        self.tokens[key] = StoredToken(token, REQUESTED_AT)

    def write_response(self, document: Document, minutes: float = 40, **overrides):
        """What the agent does at the end of a background run."""
        section = document.sections[0]
        key = response_key(document, section)
        body = {
            "contract_version": "1",
            "request_id": key.rsplit("/", 1)[-1].removesuffix(".response.json"),
            **self.answer,
            **overrides,
        }
        written = REQUESTED_AT + timedelta(minutes=minutes)
        self.stored[key] = (json.dumps(body).encode(), written)

    def get_object(self, Bucket, Key):
        assert Bucket == "out"
        if self.read_error:
            raise self.read_error
        if Key not in self.stored:
            raise NoSuchKey(Key)
        body, written = self.stored[Key]
        return {"Body": io.BytesIO(body), "LastModified": written}


@pytest.fixture
def world(monkeypatch) -> World:
    w = World()

    def no_model_call(*_args, **_kwargs):
        raise AssertionError("external mode called a model of the accelerator's own")

    service = "idp_common.extraction.service"
    monkeypatch.setattr(f"{service}.invoke_external_extraction", w.invoke)
    monkeypatch.setattr(f"{service}.bedrock.invoke_model", no_model_call)
    monkeypatch.setattr(f"{service}.metrics.put_metric", w.put_metric)
    monkeypatch.setattr("idp_common.s3.get_text_content", lambda uri: w.page_text)
    monkeypatch.setattr("idp_common.s3.write_content", w.write)
    client = SimpleNamespace(
        get_object=w.get_object, exceptions=SimpleNamespace(NoSuchKey=NoSuchKey)
    )
    monkeypatch.setattr("idp_common.s3.get_s3_client", lambda: client)
    monkeypatch.setattr(f"{service}.store_task_token", w.store_token)
    monkeypatch.setattr(f"{service}.read_task_token", w.tokens.get)
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    return w


def _document(pages: int = 1, classification: str = "Invoice") -> Document:
    ids = [str(n) for n in range(1, pages + 1)]
    return Document(
        id="doc.pdf",
        input_bucket="in",
        input_key="doc.pdf",
        output_bucket="out",
        workflow_execution_arn="arn:aws:states:us-east-1:123456789012:execution:w:1",
        num_pages=pages,
        pages={
            n: Page(
                page_id=n,
                image_uri=f"s3://out/doc.pdf/pages/{n}/image.jpg",
                parsed_text_uri=f"s3://out/doc.pdf/pages/{n}/result.json",
            )
            for n in ids
        },
        sections=[Section(section_id="1", classification=classification, page_ids=ids)],
    )


def _service(schema: dict[str, Any] | None = None, **extraction: Any):
    config = IDPConfig(
        classes=[schema or INVOICE],
        extraction={
            "mode": "external",
            "external": {"runtime_arn": RUNTIME_ARN, "qualifier": "v1"},
            **extraction,
        },
    )
    return ExtractionService(config=config)


def _extract(
    document: Document | None = None, deadline_epoch: float | None = None, **kwargs: Any
) -> Document:
    return _service(**kwargs).process_document_section(
        document or _document(), "1", deadline_epoch=deadline_epoch
    )


class TestTheAgentExtractsTheSection:
    def test_one_request_carries_the_section_and_its_answer_is_saved(self, world):
        document = _extract(_document(pages=2))

        (call,) = world.calls
        assert (call["runtime_arn"], call["qualifier"]) == (RUNTIME_ARN, "v1")
        section = call["request"]["section"]
        assert section["class_name"] == "Invoice"
        assert set(section["class_schema"]["properties"]) == {"number", "total", "due"}
        assert [page["page_id"] for page in section["pages"]] == ["1", "2"]

        assert world.saved["inference_result"] == world.answer["result"]
        assert document.sections[0].extraction_result_uri.endswith("/result.json")
        assert document.metering[MODEL_KEY]["inputTokens"] == 100
        assert document.errors == []

    def test_a_field_outside_the_class_schema_is_not_saved(self, world):
        world.answer["result"]["ssn"] = "123-45-6789"
        _extract()
        assert set(world.saved["inference_result"]) == {"number", "total", "due"}

    def test_values_are_repaired_as_in_simple_mode(self, world):
        world.answer["result"]["total"] = "$1,234.00"
        _extract()
        assert world.saved["inference_result"]["total"] == 1234.0
        assert world.saved["metadata"]["validation"]["valid"] is True

    def test_a_multi_instance_class_keeps_every_record(self, world):
        world.answer["result"] = {
            "instances": [{"number": "A-1"}, {"number": "A-2"}],
        }
        document = _extract(schema={**INVOICE, "x-aws-idp-multi-instance": True})
        sent = world.calls[0]["request"]["section"]["class_schema"]
        assert set(sent["properties"]) == {"instances"}
        assert len(world.saved["inference_result"]["instances"]) == 2
        assert document.sections[0].instance_count == 2

    def test_an_excluded_section_is_not_sent(self, world, monkeypatch):
        stub = "s3://out/doc.pdf/sections/1/result.json"
        monkeypatch.setattr(
            "idp_common.section_exclusion.write_skipped_stub", lambda *a, **k: stub
        )
        document = _document()
        document.sections[0].excluded = True
        _extract(document)
        assert world.calls == []
        assert document.sections[0].extraction_result_uri == stub

    def test_a_class_without_fields_is_not_sent(self, world):
        _extract(schema={**INVOICE, "properties": {}})
        assert world.calls == []
        assert world.saved["metadata"]["skipped_due_to_empty_attributes"] is True

    def test_a_large_section_is_not_split(self, world, monkeypatch):
        sharded = {"runtime": "step_functions", "max_concurrent_batches": 10}
        document = _document(pages=120)
        world.page_text = "word " * 5_000
        plan = _service(agentic=sharded).plan_section_shards(document, "1")
        assert plan["shard_mode"] is False
        # The same settings split the section in advanced mode.
        advanced = _service(agentic=sharded, mode="advanced")
        monkeypatch.setattr(advanced, "_load_document_images", lambda *a, **k: [])
        assert advanced.plan_section_shards(document, "1")["shard_mode"] is True


class TestNoModelOfTheAcceleratorsOwn:
    """``world`` fails the test on any Bedrock call."""

    def test_escalation_only_records_the_failure(self, world):
        world.answer["result"]["due"] = "end of month"
        _extract(validation={"fail_action": "escalate", "escalation_model": MODEL})
        validation = world.saved["metadata"]["validation"]
        assert validation["valid"] is False
        assert validation["escalated"] is False
        assert validation["mode"] == "external"
        assert world.saved["inference_result"]["due"] == "end of month"

    def test_integrated_confidence_is_left_to_the_assessment_step(self, world):
        _extract(confidence={"enabled": True, "mode": "integrated"})
        # The Assessment step skips a section that already has this key.
        assert "explainability_info" not in world.saved
        metadata = world.saved["metadata"]
        assert metadata["confidence_mode_effective"] == "separate"
        assert "external agent" in metadata["confidence_mode_downgraded_reason"]


class TestTheResultSaysWhoExtractedIt:
    def test_the_metadata_names_the_agent(self, world):
        world.answer["replayed"] = True
        schema = {**INVOICE, "x-aws-idp-extraction-model": "us.amazon.nova-pro-v1:0"}
        _extract(schema=schema)
        metadata = world.saved["metadata"]
        assert metadata["extraction_method"] == "external"
        assert metadata["extraction_model"] == "GENAIIDP_a/v1"
        assert metadata["extraction_model_overridden"] is False
        assert metadata["external_agent"] == {
            "runtime_arn": RUNTIME_ARN,
            "qualifier": "v1",
            "replayed": True,
        }
        assert "prompt_cache" not in metadata

    def test_the_report_gives_no_advice_about_extraction_modes(self, world):
        """One answer that raises every issue whose text depends on the mode."""
        rows = {
            "type": "array",
            "minItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "day": {"type": "string"},
                    "text": {"type": "string"},
                    "amount": {"type": "number"},
                },
            },
        }
        properties = {
            **INVOICE["properties"],
            "lines": rows,
            "notes": {"type": "array", "items": {"type": "string"}},
            "fees": {"type": "array", "items": {"type": "string"}},
        }
        table = ["| day | text | amount |", "| --- | --- | --- |"]
        table += [f"| {n} | row {n} | {n} |" for n in range(60)]
        world.page_text = "\n".join(table)
        world.answer["result"].update(
            lines=[{"day": "1", "text": "row 1", "amount": 1}],
            notes=[],
            fees="none listed, see page 3",
            extra="off schema",
        )
        _extract(schema={**INVOICE, "properties": properties})

        codes = {i["code"] for i in world.saved["metadata"]["processing_issues"]}
        assert codes >= {
            "extraction_incomplete",
            "extraction_list_field_not_a_list",
            "extraction_rows_below_ocr_estimate",
            "extraction_off_schema_fields",
            "extraction_list_truncated",
            "extraction_validation_failed",
        }
        report = world.saved["processing_report"]
        assert "Extraction Method: EXTERNAL" in report
        assert "Extract: external agent GENAIIDP_a/v1" in report
        for word in ("traditional", "agentic", "Simple", "Advanced", "table-parsing"):
            assert word not in report


class TestDeadline:
    def test_the_agent_is_told_to_stop_before_the_invocation_ends(self, world):
        end = time.time() + 880
        _extract(deadline_epoch=end)
        (call,) = world.calls
        deadline = datetime.fromisoformat(call["request"]["deadline"]).timestamp()
        assert end - 32 < deadline <= end - 30
        assert call["read_timeout"] == pytest.approx(850, abs=5)

    def test_without_an_invocation_the_limit_is_fifteen_minutes(self, world):
        _extract()
        assert world.calls[0]["read_timeout"] == pytest.approx(900, abs=1)


class TestFailures:
    def test_an_agent_failure_keeps_its_words_and_its_usage(self, world):
        """The words match a Bedrock overflow, which has its own advice."""
        world.fail("too_large", "Input is too long for requested model.", _usage(50))
        document = _document()
        with pytest.raises(ExternalExtractionError):
            _extract(document)
        assert document.errors == [
            "Error processing section 1: too_large: "
            "Input is too long for requested model."
        ]
        assert document.metering[MODEL_KEY]["inputTokens"] == 50

    @pytest.mark.parametrize(
        "error", [ExternalExtractionTimeout("no answer"), TransientError(OSError("x"))]
    )
    def test_an_error_the_workflow_retries_keeps_its_class(self, world, error):
        world.error = error
        with pytest.raises(type(error)) as caught:
            _extract()
        assert caught.value is error

    def test_usage_is_kept_when_the_answer_cannot_be_saved(self, world):
        world.save_error = PermissionError("denied")
        document = _document()
        with pytest.raises(PermissionError):
            _extract(document)
        assert document.metering[MODEL_KEY]["inputTokens"] == 100

    def test_usage_is_counted_once_when_the_saved_answer_is_refused(self, world):
        """``row_shortfall_action: fail`` raises after the result was saved."""
        item = {"type": "object", "properties": {k: {"type": "string"} for k in "abc"}}
        schema = {
            **INVOICE,
            "properties": {"lines": {"type": "array", "items": item}},
        }
        world.page_text = "\n".join(
            ["| a | b | c |", "| - | - | - |"] + ["| 1 | 2 | 3 |"] * 60
        )
        world.answer["result"] = {"lines": [{"a": "1", "b": "2", "c": "3"}]}
        document = _document()
        with pytest.raises(ExtractionOutputIncomplete):
            _extract(document, schema=schema, row_shortfall_action="fail")
        assert document.metering[MODEL_KEY]["inputTokens"] == 100

    def test_govcloud_refuses_the_mode_before_any_request(self, world, monkeypatch):
        monkeypatch.setenv("AWS_REGION", "us-gov-west-1")
        with pytest.raises(ValueError, match="extraction.mode 'external'"):
            _extract()
        assert world.calls == []


class TestMetrics:
    def test_an_answer_publishes_its_tokens_and_the_latency(self, world, monkeypatch):
        clock = [1_000.0]
        monkeypatch.setattr("idp_common.extraction.service.time.time", lambda: clock[0])
        invoke = world.invoke

        def slow(*args, **kwargs):
            clock[0] += 12
            return invoke(*args, **kwargs)

        monkeypatch.setattr(
            "idp_common.extraction.service.invoke_external_extraction", slow
        )
        _extract()
        assert world.metrics["ExternalAgentLatency"] == [12_000]
        assert {k: v for k, v in world.metrics.items() if "Tokens" in k} == {
            "InputTokens": [100],
            "OutputTokens": [20],
            "TotalTokens": [120],
            "CacheReadInputTokens": [7],
            "CacheWriteInputTokens": [3],
        }

    def test_a_failure_publishes_what_the_agent_spent(self, world):
        world.fail("broken", "no", _usage(50))
        with pytest.raises(ExternalExtractionError):
            _extract()
        assert world.metrics["InputTokens"] == [50]
        assert len(world.metrics["ExternalAgentLatency"]) == 1

    def test_the_section_is_saved_when_cloudwatch_refuses(self, world, monkeypatch):
        refused = []

        class Refusing:
            def put_metric_data(self, **kwargs):
                refused.append(kwargs["MetricData"][0]["MetricName"])
                raise PermissionError("cloudwatch:PutMetricData")

        monkeypatch.setattr("idp_common.metrics.get_cloudwatch_client", Refusing)
        monkeypatch.setattr("idp_common.metrics.put_metric", PUT_METRIC)
        _extract()
        assert "ExternalAgentLatency" in refused
        assert world.saved["inference_result"]["number"] == "A-1"


def _background(threshold: int = 3, **extraction: Any):
    external = {
        "runtime_arn": RUNTIME_ARN,
        "qualifier": "v1",
        "long_run_page_threshold": threshold,
    }
    return _service(external=external, **extraction)


class TestWhichSectionsRunInTheBackground:
    @pytest.mark.parametrize(
        ("threshold", "pages", "expected"),
        [(3, 2, False), (3, 3, True), (3, 5, True), (0, 200, False)],
    )
    def test_the_page_threshold_decides(self, world, threshold, pages, expected):
        plan = _background(threshold).plan_section_shards(_document(pages), "1")
        assert plan["external_callback"] is expected
        assert plan["shard_mode"] is False

    def test_a_section_that_will_not_be_sent_does_not_wait(self, world):
        excluded, done, no_fields = (_document(pages=5) for _ in range(3))
        excluded.sections[0].excluded = True
        done.sections[0].extraction_result_uri = "s3://out/doc.pdf/result.json"
        empty_class = _background(schema={**INVOICE, "properties": {}})

        for service, document in (
            (_background(), excluded),
            (_background(), done),
            (empty_class, no_fields),
        ):
            plan = service.plan_section_shards(document, "1")
            assert not plan.get("external_callback")

    def test_the_threshold_means_nothing_in_the_other_modes(self, world):
        for mode in ("simple", "advanced"):
            service = _background(mode=mode)
            plan = service.plan_section_shards(_document(pages=5), "1")
            assert not plan.get("external_callback")


class TestStartingABackgroundRun:
    def _start(self, document: Document, service=None, **kwargs: Any) -> None:
        service = service or _background()
        service.start_external_run(document, "1", "the-token", 7200, **kwargs)

    def test_the_agent_gets_an_async_request_and_the_token_is_there_first(
        self, world, monkeypatch
    ):
        world.answer = {"status": "accepted"}
        document = _document(pages=3)
        key = response_key(document, document.sections[0])
        tokens_at_the_call = []
        invoke = world.invoke

        def ask(*args, **kwargs):
            tokens_at_the_call.append(world.tokens[key].token)
            return invoke(*args, **kwargs)

        monkeypatch.setattr(
            "idp_common.extraction.service.invoke_external_extraction", ask
        )
        before = time.time()
        self._start(document, deadline_epoch=before + 880)

        assert tokens_at_the_call == ["the-token"]
        (call,) = world.calls
        request = call["request"]
        assert request["mode"] == "async"
        assert request["result_uri"] == f"s3://out/{key}"
        assert request["request_id"] in key
        deadline = datetime.fromisoformat(request["deadline"]).timestamp()
        assert deadline == pytest.approx(before + 7200 - 30, abs=5)
        # The acceptance has to come within the invocation.
        assert call["read_timeout"] == pytest.approx(850, abs=5)
        assert world.saved is None
        assert "ExternalAgentLatency" not in world.metrics

    def test_an_agent_that_fails_at_once_ends_the_section(self, world):
        world.fail("busy", "no capacity", _usage(50))
        document = _document(pages=3)
        with pytest.raises(ExternalExtractionError, match="busy"):
            self._start(document)
        assert document.metering[MODEL_KEY]["inputTokens"] == 50
        assert document.errors == ["Error processing section 1: busy: no capacity"]
        assert world.metrics["InputTokens"] == [50]

    def test_an_agent_without_background_runs_ends_the_section(self, world):
        """It answers with the result, and nothing would ever be written."""
        with pytest.raises(ExternalExtractionError, match="not 'accepted'"):
            self._start(_document(pages=3))

    def test_a_section_the_plan_did_not_choose_is_an_error(self, world):
        """A return would leave the workflow waiting for nothing."""
        with pytest.raises(ValueError, match="in the background"):
            self._start(_document(pages=1))
        assert world.calls == []
        assert world.tokens == {}

    def test_govcloud_refuses_the_mode_before_any_request(self, world, monkeypatch):
        monkeypatch.setenv("AWS_REGION", "us-gov-west-1")
        with pytest.raises(ValueError, match="extraction.mode 'external'"):
            self._start(_document(pages=3))
        assert world.calls == []


class TestReadingABackgroundResponse:
    def _finish(self, document: Document) -> Document:
        return _background().process_document_section(
            document, "1", background_wait_seconds=7200
        )

    def _requested(self, world, document: Document) -> None:
        key = response_key(document, document.sections[0])
        world.store_token(key, "the-token", 7200)

    def test_it_is_treated_as_an_answer_in_the_call(self, world):
        world.answer["result"].update(total="$1,234.00", ssn="123-45-6789")
        called = _extract(_document(pages=3))
        saved_after_a_call = world.saved
        world.calls.clear()

        document = _document(pages=3)
        world.write_response(document)
        self._finish(document)

        assert world.calls == []
        assert world.saved["inference_result"] == saved_after_a_call["inference_result"]
        assert set(world.saved["inference_result"]) == {"number", "total", "due"}
        assert document.metering == called.metering
        assert document.metering[MODEL_KEY]["inputTokens"] == 100
        assert world.saved["metadata"]["external_agent"]["runtime_arn"] == RUNTIME_ARN

    def test_the_latency_runs_from_the_request_to_the_response(self, world):
        document = _document(pages=3)
        self._requested(world, document)
        world.write_response(document, minutes=40)
        self._finish(document)
        assert world.metrics["ExternalAgentLatency"] == [40 * 60 * 1000]
        assert world.metrics["InputTokens"] == [100]
        assert world.saved["metadata"]["extraction_time_seconds"] == 2400

    def test_a_failure_keeps_the_agent_s_words_and_usage(self, world):
        world.fail("too_hard", "gave up", _usage(50))
        document = _document(pages=3)
        world.write_response(document)
        with pytest.raises(ExternalExtractionError, match="too_hard: gave up"):
            self._finish(document)
        assert document.metering[MODEL_KEY]["inputTokens"] == 50
        assert world.metrics["InputTokens"] == [50]
        assert world.calls == []

    def test_no_response_is_named_with_the_limit(self, world):
        with pytest.raises(ExternalExtractionError) as caught:
            self._finish(_document(pages=3))
        assert caught.value.code == "no_response"
        assert "7200 seconds" in str(caught.value)
        assert world.calls == []
        assert "ExternalAgentLatency" not in world.metrics

    def test_a_temporary_read_error_is_left_to_the_workflow_s_retry(self, world):
        document = _document(pages=3)
        world.write_response(document)
        world.read_error = ClientError({"Error": {"Code": "SlowDown"}}, "GetObject")
        with pytest.raises(ClientError) as caught:
            self._finish(document)
        assert is_transient_error(caught.value)
        assert world.calls == []

        world.read_error = None
        assert self._finish(document).sections[0].extraction_result_uri

    def test_an_object_that_is_not_json_is_refused_without_its_content(self, world):
        document = _document(pages=3)
        world.write_response(document)
        key = response_key(document, document.sections[0])
        world.stored[key] = (b"SSN 123-45-6789", REQUESTED_AT)
        with pytest.raises(ExternalExtractionError) as caught:
            self._finish(document)
        assert caught.value.code == "invalid_response"
        assert "123-45-6789" not in str(caught.value)

    @pytest.mark.parametrize(
        ("overrides", "message"),
        [({"request_id": "c" * 64}, "another request"), ({"status": "accepted"}, "")],
    )
    def test_a_response_that_answers_something_else_is_refused(
        self, world, overrides, message
    ):
        document = _document(pages=3)
        world.write_response(document, **overrides)
        with pytest.raises(ExternalExtractionError, match=message) as caught:
            self._finish(document)
        assert caught.value.code == "invalid_response"

    def test_a_response_to_an_earlier_run_is_not_read(self, world):
        earlier = _document(pages=3)
        world.write_response(earlier)
        later = _document(pages=3)
        later.workflow_execution_arn = f"{earlier.workflow_execution_arn}-again"
        with pytest.raises(ExternalExtractionError, match="no_response"):
            self._finish(later)
