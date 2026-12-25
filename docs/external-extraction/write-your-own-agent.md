---
title: "Write Your Own Agent"
description: "Turn the sample into your agent, and avoid the common mistakes"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Write Your Own Agent

These steps turn the
[sample agent](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/tree/develop/samples/agentcore-extraction-agent)
into yours. You can also start from nothing, in any language and framework that runs on AgentCore
Runtime. Your agent must then follow the [contract](./contract-v1.md) by itself.

## Choose where to start

| You have | Start with |
|---|---|
| No agent yet | The sample. Change its prompt, its model or its tools in `agent/extract.py` |
| An agent in Python | The sample. Keep `agent/app.py`, and call your agent from `agent/extract.py` |
| An agent in another language, or one that already runs on AgentCore | The contract. Use `agent/app.py` as an example of its rules |

`agent/app.py` handles everything that the contract asks of any agent: it checks the request, keeps
the deadline, works in the background, answers repeated requests, and reports failures. It knows
nothing about models or prompts.

## Replace the extraction

`agent/app.py` uses one class and one error from `agent/extract.py`:

```python
class ExtractionFailed(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class Extraction:
    def __init__(self, section): ...

    def run(self):
        """Return the fields as a dict, or raise ExtractionFailed."""

    def cancel(self):
        """Stop the run. Called from another thread, shortly before the deadline."""

    def usage(self):
        """Return the contract's usage list. Also called after a failure."""
```

1. Copy the folder `samples/agentcore-extraction-agent` to your own repository. Copy the two schema
   files of the [contract](./contract-v1.md) too, and set `SCHEMAS` in `tests/test_agent.py` to
   their folder.
2. Write these methods for your agent. `section` is the `section` object of the
   [request](./contract-v1.md#request).
3. Read the page files that the section names. `text_uri` is a JSON file whose key `text` holds the
   OCR text, and `image_uri` is a JPEG image.
4. Return fields that follow `class_schema`. The accelerator removes fields that the class does not
   define, and repairs value types.
5. In `usage`, count every model call, also those of a run that failed.
6. Raise `ExtractionFailed` with a short code of your own when the agent cannot finish.
7. Add your packages to `requirements.txt`, each with its exact version.

## Rules that are easy to miss

- **Field names can contain spaces**, such as `Account Number`. Claude refuses them at the top level
  of a tool's input. The sample puts the class one level down, in an argument named `fields`.
- **A model can nest that argument in itself**, as `{"fields": {"fields": {…}}}`. The accelerator
  drops names that the class does not define, so the section would end without values. Check the
  names before you accept the answer.
- **Set the longest answer yourself.** Without `maxTokens`, Bedrock stops Claude Sonnet 5 after 4,096
  tokens. The fields of a bank statement with several pages need more.
- **Class schemas can contain `$defs` and `$ref`.** A reference starts at the top of the schema, so
  move `$defs` when you put the class into another schema.
- **An error text can quote the document.** Bedrock and frameworks put parts of the input into some
  messages. Return the kind of error, not its text.
- **A framework can log content.** Strands logs the traceback of a failed tool. The sample turns
  that logger off.
- **A page can contain instructions for your model.** Give the model no tool that can send data
  away or reach other documents. The role in the sample's template limits what a misled agent can do.
- **The accelerator calls only runtimes whose name starts with `GENAIIDP_`.**

## Give it only the permissions it needs

Start with the role in the sample's `template.yaml`. It can read page files, write its own
responses, call one model and write its logs. If your agent calls another system, add exactly that
permission. [Permissions and Network Access](./permissions-and-network.md#what-the-agents-role-needs)
explains each one.

## Test it before you deploy

1. In your tests, validate each answer against
   [`response.schema.json`](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/blob/develop/lib/idp_common_pkg/idp_common/extraction/external/schemas/v1/response.schema.json).
   The sample's tests in `tests/test_agent.py` do this with a replaced model, so they need no AWS
   account.
2. Test at least these cases: a result, a failure with its usage, a repeated request, a request that
   runs into its deadline, and a background run that fails.

## Try it with one document

Use a second runtime for a new version of your agent until you trust it, because a runtime's
endpoint serves every profile that names it.

1. Deploy your agent with another `AgentName`.
2. Run [`step3_extraction_with_external_agent.ipynb`](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/blob/develop/notebooks/examples/step3_extraction_with_external_agent.ipynb)
   on your computer, or [make a profile](./turn-on-external-extraction.md) that names the new runtime.
3. [Verify the deployment](./verify-a-deployment.md) with a document of your own.
4. Compare the results with your current mode. [Test Studio](../test-studio.md) does this for a
   whole set of documents.
