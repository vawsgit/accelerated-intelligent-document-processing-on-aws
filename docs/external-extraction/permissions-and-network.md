---
title: "Permissions and Network Access"
description: "What the stack may call, and what the agent's role needs"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Permissions and Network Access

This page lists what the stack is allowed to call for external extraction, and what the agent's
own role needs.

## What the stack may call

The stack grants its Extraction function one permission for this feature:

| Action | Resource |
|---|---|
| `bedrock-agentcore:InvokeAgentRuntime` | `arn:<partition>:bedrock-agentcore:<region>:<account>:runtime/GENAIIDP_*`, in the stack's own account and Region |

The pattern also covers the endpoints of those runtimes. You need no stack update for a new agent,
because the name decides. No other step of the document workflow can call an AgentCore runtime.

Two functions outside the document workflow, which serve
[Agent Companion Chat](../agent-companion-chat.md), hold the same action on every runtime. They do
not use the external extraction settings.

**Anyone who can create a runtime named `GENAIIDP_…` in the account can receive documents, if they
can also change a configuration profile.** Limit who may call `CreateAgentRuntime`, and who has the
Admin or Author role in the web UI.

## What the agent's role needs

The accelerator gives the agent page locations, not the pages. The agent reads them with its own
execution role:

| Action | Resource | Why |
|---|---|---|
| `s3:GetObject` | `arn:<partition>:s3:::<output bucket>/*` | Page images and OCR text |
| `kms:Decrypt` | The stack's encryption key | The output bucket is encrypted with it |
| `bedrock:InvokeModel` | The models the agent calls | The agent's own work |

The stack's outputs `S3OutputBucketName` and `CustomerManagedEncryptionKeyArn` give the first two
names. If you supplied your own encryption key, its key policy must also let the agent's role
decrypt.

The agent needs no permission to write to a bucket of the stack, because it returns its result in
the answer. The output bucket also holds the extraction results of every document, so a grant on
the whole bucket lets the agent read those too.

## Network access

| From | To | When you must act |
|---|---|---|
| The Extraction function | AgentCore (`bedrock-agentcore`) | Only when the stack's functions run in your VPC. See [Run in a Private Network](./run-in-a-private-network.md) |
| The agent | Amazon S3, AWS KMS, Amazon Bedrock | Only when you attach the agent's runtime to a VPC |

## Data that leaves the accelerator

The request holds the document's ID, the class schema and the page locations. The agent reads the
page images and text. The accelerator does not control what the agent does with them: which models
it calls, in which Region, and what it logs or stores.
