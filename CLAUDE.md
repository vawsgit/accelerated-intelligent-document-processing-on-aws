# internal/

Tools for working on the accelerator that the upstream project does not carry. Each tool has
its own folder, and its `CLAUDE.md` says how to use it.

| Folder | What it is |
|---|---|
| [`emulator/`](emulator/CLAUDE.md) | End-to-end tests of a checkout's templates and handlers on AWS's emulator in Docker. No AWS account. Run them after a structural change |

To add a tool, create its folder and add a row to this table.

## Why these tools are here

The upstream project declined the emulator tests on 2026-12-23
([#2887](https://github.com/aws-solutions-library-samples/accelerated-intelligent-document-processing-on-aws/issues/2887),
closed as not planned). This fork still uses them, so that a coding agent with no AWS
credentials can verify a structural change end to end. They have a branch of their own for
three reasons:

- **Pull requests stay clean.** A pull request holds what its branch holds. No feature branch
  has these files, so there is nothing to remove before a pull request goes upstream.
  `.gitattributes` cannot do this: it changes how files are compared, merged and exported,
  not what a pull request holds.
- **Every checkout can use them.** They test the checkout you run them from, so one copy
  serves every branch and worktree.
- **They do not depend on upstream's answer.** They stay here whether upstream takes them or
  not.

To propose a tool upstream:

1. Create a branch from upstream's `develop`, and copy the tool's folder to it. GitHub refuses
   a pull request from `internal` itself, because the two branches share no history.
2. Leave out the tests of features that only this fork has. In the emulator tests, these are
   `agents/external_*_test.py` and their folders in `agents/data/`.
3. Keep this branch as it is, so that the fork keeps its tools if upstream declines.

The branch `internal-ci` is this branch with a GitHub workflow that runs the emulator tests.
To run it on the newest tests, merge `internal` into `internal-ci` and push.

## How this folder is stored

This folder is a separate checkout (a git worktree) of the branch `internal`, inside the main
checkout. The file `.git/info/exclude` hides it from the branches of the accelerator, so
`git add -A` there never picks it up.

Git does not commit or push `.git/info/exclude`, so set it up once in each clone. From the
root of the main checkout:

1. Hide the folder:
   `echo '/internal/' >> "$(git rev-parse --git-path info/exclude)"`
2. Get the branch: `git fetch origin internal`
3. Create the folder: `git worktree add internal internal`
4. Check the rule: `git check-ignore -v internal`. It prints the line of `info/exclude` that
   hides the folder. If it prints nothing, repeat step 1.

- The `/` at the start limits the rule to the folder at the root. Other folders named
  `internal` stay visible.
- All worktrees of a clone share the file, so one line covers them.
- Use `info/exclude` and not `.gitignore`. Git tracks `.gitignore`, so the line would show up
  in a pull request.
- To hide another private file, such as `CLAUDE.local.md`, add its path the same way. The
  rule has no effect on a file that git already tracks.

To work with this folder:

- To save a change to these files, commit it here: `git -C internal commit`, then
  `git -C internal push origin internal`.
- Commit changes to the application in the application's own checkout, not here.
- Name test files `*_test.py`. The accelerator's `make test` stops when it finds a folder of
  `test_*.py` files that it does not know.
