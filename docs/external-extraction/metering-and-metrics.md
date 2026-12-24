---
title: "Metering and Metrics"
description: "How the agent's tokens are priced, and the metrics published"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Metering and Metrics

This page describes how the accelerator records the tokens that the agent reports, and which
CloudWatch metrics it publishes for each call.

## Metering

Each entry of the answer's [`usage`](./contract-v1.md#response) is added to the document's metering
under `Extraction/bedrock/<model id>`, the key of the accelerator's own extraction calls. The cost
estimate, the reporting tables and the Test Studio therefore need no change.

| Situation | What is recorded |
|---|---|
| The section succeeds | The reported usage, once |
| The agent answers `failed` | The reported usage, on the document's total |
| The agent replays a stored answer | The original run's usage, once |
| The answer never arrives | Nothing. The accelerator does not know what the run used |
| The answer arrives, saving it fails for a temporary reason, and the agent does not replay | The usage of the retry only |

The last two rows mean that a document's cost can be too low. It is never counted twice.

The accelerator trusts the counts that the agent reports.

### A model without a price

The estimate prices tokens by `model_id`. A model that is not in the pricing table shows its tokens
without a cost. Add its price as described in
[Editing the pricing table](../cost-calculator.md#editing-the-pricing-table).

### What is not metered

AgentCore charges for the compute and memory that the agent uses. The accelerator does not measure
this, and the cost estimate does not include it. Find it in AWS Cost Explorer under Amazon Bedrock
AgentCore.

## Metrics

The metrics are in the CloudWatch namespace named after the stack, and have no dimensions.

| Metric | Unit | Published |
|---|---|---|
| `ExternalAgentLatency` | Milliseconds | For every run that ends, also when it fails. The time from the start of the call to the answer or the error. For a [background run](./extract-large-sections.md), the time from the request to the response object |
| `InputTokens`, `OutputTokens`, `TotalTokens`, `CacheReadInputTokens`, `CacheWriteInputTokens` | Count | For every answer that reports usage, one value for each model |

The token metrics have the names that the accelerator's own model calls use, so the token charts of
the CloudWatch dashboard include the agent. The dashboard has no chart for `ExternalAgentLatency`.

An answer that the agent replays publishes its token metrics again. For cost, use the metering.

A background run that writes no response publishes nothing.

To see the slowest calls of the last day:

```bash
aws cloudwatch get-metric-statistics \
  --namespace <stack-name> \
  --metric-name ExternalAgentLatency \
  --start-time <yyyy-mm-ddThh:mm:ssZ> \
  --end-time <yyyy-mm-ddThh:mm:ssZ> \
  --period 3600 \
  --statistics Average Maximum
```
