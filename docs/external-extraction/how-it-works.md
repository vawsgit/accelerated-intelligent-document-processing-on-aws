---
title: "How External Extraction Works"
description: "What the accelerator does, what the agent does, and what happens when something fails"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# How External Extraction Works

The accelerator keeps every step around extraction and gives the agent one job: return the fields
of one section.

## What happens to a section

1. OCR, classification and section splitting run as in every other mode.
2. The Extraction step builds a request: the section's class, the class's JSON Schema, and the
   Amazon S3 locations of each page's image and text. The pages themselves are not in it.
3. The Extraction step calls the agent and waits for the answer.
4. The agent reads the pages from Amazon S3, does its work, and answers with the fields and the
   tokens it used.
5. The Extraction step checks the answer, saves the result, and records the usage.
6. The Assessment step scores the confidence of each field and finds its position on the page.

A section whose class is excluded from processing, or has no fields, never reaches the agent.

## What changes for a large section

The agent works in the background on a section with at least
[`long_run_page_threshold`](./configuration.md#settings) pages. Steps 3 to 5 above then become:

1. The workflow sends the request in `async` mode. It names the place in the output bucket for the
   response.
2. The agent answers `accepted` at once, and goes on working. The workflow waits, and no function
   runs.
3. The agent writes its response to that place.
4. Amazon S3 reports the new object through Amazon EventBridge, and a small function lets the
   workflow continue.
5. The Extraction step reads the response, and from here does the same as for a small section.

The response has the same content on both paths, so the same answer gives the same saved result,
tokens and cost.

Amazon EventBridge can lose an event. If the wait ends without one, the Extraction step looks for the
response once before it fails the section, so a response that was written is not lost.

## Who does what

| | Accelerator | Agent |
|---|---|---|
| Choose the class and its schema | Yes | |
| Build a prompt, choose a model, call tools | | Yes |
| Split a large section | | Yes, if it needs to |
| Remove fields that the class does not define | Yes | |
| Repair value types and validate against the schema | Yes | |
| Score confidence and place bounding boxes | Yes | |
| Report the tokens used | | Yes |
| Price the tokens and save the result | Yes | |
| Retry | Yes | |

## Why the answer is checked

The agent runs outside the accelerator, so its answer is treated as untrusted input:

- An answer that breaks the contract fails the section. The error names the field and the broken
  rule. It never repeats the value, which can be document content.
- A field that the class schema does not define is removed before the result is saved.
- The rest passes the same [value coercion](../extraction-and-confidence.md#value-coercion-extractioncoercion)
  and [schema validation](../extraction-and-confidence.md#schema-validation-extractionvalidation)
  as a simple-mode result.

If validation fails, the failure is recorded in the result. `fail_action: escalate` does the same,
because repairing the fields would need a model call, and in this mode the accelerator makes no
extraction model call.

## Why the accelerator scores confidence itself

A score that each agent computes in its own way cannot be compared across agents, and your review
thresholds rely on that comparison. So the separate Assessment step always scores the result, even
when the profile sets `extraction.confidence.mode: integrated`. The result then records why the
setting was not applied.

## What happens when something fails

| What happened | What the workflow does |
|---|---|
| Throttling, an unavailable service, or a broken connection | Retries the section up to eight times, with growing waits |
| The agent did not answer before the deadline | Retries once |
| The agent answered `failed` | Fails the section with the agent's own code and message |
| Access was denied, or the runtime does not exist | Fails the section with the AWS error |
| The answer broke the contract | Fails the section with the code `invalid_response` |
| A background run wrote no response within the limit | Fails the section with the code `no_response`. It does not wait again, because that could pay for a second run |

The accelerator never falls back to simple or advanced extraction. You would otherwise get results
from a different extractor without knowing it.

### Every retry has the same request ID

A retry of a section repeats the `request_id` of the first attempt. An agent that stored its answer
under that ID can return it again instead of repeating the paid work, and says so with
`replayed: true`. This matters most after a missed deadline: the first run may have finished just
after the accelerator stopped waiting.

The ID is also the AgentCore session ID, so a retry reaches the same session while it lives.
Processing the document again starts a new workflow, which gives new IDs.

The key of a background response ends in the request ID. A response that an earlier run of the
document left behind, or that comes too late, is therefore never taken for the current one.

## What the result records

The section's `result.json` holds these keys in `metadata`:

| Key | Value |
|---|---|
| `extraction_method` | `external` |
| `extraction_model` | `<runtime name>/<endpoint>`, for example `GENAIIDP_invoices/v1` |
| `external_agent` | `runtime_arn`, `qualifier`, and `replayed`, which is true when the agent returned a stored answer |

In the web UI, the **Processing Report** of the section shows that an external agent extracted it,
and names the agent.
