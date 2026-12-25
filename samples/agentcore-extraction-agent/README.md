# Sample external extraction agent

This agent extracts the fields of a document section for the accelerator's
[external extraction mode](../../docs/external-extraction/index.md). It runs on Amazon Bedrock
AgentCore Runtime and uses the [Strands Agents](https://strandsagents.com) framework. Deploy it to
see the mode work, then replace its extraction with your own.

It follows every rule of the [agent contract](../../docs/external-extraction/contract-v1.md):
results in the call, background runs, repeated requests, the deadline, usage, and failures without
document content.

| File | What it does |
|---|---|
| [`agent/app.py`](agent/app.py) | Receives a request, checks it, keeps the deadline and answers. You can keep it for your own agent |
| [`agent/extract.py`](agent/extract.py) | Reads the pages and asks a model for the fields. Replace it with your own agent |
| [`template.yaml`](template.yaml) | Creates the runtime, its endpoint, its role and its log group |
| [`requirements.txt`](requirements.txt) | The packages that go into the agent's zip file |
| [`verify_cli.py`](verify_cli.py) | Processes one document on your stack and checks how each section was extracted |

## Before you start

You need:

- A deployed accelerator stack in a commercial AWS Region.
- Access to the model in Amazon Bedrock. The default is `us.anthropic.claude-sonnet-5`.
- [uv](https://docs.astral.sh/uv/), the AWS CLI, and [`idp-cli`](../../docs/idp-cli.md).
- Permission to create an IAM role, an AgentCore runtime and a log group.

You pay for the model's tokens and for the time the agent runs on AgentCore.

Run all commands in this folder. In PowerShell, write each command on one line, without the `\` at
the end of its lines.

## Build the zip file

AgentCore installs no packages, so the zip file holds the agent and all its packages, built for
arm64 Linux.

1. Download the packages:

   ```bash
   uv pip install --python-platform aarch64-manylinux2014 --python-version 3.12 \
     --only-binary :all: --target build/packages -r requirements.txt
   ```

2. Put them and the agent in one zip file:

   ```bash
   cd build/packages
   uv run --no-project python -m zipfile -c ../agent-1.zip . ../../agent/app.py ../../agent/extract.py
   cd ../..
   ```

## Upload it

1. If you have no private bucket for it in the stack's Region, create one:

   ```bash
   aws s3 mb s3://<code-bucket>
   ```

2. Upload the file:

   ```bash
   aws s3 cp build/agent-1.zip s3://<code-bucket>/extraction-agent/agent-1.zip
   ```

## Deploy

1. Find the accelerator's output bucket and encryption key:

   ```bash
   aws cloudformation describe-stacks --stack-name <accelerator-stack> \
     --query "Stacks[0].Outputs[?OutputKey=='S3OutputBucketName' || OutputKey=='CustomerManagedEncryptionKeyArn'].[OutputKey, OutputValue]" \
     --output table
   ```

2. Create the agent's stack. AgentCore needs about 10 minutes for it.

   ```bash
   aws cloudformation deploy --stack-name extraction-agent --template-file template.yaml \
     --capabilities CAPABILITY_IAM --parameter-overrides \
     CodeBucket=<code-bucket> CodeKey=extraction-agent/agent-1.zip \
     OutputBucketName=<output-bucket> \
     CustomerManagedEncryptionKeyArn=<encryption-key-arn>
   ```

3. Note the runtime's ARN and the endpoint's name:

   ```bash
   aws cloudformation describe-stacks --stack-name extraction-agent \
     --query "Stacks[0].Outputs[].[OutputKey, OutputValue]" --output table
   ```

4. If you supplied your own encryption key to the accelerator, add this statement to the key's
   policy. The agent's stack has the role's ARN in its output `AgentRoleArn`.

   ```json
   {
     "Effect": "Allow",
     "Principal": { "AWS": "<agent-role-arn>" },
     "Action": ["kms:Decrypt", "kms:GenerateDataKey"],
     "Resource": "*"
   }
   ```

The template's other parameters are `AgentName`, `ModelId`, `MaxOutputTokens` and
`LogRetentionDays`. The runtime uses the network mode `PUBLIC`: the agent can reach the internet,
but nobody can call it without AWS permission.

## Connect it to a profile

1. Download a configuration profile, such as `default`:

   ```bash
   idp-cli config-download --stack-name <accelerator-stack> \
     --config-profile default --output config.yaml
   ```

2. In `config.yaml`, set these values under `extraction`. Keep the others.

   ```yaml
   extraction:
     mode: external
     external:
       runtime_arn: <runtime-arn>
       qualifier: v1
   ```

3. Upload it as a new profile, so that the first one stays as it is:

   ```bash
   idp-cli config-upload --stack-name <accelerator-stack> \
     --config-file config.yaml --config-profile external-agent
   ```

## Check it

Process one document with the new profile:

```bash
uv run verify_cli.py --stack-name <accelerator-stack> --config-profile external-agent \
  --document ../lending_package.pdf
```

The script prints one line for each section, then `PASSED` or what is wrong.
[Verify a deployment](../../docs/external-extraction/verify-a-deployment.md) explains its options
and its messages.

To let the agent work in the background on large sections, follow
[Extract Large Sections](../../docs/external-extraction/extract-large-sections.md). The agent's role
already has the permission it needs.

## Change the agent

1. Change `agent/extract.py` or `agent/app.py`.
2. Run the tests. They check every answer against the contract's schema files:

   ```bash
   uv run --with pytest --with jsonschema --with httpx --with pyyaml \
     --with-requirements requirements.txt pytest tests
   ```

3. Build and upload the zip file again under a new name, such as `agent-2.zip`. CloudFormation does
   not notice a changed file under the same name.
4. Deploy it:

   ```bash
   aws cloudformation deploy --stack-name extraction-agent --template-file template.yaml \
     --capabilities CAPABILITY_IAM --parameter-overrides CodeKey=extraction-agent/agent-2.zip
   ```

The endpoint `v1` then serves the new code, and the profile needs no change.
[Write your own agent](../../docs/external-extraction/write-your-own-agent.md) describes what your
agent must do.

## Use it for the notebook or a second stack

One copy of the agent reads one bucket. For the notebook
[`step3_extraction_with_external_agent.ipynb`](../../notebooks/examples/step3_extraction_with_external_agent.ipynb),
deploy a second copy with another stack name, another `AgentName`, and the notebook's output bucket.
That bucket has no encryption key of its own, so leave `CustomerManagedEncryptionKeyArn` out:

```bash
aws cloudformation deploy --stack-name extraction-agent-notebook --template-file template.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides AgentName=notebook \
  CodeBucket=<code-bucket> CodeKey=extraction-agent/agent-1.zip \
  OutputBucketName=<notebook-output-bucket>
```

## What the agent does

- It gives the model the OCR text of all pages of the section. The model can open up to 10 page
  images in a run, for example for a checkbox.
- It remembers its answers while the session lives, which is 15 minutes after the last work. A
  retry within that time gets the first answer again. A later one starts a new run.
- It reads and writes only in the output bucket it was deployed for. The model has two tools: open
  a page of this section, and return the fields.
- It calls Amazon Bedrock itself. A profile that sends every model call to your own function
  ([hook-only](../../docs/external-extraction/configuration.md#hook-only-profiles)) does not control
  these calls. For such a profile, change the model in `agent/extract.py` first.

It is a starting point, and not tuned for a document type. It asks for all fields in one answer, so
it can leave out rows of a very long table. For such documents, use the accelerator's
[advanced extraction](../../docs/extraction-and-confidence.md), or split the section in your own agent.

These are the codes of its `failed` answers:

| Code | Cause | What to do |
|---|---|---|
| `deadline_exceeded` | The run was not ready 15 seconds before the deadline | Let large sections [run in the background](../../docs/external-extraction/extract-large-sections.md) |
| `section_too_large` | The text does not fit into the model's context | Use a model with a larger context |
| `output_limit_reached` | The fields do not fit into the longest answer that the agent allows | Raise `MaxOutputTokens`, up to the limit of your model |
| `no_fields_returned` | The model ended twice without returning fields | Read the class's descriptions, or use another model |
| `extraction_failed` | A call to AWS failed. The message names the call and the error | For `AccessDenied`, check `OutputBucketName`, `CustomerManagedEncryptionKeyArn` and `ModelId` |
| `invalid_request` | The request names another bucket, or breaks the contract | Check `OutputBucketName` |

The agent logs one line for each run, with the request ID and the code, to
`/aws/bedrock-agentcore/runtimes/<runtime-id>-v1`.

## Remove it

1. Set `extraction.mode` to `simple` or `advanced` in every profile that uses the agent. A document
   processed with such a profile fails once the agent is gone.
2. Delete the stack:

   ```bash
   aws cloudformation delete-stack --stack-name extraction-agent
   ```

3. Delete the zip files from your code bucket.
