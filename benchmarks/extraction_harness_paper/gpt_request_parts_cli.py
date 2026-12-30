#!/usr/bin/env -S uv run --script
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
# /// script
# requires-python = ">=3.12"
# dependencies = ["boto3==1.45.10", "idp_common[extraction,image]", "Pillow==13.0.0"]
#
# [tool.uv.sources]
# idp_common = { path = "../../lib/idp_common_pkg" }
# ///
"""Find which part of a refused simple-extraction request GPT-6.2 Sol refuses.

The script rebuilds the request with the accelerator's own code and cleans the
pages with the hook in gpt_clean_pages_hook. It then sends the whole request, its
text, its pages and each half of its pages with the text. A refused request is
sent three times, and an accepted one once, because only an answer has a known cost.

With --compact-pages it sends only the pages, saved as PNG files with a colour
table. The pixels are the same and the files are smaller.

It reads from S3 and calls Bedrock. Any other AWS call stops it.
"""

import argparse
import csv
import io
import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import boto3
import botocore
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import ClientError
from PIL import Image, ImageChops

MODEL_ID = "us.openai.gpt-6.2-sol"
REGION = "us-east-1"
ALLOWED_CALLS = {"GetObject", "HeadObject", "GetCallerIdentity", "Converse"}
QUESTION = "How many page images did you get? Reply with the number only."
REPEATS = 3
# USD per token. Above 272,000 input tokens the higher prices apply.
LONG_INPUT = 272_000
PRICES = {
    "inputTokens": (2.2e-6, 4.4e-6),
    "outputTokens": (1.1e-5, 1.65e-5),
    "cacheReadInputTokens": (1.1e-7, 2.2e-7),
    "cacheWriteInputTokens": (2.75e-6, 5.5e-6),
}


class Captured(Exception):
    """Raised where the accelerator would call the hook."""


def only_allowed_calls() -> None:
    real_call = BaseClient._make_api_call

    def guarded(self: Any, operation: str, kwargs: Any) -> Any:
        if operation not in ALLOWED_CALLS:
            raise PermissionError(f"This script does not call {operation}")
        return real_call(self, operation, kwargs)

    BaseClient._make_api_call = guarded


def rebuild_request(step_input: dict[str, Any], config: dict[str, Any], bucket: str):
    """Return the hook payload that the accelerator builds for this section."""
    from idp_common import extraction, metrics
    from idp_common.bedrock.client import BedrockClient
    from idp_common.config.models import IDPConfig
    from idp_common.models import Document

    os.environ["WORKING_BUCKET"] = bucket
    logger = logging.getLogger("rebuild")
    document = Document.load_document(step_input["document"], bucket, logger)
    payload: dict[str, Any] = {}

    def capture(self: Any, lambda_arn: str, lambda_payload: dict[str, Any], **_: Any):
        payload.update(lambda_payload)
        raise Captured

    with (
        mock.patch.object(metrics, "put_metric"),
        mock.patch.object(BedrockClient, "_put_metric"),
        mock.patch.object(
            BedrockClient, "_convert_images_to_s3_refs", lambda self, content: content
        ),
        mock.patch.object(BedrockClient, "_invoke_lambda_hook_with_retry", capture),
    ):
        service = extraction.ExtractionService(config=IDPConfig(**config))
        try:
            service.process_document_section(
                document=document, section_id=step_input["section_id"]
            )
        except Captured:
            return payload
    raise RuntimeError("The accelerator did not call the hook")


def clean(block: dict[str, Any]) -> dict[str, Any]:
    from index import clean_page

    data = clean_page(block["image"]["source"]["bytes"])
    return {"image": {"format": "png", "source": {"bytes": data}}}


def compact(block: dict[str, Any]) -> dict[str, Any]:
    """Return the cleaned page with a colour table, which changes no pixel."""
    page = Image.open(io.BytesIO(block["image"]["source"]["bytes"])).convert("RGB")
    colours = page.getcolors(256)
    if colours is None:
        raise ValueError("The page has more than 256 colours")
    table = page.convert("P", palette=Image.Palette.ADAPTIVE, colors=len(colours))
    output = io.BytesIO()
    table.save(output, "PNG", optimize=True)
    stored = Image.open(output).convert("RGB")
    if ImageChops.difference(stored, page).getbbox() is not None:
        raise ValueError("The colour table changed the page")
    return {"image": {"format": "png", "source": {"bytes": output.getvalue()}}}


