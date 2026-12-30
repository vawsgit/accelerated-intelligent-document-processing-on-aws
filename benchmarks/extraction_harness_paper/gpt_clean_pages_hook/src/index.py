# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Clean the page images of a simple-extraction request, then send it to GPT-6.2 Sol.

Bedrock refuses this model's requests when the pages are too large as lossless
images, and the speckle of a scan is most of that size. Cleaning makes the paper
white, keeps 8 levels of grey, and keeps coloured areas in colour.

A white margin at the right and bottom makes both sides divide by 32, the size of the
blocks in which the model reads an image. Without it, Bedrock refused 51 cleaned pages
that it accepts with it, probably because it resizes them and the blur makes them larger.

The cleaning settings are fixed for the paper. Do not tune them on test documents.
"""

import io
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import boto3
from botocore.config import Config
from PIL import Image, ImageChops, ImageFilter

GREY_LEVELS = 8
PAPER_MARGIN = 30  # grey values this close to the paper colour become white
COLOUR_MARGIN = 30  # channel spread above which a pixel counts as coloured
COLOUR_STEP = 32
BLOCK = 32  # pixels

# The accelerator waits 840 s for this function, and cleaning comes out of that time.
bedrock = boto3.client(
    "bedrock-runtime", config=Config(read_timeout=780, retries={"max_attempts": 3})
)
s3 = boto3.client("s3")


def clean_grey(grey: Image.Image) -> Image.Image:
    histogram = grey.histogram()
    paper = max(range(120, 256), key=lambda value: histogram[value])
    white_from = paper - PAPER_MARGIN
    steps = GREY_LEVELS - 1
    return grey.point(
        [
            255
            if value >= white_from
            else round(round(value / white_from * steps) / steps * 255)
            for value in range(256)
        ]
    )


def clean_page(data: bytes) -> bytes:
    """Return the page as a PNG with white paper, 8 greys, its coloured areas and a margin."""
    page = Image.open(io.BytesIO(data)).convert("RGB")
    red, green, blue = page.split()
    highest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    lowest = ImageChops.darker(ImageChops.darker(red, green), blue)
    coloured = (
        ImageChops.subtract(highest, lowest)
        .point([255 if value > COLOUR_MARGIN else 0 for value in range(256)])
        .filter(ImageFilter.MedianFilter(5))
    )
    stepped = [min(255, round(v / COLOUR_STEP) * COLOUR_STEP) for v in range(256)]
    cleaned = Image.composite(
        page.point(stepped * 3),
        clean_grey(page.convert("L")).convert("RGB"),
        coloured,
    )
    width, height = (-(-side // BLOCK) * BLOCK for side in cleaned.size)
    padded = Image.new("RGB", (width, height), "white")
    padded.paste(cleaned, (0, 0))
    output = io.BytesIO()
    padded.save(output, "PNG")
    return output.getvalue()


def clean_block(block: dict[str, Any]) -> dict[str, Any]:
    if "image" not in block:
        return block
    source = block["image"]["source"]
    bucket, key = source["s3Location"]["uri"].removeprefix("s3://").split("/", 1)
    data = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    return {"image": {"format": "png", "source": {"bytes": clean_page(data)}}}


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if event.get("protocolVersion") or event.get("toolConfig"):
        raise ValueError("This hook handles simple extraction requests only")
    started = time.monotonic()
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        messages = [
            {**message, "content": list(pool.map(clean_block, message["content"]))}
            for message in event["messages"]
        ]
    sizes = [
        len(block["image"]["source"]["bytes"])
        for message in messages
        for block in message["content"]
        if "image" in block
    ]
    print(
        {
            "pages": len(sizes),
            "cleaned_bytes": sum(sizes),
            "cleaning_seconds": round(time.monotonic() - started, 1),
        }
    )
    response = bedrock.converse(
        modelId=os.environ["TARGET_MODEL_ID"],
        messages=messages,
        system=event.get("system") or [],
        inferenceConfig={"maxTokens": 128000},
        additionalModelRequestFields={"reasoning": {"effort": os.environ["EFFORT"]}},
    )
    usage = response["usage"]
    print({"stopReason": response["stopReason"], "usage": usage})
    text = [b for b in response["output"]["message"]["content"] if "text" in b]
    return {
        "output": {"message": {"role": "assistant", "content": text}},
        "stopReason": response["stopReason"],
        "usage": {
            key: usage.get(key, 0)
            for key in (
                "inputTokens",
                "outputTokens",
                "totalTokens",
                "cacheReadInputTokens",
                "cacheWriteInputTokens",
            )
        },
    }
