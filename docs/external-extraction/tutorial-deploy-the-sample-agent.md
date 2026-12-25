---
title: "Tutorial: Deploy the Sample Agent"
description: "See external extraction work on your own stack before you build an agent"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Tutorial: Deploy the Sample Agent

In this tutorial you deploy the
[sample agent](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/tree/develop/samples/agentcore-extraction-agent),
let it extract a lending package, and see it work in both ways: in the call, and in the background.
At the end you remove it.

## Before you start

You need:

- A deployed stack for testing, in a commercial AWS Region, and a clone of this repository.
- Access to `us.anthropic.claude-sonnet-5` in Amazon Bedrock.
- The AWS CLI, [uv](https://docs.astral.sh/uv/) and [`idp-cli`](../idp-cli.md).
- Permission to create an IAM role, an AgentCore runtime and a log group.

You pay for the tokens of the model and for the time the agent runs on AgentCore.

## 1. Deploy the agent

1. In your clone, open the folder `samples/agentcore-extraction-agent`.
2. Do the steps **Build the zip file**, **Upload it** and **Deploy** of its
   [README](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/blob/develop/samples/agentcore-extraction-agent/README.md).
3. Note the output `AgentRuntimeArn`.

You now have a runtime whose name starts with `GENAIIDP_`. The stack may call it because of that
name, so the stack itself needs no change.

## 2. Make a profile that uses it

1. Take the lending preset as the base:

   ```bash
   cp ../../config_library/unified/lending-package-sample/config.yaml config.yaml
   ```

2. Add these lines at the end of `config.yaml`:

   ```yaml
   extraction:
     mode: external
     external:
       runtime_arn: <runtime-arn>
       qualifier: v1
   ```

3. Upload it as a new profile:

   ```bash
   idp-cli config-upload --stack-name <stack-name> \
     --config-file config.yaml --config-profile sample-agent
   ```

## 3. Extract a document in the call

Process the lending package and check the result:

```bash
uv run verify_cli.py --stack-name <stack-name> --config-profile sample-agent \
  --document ../lending_package.pdf
```

The script prints one line for each section, with its class, its pages and the number of values that
the agent found. Each line ends with `in the call`: the workflow sent the request and waited for the
answer. The last line is `PASSED`.

If the last line starts with `FAILED`, read
[what the messages mean](./verify-a-deployment.md#what-the-messages-mean).

## 4. Look at the result

1. Copy the document's name from the first line of the script's output.
2. In the web UI, open that document.
3. Open the **Processing Report** of a section. It says **External agent extraction** and names your
   runtime.
4. Open the section's data. The fields have a confidence and a position on the page, as in every
   other extraction mode. The accelerator adds both after the agent has answered.

## 5. Extract the same document in the background

A real document can hold a section that needs longer than the 14 minutes of a call. A low threshold
shows how the workflow treats it.

1. In `config.yaml`, add the threshold below `qualifier`:

   ```yaml
       qualifier: v1
       long_run_page_threshold: 1
   ```

2. Upload it again:

   ```bash
   idp-cli config-upload --stack-name <stack-name> \
     --config-file config.yaml --config-profile sample-agent
   ```

3. Process the document again, and tell the script what to expect:

   ```bash
   uv run verify_cli.py --stack-name <stack-name> --config-profile sample-agent \
     --document ../lending_package.pdf --background-from 1
   ```

Each line now ends with `in the background`. The agent accepted the request at once, and wrote its
response to Amazon S3 later. The workflow continued when the file was there.

## 6. Remove everything

1. Delete the two documents in the web UI. Their names start with `verify-external-agent/`.
2. Delete the profile:

   ```bash
   idp-cli config-delete --stack-name <stack-name> --config-profile sample-agent
   ```

3. Do the steps under **Remove it** in the sample's README.

## Next steps

- [Write your own agent](./write-your-own-agent.md)
- [Choose a threshold for large sections](./extract-large-sections.md#set-the-page-threshold)
