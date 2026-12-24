# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""``ExtractionService`` in external mode, with only S3 and the agent replaced.

The fake agent answers with response bodies, which the real ``parse_response`` reads. Any
model call of the accelerator's own fails the test that made it.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

import pytest

from idp_common import metrics
from idp_common.config.models import IDPConfig
from idp_common.extraction.external import (
    ExternalExtractionError,
    ExternalExtractionTimeout,
    parse_response,
)
from idp_common.extraction.service import ExtractionOutputIncomplete, ExtractionService
from idp_common.models import Document, Page, Section
from idp_common.utils.transient_errors import TransientError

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
        self.metrics: dict[str, list[float]] = {}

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
        return parse_response(json.dumps(body))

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