def cost(usage: dict[str, int]) -> float:
    read = sum(usage.get(k, 0) for k in PRICES if k != "outputTokens")
    tier = int(read > LONG_INPUT)
    return sum(usage.get(key, 0) * price[tier] for key, price in PRICES.items())


def send(bedrock: Any, name: str, content: list[Any], system: list[Any]):
    """Send one request with the settings of the hook and describe what happened."""
    images = [b["image"]["source"]["bytes"] for b in content if "image" in b]
    row: dict[str, Any] = {
        "request": name,
        "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "pages": len(images),
        "image_mb": round(sum(map(len, images)) / 1e6, 2),
        "text_characters": sum(len(b["text"]) for b in content if "text" in b),
    }
    started = time.monotonic()
    try:
        response = bedrock.converse(
            modelId=MODEL_ID,
            messages=[{"role": "user", "content": content}],
            inferenceConfig={"maxTokens": 128000},
            additionalModelRequestFields={"reasoning": {"effort": "low"}},
            **({"system": system} if system else {}),
        )
    except ClientError as error:
        row |= {
            "result": error.response["Error"]["Code"],
            "message": error.response["Error"]["Message"],
        }
    else:
        usage = response["usage"]
        row |= {"result": "accepted", "message": response["stopReason"]}
        row |= {key: usage.get(key, 0) for key in PRICES}
        row["cost_usd"] = round(cost(usage), 6)
    row["seconds"] = round(time.monotonic() - started, 1)
    print(json.dumps(row), flush=True)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--step-input", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--working-bucket", required=True)
    parser.add_argument("--account", required=True, help="stop on any other account")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compact-pages", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="send nothing")
    args = parser.parse_args()
    only_allowed_calls()
    session = boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != args.account:
        sys.exit("These credentials are for another account")
    logging.disable(logging.WARNING)
    os.environ.setdefault("AWS_DEFAULT_REGION", REGION)
    sys.path.insert(0, str(Path(__file__).parent / "gpt_clean_pages_hook" / "src"))

    request = rebuild_request(
        json.loads(args.step_input.read_text()),
        json.loads(args.config.read_text()),
        args.working_bucket,
    )
    content, system = request["messages"][0]["content"], request["system"]
    with ThreadPoolExecutor() as pool:
        content = list(pool.map(lambda b: clean(b) if "image" in b else b, content))
    pages = [block for block in content if "image" in block]
    half = len(pages) // 2

    def without(left_out: list[Any]) -> list[Any]:
        """Return the request without these pages, in its own order."""
        ids = {id(page) for page in left_out}
        return [block for block in content if id(block) not in ids]

    parts = {
        "text only": (without(pages), system),
        "pages only": ([*pages, {"text": QUESTION}], []),
        "text and first half": (without(pages[half:]), system),
        "text and second half": (without(pages[:half]), system),
    }
    print("boto3", boto3.__version__, "botocore", botocore.__version__)
    print(
        "pages",
        len(pages),
        "bytes",
        sum(len(p["image"]["source"]["bytes"]) for p in pages),
    )
    if args.compact_pages:
        with ThreadPoolExecutor() as pool:
            pages = list(pool.map(compact, pages))
        parts = {"compact pages only": ([*pages, {"text": QUESTION}], [])}
        print("compact", sum(len(p["image"]["source"]["bytes"]) for p in pages))
    for name, (blocks, _) in parts.items():
        print(name, "".join("I" if "image" in block else "T" for block in blocks))
    if args.dry_run:
        return

    bedrock = session.client(
        "bedrock-runtime",
        config=Config(read_timeout=780, retries={"total_max_attempts": 1}),
    )
    # One at a time: an accepted whole request costs more than all the parts.
    whole = (content, system)
    name, (blocks, instructions) = (
        next(iter(parts.items())) if args.compact_pages else ("whole request", whole)
    )
    rows = []
    for _ in range(REPEATS):
        rows.append(send(bedrock, name, blocks, instructions))
        if rows[-1]["result"] == "accepted":
            break
    if rows[-1]["result"] != "accepted" and not args.compact_pages:
        with ThreadPoolExecutor() as pool:
            first = list(pool.map(lambda n: send(bedrock, n, *parts[n]), parts))
            refused = [r["request"] for r in first if r["result"] != "accepted"]
            again = refused * (REPEATS - 1)
            rows += first + list(pool.map(lambda n: send(bedrock, n, *parts[n]), again))
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fields, restval="", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
