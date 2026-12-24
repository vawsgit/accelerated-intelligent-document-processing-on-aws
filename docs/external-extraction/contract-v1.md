---
title: "Agent Contract, Version 1"
description: "Every field of the request and the response"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Agent Contract, Version 1

This page describes the request that the accelerator sends to an external extraction agent, and
the response that the agent returns. Two JSON Schema files define both. Validate against them in
your agent's tests:

- [`request.schema.json`](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/blob/develop/lib/idp_common_pkg/idp_common/extraction/external/schemas/v1/request.schema.json)
- [`response.schema.json`](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/blob/develop/lib/idp_common_pkg/idp_common/extraction/external/schemas/v1/response.schema.json)

Neither schema accepts a field that it does not define. A changed or added field needs a new
version of the contract.

## The call

The accelerator calls `InvokeAgentRuntime` once for each section. Request and response are JSON
(`application/json`). The runtime session ID is the request's `request_id`, so every section runs
in its own session.

## Request

```json
{
  "contract_version": "1",
  "request_id": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "trace_id": "1-5759e988-bd862e3fe1be46a994272793",
  "deadline": "2026-12-24T10:15:00Z",
  "mode": "sync",
  "section": {
    "document_id": "invoices/harbor.pdf",
    "section_id": "1",
    "class_name": "Invoice",
    "class_schema": {
      "type": "object",
      "properties": { "total_due": { "type": "number" } }
    },
    "pages": [
      {
        "page_id": "1",
        "image_uri": "s3://my-output-bucket/invoices/harbor.pdf/pages/1/image.jpg",
        "text_uri": "s3://my-output-bucket/invoices/harbor.pdf/pages/1/result.json"
      }
    ]
  }
}
```

| Field | Required | Meaning |
|---|---|---|
| `contract_version` | Yes | `1` |
| `request_id` | Yes | 64 hexadecimal characters. The same on every retry of the section |
| `trace_id` | No | The AWS X-Ray trace ID of the document's processing. Absent when the document has none |
| `deadline` | Yes | UTC time after which the accelerator no longer reads the answer |
| `mode` | Yes | `sync`: answer this call with the result. `async`: answer `accepted`, then [work in the background](#background-runs) |
| `result_uri` | In `async` mode | Amazon S3 URI where the agent writes its response. Absent in `sync` mode |
| `section.document_id` | Yes | The accelerator's ID of the document |
| `section.section_id` | Yes | The section's ID, unique within the document |
| `section.class_name` | Yes | The document class |
| `section.class_schema` | Yes | JSON Schema of the class. Keys that start with `x-aws-idp-` are the accelerator's own annotations |
| `section.pages` | Yes | Every page of the section, in page order |
| `pages[].page_id` | Yes | The page's ID, unique within the document |
| `pages[].image_uri` | Yes | Amazon S3 URI of the page image |
| `pages[].text_uri` | Yes | Amazon S3 URI of the page's OCR output, a JSON object whose `text` key holds the page text |

A class with [multi-instance sections](../extraction-and-confidence.md#multi-instance-sections-x-aws-idp-multi-instance)
has a schema with one list, `instances`. Return one entry for each record.

## Response

```json
{
  "contract_version": "1",
  "request_id": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "status": "succeeded",
  "result": { "total_due": 125.5 },
  "usage": [
    {
      "model_id": "us.anthropic.claude-sonnet-5",
      "inputTokens": 1200,
      "outputTokens": 85,
      "totalTokens": 1285,
      "cacheReadInputTokens": 0,
      "cacheWriteInputTokens": 0
    }
  ],
  "latency_ms": 5120
}
```

| Field | Required | Meaning |
|---|---|---|
| `contract_version` | Yes | `1` |
| `request_id` | Yes | The `request_id` of the request |
| `status` | Yes | `succeeded` or `failed`. `accepted` is for `async` requests only |
| `result` | When `succeeded` | The extracted fields, following `class_schema` |
| `error.code` | When `failed` | A short, stable identifier of the cause, for example `schema_unsupported` |
| `error.message` | When `failed` | An explanation for an operator |
| `usage` | When `succeeded` or `failed` | One entry for each model the agent called. An empty list when it called none |
| `replayed` | No | `true` when this is the stored answer to an earlier request with the same `request_id` |
| `latency_ms` | No | Milliseconds the run took, measured by the agent |

Each entry of `usage` holds all six keys shown in the example. Give the token counts as Amazon
Bedrock reports them, and `0` for the cache counts when you do not use prompt caching. `model_id`
is the model or inference profile ID that the agent called, because the accelerator prices the
tokens by it.

## Background runs

The accelerator sends `mode: async` for a section with at least
[`long_run_page_threshold`](./configuration.md#settings) pages. By default it never does. An agent
that you use only for smaller sections does not need this mode.

The agent does this:

1. Start the work in the background, for example in a thread.
2. Answer the call with `accepted`, before the request's `deadline` and within about 14 minutes:

   ```json
   {
     "contract_version": "1",
     "request_id": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
     "status": "accepted"
   }
   ```

3. While it works, report `HealthyBusy` from the health check. AgentCore ends a session that
   reports `Healthy` for 15 minutes. The AgentCore SDK for Python does this between
   `add_async_task` and `complete_async_task`. See
   [Handle asynchronous and long running agents](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-long-run.html).
4. Write the final response to `result_uri` before the `deadline`, in one `PutObject` call. It is
   the same JSON object as a `sync` response, with the status `succeeded` or `failed`.

Two more rules apply:

- **Write a `failed` response when the work fails.** Without one the workflow waits for its whole
  limit.
- **When a request comes again with the same `request_id`, do not start a second run.** Answer
  `accepted` again. If the work has already ended, also write the response again, because the
  workflow continues when it sees the object being written.

If the work cannot start, answer the call with `failed`. The section then fails at once.

## Rules for the agent

- **Stop before the deadline.** Answer `failed` when the work cannot finish in time. A `failed`
  answer reports the tokens used. A late answer is never read.
- **Report usage when a run fails.** The tokens were paid for, and the accelerator adds them to
  the document's cost.
- **Never put document content in `error.message`.** The accelerator writes it to the logs, to the
  workflow's history and to the document's status.
- **Answer with HTTP 200 for a `failed` run.** An error status from the runtime loses the code, the
  message and the usage.
- **Replay a stored answer, if you store answers.** Return the original response with
  `replayed: true` and the original run's usage. The accelerator counts it once, because the
  attempt that first received it saved nothing.
- **Treat the pages as untrusted.** A document can contain text that is written to steer a model.
