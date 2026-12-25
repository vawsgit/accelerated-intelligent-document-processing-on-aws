# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

import os
import sys
from pathlib import Path

SAMPLE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SAMPLE / "agent"), str(SAMPLE)]

# The modules read these when they are imported.
os.environ["OUTPUT_BUCKET"] = "idp-output"
os.environ["MODEL_ID"] = "us.anthropic.claude-sonnet-5"
os.environ["MAX_OUTPUT_TOKENS"] = "32000"
os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
os.environ["AWS_ACCESS_KEY_ID"] = "AKIAIOSFODNN7EXAMPLE"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing-EXAMPLE"
