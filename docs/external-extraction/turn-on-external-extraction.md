---
title: "Turn On External Extraction"
description: "Point a configuration profile at your agent and process a document"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Turn On External Extraction

These steps point a configuration profile at your agent and process one document with it.

## Before you start

You need:

- A deployed stack, in a commercial AWS Region.
- An agent that follows [version 1 of the contract](./contract-v1.md), deployed on AgentCore
  Runtime in the stack's account and Region. To try the mode without an agent of your own, do the
  [tutorial](./tutorial-deploy-the-sample-agent.md).
- A runtime name that starts with `GENAIIDP_`. A runtime cannot be renamed, so create it with this
  name.
- An execution role for the agent that can
  [read the stack's output bucket](./permissions-and-network.md#what-the-agents-role-needs).
- The AWS CLI, and [`idp-cli`](../idp-cli.md).

If the stack's functions run in your VPC, do
[Run in a Private Network](./run-in-a-private-network.md) first.

## Find the runtime and its endpoint

1. List the runtimes that the stack may call:

   ```bash
   aws bedrock-agentcore-control list-agent-runtimes \
     --query "agentRuntimes[?starts_with(agentRuntimeName, 'GENAIIDP_')].[agentRuntimeName, agentRuntimeId, agentRuntimeArn, agentRuntimeVersion]" \
     --output table
   ```

2. Note the runtime's ARN, ID and version.
3. List its endpoints:

   ```bash
   aws bedrock-agentcore-control list-agent-runtime-endpoints \
     --agent-runtime-id <runtime-id>
   ```

4. If the only endpoint is `DEFAULT`, create one that stays on the current version:

   ```bash
   aws bedrock-agentcore-control create-agent-runtime-endpoint \
     --agent-runtime-id <runtime-id> \
     --name v1 \
     --agent-runtime-version <version>
   ```

5. Repeat step 3 until the endpoint's status is `READY`.

## Change the configuration

1. Download the profile you want to change:

   ```bash
   idp-cli config-download --stack-name <stack-name> \
     --config-profile <profile> --output config.yaml
   ```

2. In `config.yaml`, set the mode and the agent:

   ```yaml
   extraction:
     mode: external
     external:
       runtime_arn: <runtime-arn>
       qualifier: v1
   ```

3. Check the file:

   ```bash
   idp-cli config-validate --config-file config.yaml
   ```

4. Upload it as a new profile, so that the original profile stays unchanged:

   ```bash
   idp-cli config-upload --stack-name <stack-name> \
     --config-file config.yaml --config-profile external-agent
   ```

You can make the same change in the web UI. On the Configuration page, set **Extraction mode** to
**External**, then fill in **External agent settings**.

## Process a document

1. Put one PDF in an empty folder.
2. Process the folder with the new profile:

   ```bash
   idp-cli process --stack-name <stack-name> --dir <folder> \
     --config-profile external-agent --monitor
   ```

3. Open the document in the web UI.
4. Open the **Processing Report** of a section.
5. Make sure that it says **External agent extraction**, and names your runtime and endpoint.

To check every section with one command instead, see [Verify a Deployment](./verify-a-deployment.md).

## If the document fails

The document's error contains one of these:

| Error | Cause | What to do |
|---|---|---|
| `AccessDeniedException` | AWS refused the call | Check that the runtime is in the stack's account and Region |
| `ResourceNotFoundException` | The runtime or the endpoint does not exist | Check the ARN and the endpoint's name |
| `invalid_response` | The answer breaks the contract | Read the field and the rule that the error names, and correct the agent |
| `the agent did not answer within …` | The agent ran past the deadline | Make the agent stop before the deadline and answer `failed`. For a section that needs longer, [let the agent work in the background](./extract-large-sections.md) |
| Another code | The agent answered `failed` | Read the agent's message, and its log group `/aws/bedrock-agentcore/runtimes/<runtime-id>-<endpoint>` |

To find the agent's log of one section, search for the request's session ID. It is the SHA-256 of
`<workflow execution ARN>|<section ID>`:

```bash
printf '%s' '<execution-arn>|<section-id>' | shasum -a 256
```

## Turn it off

Set `extraction.mode` to `simple` or `advanced` in the profile. The agent settings can stay. They
are ignored in the other modes.
