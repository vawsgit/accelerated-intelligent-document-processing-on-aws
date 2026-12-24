# internal/emulator/

| Folder | What it is |
|---|---|
| [`emulator-tests/`](emulator-tests/CLAUDE.md) | End-to-end tests of a checkout's templates and handlers on AWS's emulator in Docker. No AWS account |
| `checks/` | Tests of `emulator-tests/` itself, without Docker |

## Verify a change with the emulator tests

Run them after a structural change: an event, a queue, a workflow state, a connection in a
template, or a value one step writes and another reads. They do not replace `make test`,
`make lint` or a real deployment. The [guide](emulator-tests/CLAUDE.md#what-a-pass-does-not-prove)
lists what a pass does not prove.

Run the command from the root of the checkout you changed. It tests that checkout, which may
be any worktree. Only the main checkout has this folder, so give its path:

```bash
make -f <main checkout>/internal/emulator/Makefile emulator-test ONLY=processing
```

1. Pick the theme that covers the change, or leave out `ONLY` to run everything.
2. If a test fails, read `scratch/emulator-tests/verdict.json` in the checkout you changed.
   It names the workflow state, its input and the handler's traceback.
3. If a changed behaviour has no test, add one. The [guide](emulator-tests/CLAUDE.md) says
   where and how.

One emulator runs at a time on a machine. A second run waits for the first.

If `internal/emulator/.venv` does not exist, run the target `emulator-setup` once.
