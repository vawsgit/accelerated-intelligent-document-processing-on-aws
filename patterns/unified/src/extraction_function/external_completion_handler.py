# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Wakes the workflow when an external agent has written its response.

``ExternalExtractionWaitStep`` waits while an agent extracts a large section. The agent
writes its response to the output bucket, which sends an event here. This handler only
ends the wait: ``ExtractionStep`` then reads, checks and saves the response, as it does
for a section the agent answers at once.

The object's key comes from whoever wrote the object. It is trusted only as far as the row
that the accelerator stored under it before it asked the agent.

Packaged in the same container image as ``index.handler``, and selected with
``ImageConfig.Command: ["external_completion_handler.handler"]``.
"""

import logging
import os

from idp_common.utils.task_tokens import end_wait, read_task_token

logger = logging.getLogger()
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))


def handler(event, context):
    key = event["detail"]["object"]["key"]
    stored = read_task_token(key)
    if stored is None:
        # Such as the late response to a run whose row has expired.
        logger.warning("No workflow waits for %s", key)
    elif end_wait(stored.token):
        logger.info("The workflow continues with %s", key)
    else:
        # The agent wrote its response again, or after the wait had ended.
        logger.info("The workflow no longer waits for %s", key)
