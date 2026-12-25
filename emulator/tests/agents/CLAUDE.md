# agents

Tests here assert what happens between the application and an agent.

**Belongs here:** a call to an agent outside the application, what the application does with
its reply, and a workflow step that waits for an agent's result.

**Goes elsewhere:** the rest of the document's workflow, and extraction by the application's
own model calls (`processing`). How a chat reply streams to the browser is the
[UX test](../../../../.claude/skills/ux-test/SKILL.md).

`task_token_resume` tests the emulator and not the application: a step that waits for a task
token resumes when an object reaches the output bucket. If a test of a waiting step fails,
run it first. If it fails too, the cause is the emulator or the harness.

The `external_*` scenarios run `extraction.mode: external` against a fake agent on the
emulator's AgentCore Runtime:

- The fixture `external_agent` deploys it with the answers under `Agent` in `answers.yaml`.
  `harness/agent.py` describes that file.
- Pass its settings to the profile: `scenario.install_profile(external_agent.settings)`.
- Read what it was asked with `external_agent.requests(execution_arn, section_id)`.
- For a section it extracts in the background, wait with
  `external_agent.wait_for_request(scenario, key, section_id)`. Then write its response with
  `external_agent.finish(request)`, because the fake agent cannot reach Amazon S3.

The emulator does not wait for a task token inside a Map, so `harness/waits.py` gives each
such step a workflow of its own. An error in that step reaches the Map as
`States.TaskFailed`, so test its `Catch` in the application's unit tests.

When nobody sends the token, the emulator ends the workflow as `FAILED` with the error
`States.Timeout`. Assert the error, not the status.
