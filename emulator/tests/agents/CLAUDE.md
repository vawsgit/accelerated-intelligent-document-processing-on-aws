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

When nobody sends the token, the emulator ends the workflow as `FAILED` with the error
`States.Timeout`. Assert the error, not the status.
