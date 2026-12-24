# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The fake extraction agent: a Python agent on the emulator's AgentCore Runtime.

The application calls it with ``InvokeAgentRuntime``, as it calls a real one. It answers
from the scenario's ``answers.yaml``, by the class and the document of the request:

.. code-block:: yaml

    Agent:
      - class: W2
        document: w2.pdf          # text in the S3 key of the section's first page
        response:                 # contract_version and request_id are filled in
          status: succeeded
          result: {box_1_wages: "55151.93"}
          usage: [...]

The emulator starts the agent anew for each request, and it can call no AWS service. So it
prints each request, and :meth:`FakeAgent.requests` reads them from the runtime's log.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from dataclasses import dataclass
from typing import Any

from .emulator import ACCOUNT_ID
from .worker import EXCHANGE

#: The endpoint, which the application's configuration names as the qualifier.
QUALIFIER = "v1"
ROLE = "idp-emulator-agent"
#: Starts each line of the agent's log that holds a request.
PREFIX = "request "
READY_SECONDS = 30

SOURCE = """
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

ANSWERS = json.loads(@ANSWERS@)


def answer(request):
    print("@PREFIX@" + json.dumps(request), flush=True)
    section = request["section"]
    for entry in ANSWERS:
        if (
            entry["class"] == section["class_name"]
            and entry["document"] in section["pages"][0]["text_uri"]
        ):
            return {
                "contract_version": "1",
                "request_id": request["request_id"],
                **entry["response"],
            }
    raise LookupError("no answer for " + section["class_name"])


class Agent(BaseHTTPRequestHandler):
    def reply(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        self.reply({"status": "Healthy"})

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.reply(answer(json.loads(self.rfile.read(length))))


HTTPServer(("0.0.0.0", 8080), Agent).serve_forever()
"""


@dataclass
class FakeAgent:
    session: Any
    arn: str

    @property
    def settings(self) -> dict[str, Any]:
        """The configuration that sends a profile's extraction to this agent."""
        return {
            "extraction.mode": "external",
            "extraction.external.runtime_arn": self.arn,
            "extraction.external.qualifier": QUALIFIER,
        }

    def requests(self, execution_arn: str, section_id: str) -> list[dict[str, Any]]:
        """The requests the agent got for one section of a workflow."""
        # Written out here, and not taken from the application, so that a changed
        # request ID is found.
        session = hashlib.sha256(f"{execution_arn}|{section_id}".encode()).hexdigest()
        runtime_id = self.arn.rsplit("/", 1)[-1]
        # AgentCore keeps one log stream for each session.
        events = self.session.client("logs").filter_log_events(
            logGroupName=f"/aws/bedrock-agentcore/runtimes/{runtime_id}-{QUALIFIER}"
        )["events"]
        return [
            json.loads(event["message"].removeprefix(PREFIX))
            for event in events
            if event["message"].startswith(PREFIX) and session in event["logStreamName"]
        ]


def invoke(session: Any, arn: str, session_id: str, payload: Any) -> Any:
    """Call the agent with the credentials of ``session``."""
    reply = session.client("bedrock-agentcore").invoke_agent_runtime(
        agentRuntimeArn=arn,
        qualifier=QUALIFIER,
        runtimeSessionId=session_id,
        payload=json.dumps(payload).encode(),
    )
    return json.loads(reply["response"].read())


def deploy(session: Any, name: str, answers: list[dict[str, Any]]) -> FakeAgent:
    """Deploy a runtime called ``name`` that gives ``answers``."""
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        # In the source, because the emulator starts the agent without the other files
        # of the archive.
        source = SOURCE.replace("@ANSWERS@", repr(json.dumps(answers)))
        archive.writestr("main.py", source.replace("@PREFIX@", PREFIX))
    key = f"agents/{name}.zip"
    session.client("s3").put_object(Bucket=EXCHANGE, Key=key, Body=package.getvalue())
    _create_role(session)
    control = session.client("bedrock-agentcore-control")
    runtime = control.create_agent_runtime(
        agentRuntimeName=name,
        roleArn=f"arn:aws:iam::{ACCOUNT_ID}:role/{ROLE}",
        agentRuntimeArtifact={
            "codeConfiguration": {
                "code": {"s3": {"bucket": EXCHANGE, "prefix": key}},
                "runtime": "PYTHON_3_13",
                "entryPoint": ["main.py"],
            }
        },
        networkConfiguration={"networkMode": "PUBLIC"},
    )
    runtime_id = runtime["agentRuntimeId"]
    _wait_until_ready(
        lambda: control.get_agent_runtime(agentRuntimeId=runtime_id)["status"]
    )
    control.create_agent_runtime_endpoint(agentRuntimeId=runtime_id, name=QUALIFIER)
    _wait_until_ready(
        lambda: control.get_agent_runtime_endpoint(
            agentRuntimeId=runtime_id, endpointName=QUALIFIER
        )["status"]
    )
    return FakeAgent(session, runtime["agentRuntimeArn"])


def _wait_until_ready(status: Any) -> None:
    deadline = time.monotonic() + READY_SECONDS
    while (now := status()) != "READY":
        assert time.monotonic() < deadline, f"the fake agent is {now}, not READY"
        time.sleep(0.25)


def _create_role(session: Any) -> None:
    iam = session.client("iam")
    trust = {
        "Effect": "Allow",
        "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
        "Action": "sts:AssumeRole",
    }
    try:
        iam.create_role(
            RoleName=ROLE,
            AssumeRolePolicyDocument=json.dumps(
                {"Version": "2012-10-17", "Statement": [trust]}
            ),
        )
    except iam.exceptions.EntityAlreadyExistsException:
        pass
