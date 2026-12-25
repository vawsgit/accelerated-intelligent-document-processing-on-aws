---
title: "Verify a Deployment"
description: "Check with one command that a stack and its agent work together"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Verify a Deployment

`verify_cli.py` processes one document on your stack and checks that your external agent extracted
every section. Run it after you deploy the stack, the agent or a changed profile. It works with any
agent that follows the [contract](./contract-v1.md).

It changes no configuration and deletes nothing. The document that it uploads stays in the stack,
and you pay for processing it.

## Run it

You need a clone of this repository, [uv](https://docs.astral.sh/uv/), and AWS credentials for the
stack's account.

1. Open the folder `samples/agentcore-extraction-agent`.
2. Run the script with a document that your profile's classes cover:

   ```bash
   uv run verify_cli.py --stack-name <stack-name> --config-profile external-agent \
     --document ../lending_package.pdf
   ```

3. If the profile sets [`long_run_page_threshold`](./configuration.md#settings), give the same number,
   for example `--background-from 20`.

| Option | Meaning |
|---|---|
| `--stack-name` | The accelerator's stack. Required |
| `--config-profile` | The configuration profile that uses the agent. Required |
| `--document` | The file to upload. Required |
| `--background-from` | Sections with at least this many pages must run in the background. Without it, no section may |
| `--timeout-minutes` | How long to wait for the document. The default is 30 |
| `--profile`, `--region` | The AWS profile and Region. The default is your AWS configuration |

## What it checks

For each section:

- An external agent extracted it.
- The result has at least one value.
- It ran in the call or in the background, as you expected.

For the document:

- It was processed without an error.
- Its usage holds the tokens that the agent reported.

A document with the status `HITL_IN_PROGRESS` waits for a
[human review](../human-review.md), for example because a value has a low confidence. Its sections
are extracted, so the script checks them and does not wait for the review.

It does not check whether the values are right. Use [Test Studio](../test-studio.md) for that.

The script exits with `0` when every check passes and with `1` when one fails, so you can use it in
a pipeline.

## What the messages mean

| Message | Cause | What to do |
|---|---|---|
| `the document ended as FAILED: …` | The workflow failed. The error of the agent or of AWS follows | See [If the document fails](./turn-on-external-extraction.md#if-the-document-fails) |
| `after 30 minutes the document's status is …` | The document is still in progress, or was not picked up | Look at the document in the web UI. For a long background run, raise `--timeout-minutes` |
| `no external agent extracted section …` | The profile does not use external mode, or the section's class is excluded from processing | Check `extraction.mode` in the profile |
| `section … has no value` | The agent answered without values | Read the agent's log, and check that the document fits the section's class |
| `section … did not run in the background` | The profile has no threshold, or a higher one | Compare `long_run_page_threshold` with `--background-from` |
| `section … ran in the background, which was not expected` | The profile has a lower threshold than you gave | Compare the same two numbers |
| `the agent's usage is missing` | The agent reported no tokens | Correct the `usage` list of the agent's response |

The script knows a background run by the response file in the output bucket. If your agent also
writes a file there for sections that it answers in the call, the check of the way of running is
wrong for it.

## Permissions

Your AWS identity needs these permissions:

| Action | Resource |
|---|---|
| `cloudformation:DescribeStacks` | The stack |
| `s3:PutObject` | The input bucket |
| `s3:GetObject`, `s3:ListBucket` | The output bucket |
| `dynamodb:GetItem` | The tracking table |
| `states:DescribeExecution` | The executions of the document workflow |
| `kms:Decrypt`, `kms:GenerateDataKey` | The stack's encryption key |
