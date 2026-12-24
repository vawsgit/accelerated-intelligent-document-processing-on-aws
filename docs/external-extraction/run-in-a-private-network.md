---
title: "Run External Extraction in a Private Network"
description: "The VPC endpoint the stack needs to reach the agent"
---

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0

# Run External Extraction in a Private Network

When the stack's functions run in your VPC (`DeployInVPC=true`), the Extraction function needs a
route to AgentCore. An interface VPC endpoint for `bedrock-agentcore` gives it one. The accelerator's
endpoint tools do not create this endpoint unless you ask for it.

## Create the endpoint

Do one of these, depending on how you created the VPC's other endpoints.

**With the deploy script:**

1. Preview the change:

   ```bash
   python scripts/deploy-vpc-endpoints.py \
     --vpc-id <vpc-id> \
     --stack-name <stack-name> \
     --region <region> \
     --optional-endpoints bedrock-agentcore \
     --dry-run
   ```

2. Run the command again without `--dry-run`.

The script keeps the optional endpoints that its stack created earlier.

**With the template `scripts/vpc-endpoints.yaml`:** set `CreateBedrockAgentCoreEndpoint` to `true`,
and update the endpoints stack.

A VPC with a NAT gateway needs no endpoint, but read
[Runs longer than 350 seconds](#runs-longer-than-350-seconds) first.

## Check it

1. Check that the endpoint's state is `available`:

   ```bash
   aws ec2 describe-vpc-endpoints --region <region> \
     --filters Name=vpc-id,Values=<vpc-id> \
       Name=service-name,Values=com.amazonaws.<region>.bedrock-agentcore \
     --query "VpcEndpoints[].[VpcEndpointId, State]" --output table
   ```

2. Process one document with a profile in external mode.
3. If the document fails with a connection error, check that the endpoint's security group accepts
   HTTPS from the stack's Lambda security group.

## Runs longer than 350 seconds

The connection carries no data while the agent works. A NAT gateway
[drops a connection that is idle for 350 seconds](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-troubleshooting.html#nat-gateway-troubleshooting-timeout).
The answer of a longer run then never arrives, and the Extraction step waits until its deadline. It
retries once, and an agent that stored its answer can
[replay it](./how-it-works.md#every-retry-has-the-same-request-id).

This behaviour has not been measured with an interface VPC endpoint. Test your longest section
before you rely on it in a VPC.

To avoid it, let the agent [work in the background](./extract-large-sections.md) on the sections
that take longer than 350 seconds. The call then ends as soon as the agent accepts the request, and
no connection stays open during the work. The function that continues the workflow needs a route to
AWS Step Functions (`states`), whose endpoint the accelerator's endpoint tools create by default.

## The agent's own network

The agent's runtime has its own network settings, which this endpoint does not change. If you attach
the runtime to a VPC, it needs routes to Amazon S3, AWS KMS and Amazon Bedrock there.

## Related pages

- [Permissions and Network Access](./permissions-and-network.md)
- [VPC Secured Mode Guide](../vpc-secured-mode.md), for the full endpoint inventory
- [Deploying IDP in a Private Network](../deployment-private-network.md)
