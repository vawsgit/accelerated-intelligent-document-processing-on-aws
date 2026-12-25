---
title: "External Extraction"
description: "Have an agent you host on Amazon Bedrock AgentCore Runtime extract the fields of each section"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# External Extraction

With external extraction, an agent that you build and host on Amazon Bedrock AgentCore Runtime
extracts the fields of each document section, in place of the accelerator's own model calls. The
accelerator still reads and classifies the document, sends the agent one request for each section,
checks what comes back, scores its confidence, and saves it where every other result is saved.

A configuration profile selects it with `extraction.mode: external`. It is off by default, and no
shipped profile uses it.

## When to use it

Use it when you already have an extraction agent, or need steps that the accelerator does not
offer, such as a lookup in your own system between two model calls.

Use [simple or advanced extraction](../extraction-and-confidence.md#extraction-mode-simple-vs-advanced)
in every other case. They need no agent, and they split and retry large documents for you.

## What you need

- An agent that follows [version 1 of the contract](./contract-v1.md). A stack does not include one.
  The repository has a
  [sample agent](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/tree/develop/samples/agentcore-extraction-agent)
  that you can deploy and change.
- An AgentCore runtime for it, in the same AWS account and Region as the stack, with a name that
  starts with `GENAIIDP_`.
- Pipeline mode. Blueprint mode (`use_aws_blueprints: true`) does its own extraction and ignores
  `extraction.mode`.
- A commercial AWS Region. In AWS GovCloud (US) a section in external mode fails with an error
  that names `extraction.mode`.

## Limits

- The agent must answer within the request's deadline, which is about 14 minutes after the call.
  For a section that needs longer, the agent can
  [work in the background](./extract-large-sections.md), by default for up to 2 hours.
- The accelerator does not split a section for the agent. The agent receives all its pages.
- The accelerator does not measure or price what AgentCore charges for running the agent.

## The pages in this section

| Page | Read it to |
|---|---|
| [Tutorial: Deploy the Sample Agent](./tutorial-deploy-the-sample-agent.md) | See external extraction work on your own stack before you build an agent |
| [How External Extraction Works](./how-it-works.md) | Understand what the accelerator does, what the agent does, and what happens when something fails |
| [Write Your Own Agent](./write-your-own-agent.md) | Turn the sample into your agent, and avoid the common mistakes |
| [Turn On External Extraction](./turn-on-external-extraction.md) | Point a configuration profile at your agent and process a document |
| [Verify a Deployment](./verify-a-deployment.md) | Check with one command that a stack and its agent work together |
| [Extract Large Sections](./extract-large-sections.md) | Let the agent work in the background on sections that need more than 14 minutes |
| [Run in a Private Network](./run-in-a-private-network.md) | Use an agent when the stack's functions run in your VPC |
| [Agent Contract, Version 1](./contract-v1.md) | Build the agent: every field of the request and the response |
| [External Extraction Settings](./configuration.md) | Look up a setting, and which other settings apply in this mode |
| [Permissions and Network Access](./permissions-and-network.md) | See what the stack may call, and what the agent's role needs |
| [Metering and Metrics](./metering-and-metrics.md) | See how the agent's tokens are priced, and which metrics are published |
