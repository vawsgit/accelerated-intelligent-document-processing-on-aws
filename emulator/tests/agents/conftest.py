# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The fake extraction agent of a scenario."""

import uuid

import pytest
import yaml
from harness import agent


@pytest.fixture
def external_agent(scenario):
    """An agent the application may call, with the answers of ``answers.yaml``.

    Its name is new each time, because a kept stack still has the agents of earlier tests.
    """
    answers = yaml.safe_load((scenario.data / "answers.yaml").read_text())["Agent"]
    name = f"GENAIIDP_{scenario.name}_{uuid.uuid4().hex[:8]}"
    return agent.deploy(scenario.deployment.session, name, answers)
