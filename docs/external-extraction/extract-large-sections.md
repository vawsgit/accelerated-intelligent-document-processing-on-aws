---
title: "Extract Large Sections"
description: "Let the agent work in the background on sections that need more than 14 minutes"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Extract Large Sections

An agent normally has about 14 minutes to answer a section. These steps let it take hours for a
large one: the agent accepts the request at once, works in the background, and writes its response
to Amazon S3. The workflow waits for that object, by default for up to 2 hours.

You choose a number of pages. Sections with at least that many pages run in the background, and
smaller ones are still answered in the call.

## Before you start

You need:

- A profile that already [extracts with your agent](./turn-on-external-extraction.md).
- An agent that handles the `async` mode of the contract. See
  [Background runs](./contract-v1.md#background-runs).
- Permission to change the agent's execution role.

## Let the agent write its response

1. Find the names of the stack's output bucket and encryption key:

   ```bash
   aws cloudformation describe-stacks --stack-name <stack-name> \
     --query "Stacks[0].Outputs[?OutputKey=='S3OutputBucketName' || OutputKey=='CustomerManagedEncryptionKeyArn'].[OutputKey, OutputValue]" \
     --output table
   ```

2. Add these statements to the policy of the agent's execution role:

   ```json
   [
     {
       "Effect": "Allow",
       "Action": "s3:PutObject",
       "Resource": "arn:aws:s3:::<output-bucket>/*/sections/*/external/*.response.json"
     },
     {
       "Effect": "Allow",
       "Action": "kms:GenerateDataKey",
       "Resource": "<encryption-key-arn>"
     }
   ]
   ```

With this pattern the agent can write responses and nothing else. It cannot replace a saved result.

## Set the page threshold

1. Download the profile:

   ```bash
   idp-cli config-download --stack-name <stack-name> \
     --config-profile external-agent --output config.yaml
   ```

2. Add `long_run_page_threshold`:

   ```yaml
   extraction:
     mode: external
     external:
       runtime_arn: <runtime-arn>
       qualifier: v1
       long_run_page_threshold: 20
   ```

3. Upload it:

   ```bash
   idp-cli config-upload --stack-name <stack-name> \
     --config-file config.yaml --config-profile external-agent
   ```

In the web UI the setting is **Background run from this many pages**, under **External agent
settings**.

Choose the number from your own runs. The metric
[`ExternalAgentLatency`](./metering-and-metrics.md#metrics) shows how long the agent takes. Set the
threshold well below the size at which a run comes close to 14 minutes.

## Optional: change how long the workflow waits

The stack parameter `ExternalExtractionCallbackTimeoutSeconds` sets the limit. It is 7200 seconds
(2 hours) by default, and accepts 60 to 86400.

```bash
idp-cli deploy --stack-name <stack-name> \
  --parameters "ExternalExtractionCallbackTimeoutSeconds=14400" --wait
```

Two other limits apply:

- `WorkflowExecutionTimeoutSeconds` ends the whole workflow, by default after 6 hours. Keep the wait
  below it, or the document ends as timed out before the section can fail with a clear error.
- AgentCore ends background work after 8 hours.

## Check it

1. Process a document that has a section above the threshold.
2. While the agent works, the document's status is `EXTRACTING`. Find the workflow in the
   document's details in the web UI, and list when each section began to wait:

   ```bash
   aws stepfunctions get-execution-history --execution-arn <execution-arn> \
     --query "events[?stateEnteredEventDetails.name=='ExternalExtractionWaitStep'].timestamp"
   ```

   A document of more than 30 sections runs each section as a child execution. For one of those,
   open the Map Run of `ProcessSectionsDistributed` in the Step Functions console. Then use the
   section's child execution ARN, and the state name `ChildExternalExtractionWaitStep`.

3. When the agent has finished, list its response:

   ```bash
   aws s3 ls s3://<output-bucket>/<document-key>/sections/<section-id>/external/
   ```

4. Open the section's **Processing Report**. It says **External agent extraction**, as for a small
   section.

## If the section fails

| Error | Cause | What to do |
|---|---|---|
| `no_response: the agent wrote no response within … seconds` | The agent stopped, could not write the object, or needs longer than the limit | Read the agent's log. Check the permission above. If the agent was still working, raise the limit |
| `invalid_response: the agent answered 'succeeded', not 'accepted'` | The agent does not support background runs, and answered in the call | Set the threshold to `0`, or add the `async` mode to the agent |
| `invalid_response`, with a field and a rule | The object breaks the contract | Correct the agent |
| Another code | The agent wrote a `failed` response | Read the agent's message |

A wait that ended is not repeated, because a second wait could pay for a second run. To try again,
process the document again.

One cause of `no_response` is the agent's health check. AgentCore ends a session after 15 minutes of
`Healthy`, so an agent that works in the background must report `HealthyBusy`.
See [Background runs](./contract-v1.md#background-runs).

## A waiting section uses workflow capacity

A document that waits counts toward `MaxConcurrentWorkflows` until it ends. Many large sections at
once can hold back other documents. Raise `MaxConcurrentWorkflows` if the queue grows while
documents wait. No function runs during the wait.

Also raise `ExecutionTimeThresholdMs`. Otherwise `SlowExecutionsAlarm` fires for documents that take
longer than 5 minutes.

## Turn it off

Set `long_run_page_threshold` to `0`. The agent then answers every section in the call.
