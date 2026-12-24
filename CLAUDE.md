# internal/

Tools for working on the accelerator that the upstream project does not carry. Each tool has
its own folder, and its `CLAUDE.md` says how to use it.

| Folder | What it is |
|---|---|
| [`emulator/`](emulator/CLAUDE.md) | End-to-end tests of a checkout's templates and handlers on AWS's emulator in Docker. No AWS account. Run them after a structural change |

To add a tool, create its folder and add a row to this table.

## How this folder is stored

This folder is a separate checkout of the branch `internal`, inside the main checkout.
`.git/info/exclude` hides it from the branches of the accelerator, so `git add -A` there
never picks it up.

- To save a change to these files, commit it here: `git -C internal commit`, then
  `git -C internal push origin internal`.
- Commit changes to the application in the application's own checkout, not here.
- Name test files `*_test.py`. The accelerator's `make test` stops when it finds a folder of
  `test_*.py` files that it does not know.
