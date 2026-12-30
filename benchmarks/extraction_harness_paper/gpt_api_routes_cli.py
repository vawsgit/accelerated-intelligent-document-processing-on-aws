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
"""Send the original pages of one document to a GPT model through several APIs.

Bedrock refuses the pages of some documents through Converse. This script sends
the same pages, with a short question, through each route in ROUTES. It first
sends one page, which shows that the route works and what all pages would cost. A
refused request is sent three times, and an accepted one once. One route sends the
document as a PDF file instead of page images.
"""

import argparse
import base64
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

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.httpsession import URLLib3Session
from gpt_request_parts_cli import (
    PRICES,
    QUESTION,
    REGION,
    REPEATS,
    clean,
    cost,
    only_allowed_calls,
    rebuild_request,
)
from PIL import Image

RUNTIME = f"https://bedrock-runtime.{REGION}.amazonaws.com/openai/v1/responses"
MANTLE = f"https://bedrock-mantle.{REGION}.api.aws/openai/v1/responses"
# name: (API address or None for Converse, model ID prefix, image detail)
ROUTES: dict[str, tuple[str | None, str, str | None]] = {
    "Converse, US profile": (None, "us.", None),
    "Converse, global profile": (None, "global.", None),
    "Responses, US profile": (RUNTIME, "us.", None),
    "Responses, US profile, detail high": (RUNTIME, "us.", "high"),
    "Responses, bedrock-mantle": (MANTLE, "", None),
    "Responses, US profile, detail low": (RUNTIME, "us.", "low"),
    "Responses, US profile, cleaned pages, detail high": (RUNTIME, "us.", "high"),
    "Responses, US profile, PDF file": (RUNTIME, "us.", None),
    "Converse, US profile, cleaned pages with a margin": (None, "us.", None),
}
SIGNING_NAMES = {RUNTIME: "bedrock", MANTLE: "bedrock-mantle"}
MAX_TOKENS = 128_000
BLOCK = 32
FILE_KINDS = {
    b"\xff\xd8": "image/jpeg",
    b"\x89PNG": "image/png",
    b"%PDF": "application/pdf",
}


def converse(session: boto3.Session, model_id: str, pages: list[bytes]):
    client = session.client(
        "bedrock-runtime",
        config=Config(read_timeout=780, retries={"total_max_attempts": 1}),
    )
    content: list[Any] = [
        {
            "image": {
                "format": "png" if page.startswith(b"\x89PNG") else "jpeg",
                "source": {"bytes": page},
            }
        }
        for page in pages
    ]
    try:
        response = client.converse(
            modelId=model_id,
            messages=[{"role": "user", "content": [*content, {"text": QUESTION}]}],
            inferenceConfig={"maxTokens": MAX_TOKENS},
            additionalModelRequestFields={"reasoning": {"effort": "low"}},
        )
    except ClientError as error:
        return error.response["Error"]["Code"], error.response["Error"]["Message"], {}
    blocks = response["output"]["message"]["content"]
    answer = "".join(block.get("text", "") for block in blocks)
    return "accepted", answer, {key: response["usage"].get(key, 0) for key in PRICES}


def responses(
    session: boto3.Session,
    url: str,
    model_id: str,
    detail: str | None,
    pages: list[bytes],
):
    content: list[dict[str, Any]] = []
    for page in pages:
        kind = next(
            kind for start, kind in FILE_KINDS.items() if page.startswith(start)
        )
        data = f"data:{kind};base64," + base64.b64encode(page).decode()
        if kind == "application/pdf":
            content.append(
                {"type": "input_file", "filename": "document.pdf", "file_data": data}
            )
        else:
            image = {"type": "input_image", "image_url": data}
            content.append(image | ({"detail": detail} if detail else {}))
    body = {
        "model": model_id,
        "input": [
            {
                "role": "user",
                "content": [*content, {"type": "input_text", "text": QUESTION}],
            }
        ],
        "max_output_tokens": MAX_TOKENS,
        "reasoning": {"effort": "low"},
        # Without this, Bedrock keeps the request and the answer for 30 days.
        "store": False,
    }
    request = AWSRequest(
        "POST", url, data=json.dumps(body), headers={"Content-Type": "application/json"}
    )
    credentials = session.get_credentials()
    if credentials is None:
        sys.exit("No AWS credentials")
    SigV4Auth(credentials, SIGNING_NAMES[url], REGION).add_auth(request)
    reply = URLLib3Session(timeout=780).send(request.prepare())
    if reply.status_code != 200:
        return f"HTTP {reply.status_code}", reply.text[:300], {}
    data = json.loads(reply.text)
    answer = "".join(
        part.get("text", "")
        for item in data["output"]
        for part in item.get("content") or []
    )
    usage = data["usage"]
    details = usage.get("input_tokens_details") or {}
    read = details.get("cached_tokens", 0)
    written = details.get("cache_write_tokens", 0) or details.get(
        "cache_creation_tokens", 0
    )
    return (
        "accepted",
        answer,
        {
            "inputTokens": usage["input_tokens"] - read - written,
            "outputTokens": usage["output_tokens"],
            "cacheReadInputTokens": read,
            "cacheWriteInputTokens": written,
        },
    )


