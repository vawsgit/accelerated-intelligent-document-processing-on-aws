---
title: "External Extraction Settings"
description: "The settings, and which other extraction settings apply"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# External Extraction Settings

This page lists the settings of external extraction, and says which of the other extraction
settings apply in this mode.

```yaml
extraction:
  mode: external
  external:
    runtime_arn: arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/GENAIIDP_invoices-a1B2c3D4e5
    qualifier: v1
    contract_version: "1"
    long_run_page_threshold: 20
```

On the Configuration page they are under **External agent settings**, which appears when
**Extraction mode** is **External**.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `extraction.mode` | `simple` | `external` sends every section to the agent |
| `extraction.external.runtime_arn` | none, required | ARN of the agent's AgentCore runtime. The runtime's name must start with `GENAIIDP_`, and the runtime must be in the stack's account and Region |
| `extraction.external.qualifier` | none, required | Name of the runtime endpoint to call. The endpoint selects the agent's version |
| `extraction.external.contract_version` | `"1"` | Version of the [contract](./contract-v1.md). `1` is the only version |
| `extraction.external.long_run_page_threshold` | `0` | Sections with at least this many pages are [extracted in the background](./extract-large-sections.md). `0` means never |

How long the workflow waits for a background run is a stack parameter,
`ExternalExtractionCallbackTimeoutSeconds`, and not a setting of the profile. See
[Change how long the workflow waits](./extract-large-sections.md#optional-change-how-long-the-workflow-waits).

The first three `external` settings are checked only when the mode is `external`. In the other modes an
incomplete block is kept and ignored, so you can prepare it first.

### `DEFAULT` follows the newest version

AgentCore gives every runtime an endpoint named `DEFAULT`, which always serves the newest version.
Your results can then change when the agent's owner deploys. Create a named endpoint, such as `v1`,
to stay on one version. A profile that names `DEFAULT` is accepted with a warning.

## When a configuration is refused

Saving, `idp-cli config-validate` and `idp-cli config-upload` refuse a profile in external mode
when:

- `runtime_arn` or `qualifier` is empty
- `runtime_arn` is not the ARN of an AgentCore runtime
- the runtime's name does not start with `GENAIIDP_`
- `contract_version` is not `1`
- `long_run_page_threshold` is not a whole number, or is below 0. This is refused in every mode

They do not call AWS, so they do not find a runtime that does not exist, or one in another account
or Region. The first document then fails with the AWS error.

## Other extraction settings in this mode

| Setting | In external mode |
|---|---|
| Document classes and their fields | Apply. The agent receives the class schema |
| `extraction.coercion` | Applies |
| `extraction.validation` | Applies. `fail_action: escalate` records the failure and calls no model, and saving warns about it |
| `extraction.row_shortfall_action` | Applies |
| `extraction.confidence` | Applies. `integrated` is treated as `separate` |
| `extraction.geometry` | Applies |
| `extraction.model`, `model_params`, `prompt_cache`, `image`, the prompts, `custom_prompt_lambda_arn` | Ignored. The agent chooses its own model and builds its own prompt |
| `extraction.agentic` | Ignored, including sharding |
| Extraction model and prompt overrides on a class | Ignored |

The Configuration page hides the ignored settings.

## Hook-only profiles

A [hook-only profile](../configuration.md#hook-only-profiles)
(`model_routing.require_lambda_hook: true`) may use external mode, because the accelerator then
makes no extraction model call. The profile does not control the agent. The model calls that the
agent makes go where the agent's owner sends them.

## Before you go back to an earlier release

An earlier release does not know the value `external`, and cannot load a profile that has it.

1. Switch every profile in external mode to `simple` or `advanced`.
2. Update the stack to the earlier release.
