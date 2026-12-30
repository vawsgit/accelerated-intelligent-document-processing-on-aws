# GPT-6.2 Sol with cleaned page images

Experiment code for the extraction harness paper. This is not part of the accelerator.

Amazon Bedrock refuses requests to GPT-6.2 Sol when the scanned pages are too large as lossless images. This function
receives a simple-extraction request from the accelerator, cleans each page image, and sends the request to the model.
Cleaning makes the paper white, keeps 8 levels of grey, and keeps coloured areas in colour. The content of the page is
not resized. A white margin of at most 31 pixels at the right and bottom makes both sides divide by 32, the size of the
blocks in which the model reads an image.

The cleaning settings are the constants at the top of `src/index.py`. They are fixed for the paper.

## Deploy

1. Set `STACK` to the name of the accelerator stack.
2. Read its working bucket and its key:

   ```bash
   aws cloudformation describe-stack-resource --stack-name "$STACK" --logical-resource-id WorkingBucket --query StackResourceDetail.PhysicalResourceId --output text
   aws cloudformation describe-stack-resource --stack-name "$STACK" --logical-resource-id CustomerManagedEncryptionKey --query StackResourceDetail.PhysicalResourceId --output text
   ```

3. Build and deploy from this folder. `KmsKeyArn` takes the full ARN of the key:

   ```bash
   sam build
   sam deploy --stack-name idp-paper-gpt-clean-hook --resolve-s3 --capabilities CAPABILITY_IAM --parameter-overrides WorkingBucket=<bucket> KmsKeyArn=<key ARN> TargetModelId=us.openai.gpt-6.2-sol
   ```

4. In the configuration profile, set `extraction.model` to `LambdaHook` and `extraction.model_lambda_hook_arn` to the
   output `HookArn`.