def add_margin(page: bytes) -> bytes:
    """Add white pixels at the right and bottom until both sides divide by 32.

    The model reads an image in blocks of 32 x 32 pixels. The idea under test is
    that Bedrock resizes a page that does not fit them, which makes it larger.
    """
    image = Image.open(io.BytesIO(page)).convert("RGB")
    width, height = (-(-side // BLOCK) * BLOCK for side in image.size)
    larger = Image.new("RGB", (width, height), "white")
    larger.paste(image, (0, 0))
    output = io.BytesIO()
    larger.save(output, "PNG")
    return output.getvalue()


def first_page(files: list[bytes]) -> list[bytes]:
    """Return the first page image, or a PDF file with only the first page."""
    if not files[0].startswith(b"%PDF"):
        return files[:1]
    import pypdfium2

    one = pypdfium2.PdfDocument.new()
    one.import_pages(pypdfium2.PdfDocument(files[0]), [0])
    output = io.BytesIO()
    one.save(output)
    return [output.getvalue()]


def send(session: boto3.Session, model: str, route: str, pages: list[bytes]):
    url, prefix, detail = ROUTES[route]
    row: dict[str, Any] = {
        "route": route,
        "model_id": prefix + model,
        "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": len(pages),
        "image_mb": round(sum(map(len, pages)) / 1e6, 2),
    }
    started = time.monotonic()
    if url is None:
        result, message, usage = converse(session, prefix + model, pages)
    else:
        result, message, usage = responses(session, url, prefix + model, detail, pages)
    row |= {"result": result, "message": message, **usage}
    if usage:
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
    parser.add_argument("--model", default="openai.gpt-6.2-sol")
    parser.add_argument("--route", action="append", choices=ROUTES)
    parser.add_argument("--pdf", type=Path, help="for the PDF route")
    parser.add_argument("--most-usd", type=float, default=2.0)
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
    page_blocks = [b for b in request["messages"][0]["content"] if "image" in b]
    pages = [block["image"]["source"]["bytes"] for block in page_blocks]
    routes = args.route or list(ROUTES)
    files = dict.fromkeys(routes, pages)
    for route in routes:
        if "cleaned" in route:
            with ThreadPoolExecutor() as pool:
                blocks = pool.map(clean, page_blocks)
                files[route] = [b["image"]["source"]["bytes"] for b in blocks]
        if "margin" in route:
            files[route] = [add_margin(page) for page in files[route]]
        if "PDF" in route:
            files[route] = [args.pdf.read_bytes()]
    first = {route: first_page(data) for route, data in files.items()}
    with ThreadPoolExecutor() as pool:
        rows = list(pool.map(lambda r: send(session, args.model, r, first[r]), routes))
        working = [row for row in rows if row["result"] == "accepted"]
        estimate = len(pages) * sum(row["cost_usd"] for row in working)
        print("all pages on these routes would cost about", round(estimate, 2), "USD")
        if estimate > args.most_usd:
            sys.exit("Stopped after one page")

        def try_route(route: str) -> list[dict[str, Any]]:
            tries = []
            for _ in range(REPEATS):
                tries.append(send(session, args.model, route, files[route]))
                if tries[-1]["result"] == "accepted":
                    break
            return tries

        for tries in pool.map(try_route, [row["route"] for row in working]):
            rows += tries
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fields, restval="", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
