# Emulator tests

These tests deploy a checkout's templates to AWS's emulator in Docker, run that
checkout's Lambda handlers, and check what comes out. They need no AWS account and no
credentials. A scripted fake answers every model call.

Read this file before you add or change a test here. It says when a change needs one of
these tests, where the test goes, and how to write it. Each theme folder has its own
`CLAUDE.md` that says what belongs in it.

## When to write one

Write an emulator test when the behaviour depends on two or more services or functions
working together:

- An event starts something: an upload, a queue message, a schedule or a table stream.
- The workflow takes a branch, retries, catches an error or runs a Map.
- One step writes a value that another step reads.
- A template connects resources: a mapping, a permission, an environment variable or an
  output.
- A bug passed every unit test because each part was right and the connection was wrong.

Otherwise use the tier that answers the question sooner or better:

| The change is about | Use |
|---|---|
| Logic inside one function or one `idp_common` module | A unit test beside the code ([testing rules](../../../.claude/rules/testing.md)) |
| The quality of a model's answers, or the text of a prompt | [Benchmarks](../../../.claude/skills/run-benchmarks/SKILL.md), because the fake model ignores prompts |
| A function's image or its installed packages | `make images-smoke` |
| Which group may call which API operation | `make api-test-static`, then `make api-test` |
| How a screen looks or reads | [The UX test](../../../.claude/skills/ux-test/SKILL.md) |
| Lambda memory and timeouts, Blueprint mode, real Textract or Bedrock | The GitLab `integration_tests` deployment |

[docs/testing.md](../../../docs/testing.md) describes the other tiers.

## Where it goes

Each folder is a theme: one area of the application, named for the outcome its tests
assert.

| Theme | A test belongs here when it asserts |
|---|---|
| [`install`](install/CLAUDE.md) | What the stack holds after a deployment: resources, outputs, the default configuration |
| [`ingest`](ingest/CLAUDE.md) | What happens between an upload and the start of its workflow: events, queues, the workflow limit |
| [`processing`](processing/CLAUDE.md) | What the document workflow does: OCR to summarization, shards, retries, failures |
| [`agents`](agents/CLAUDE.md) | What passes between the application and an agent: chat and analytics agents, and external agents the application calls |
| [`access`](access/CLAUDE.md) | Who gets in: sign-in, sessions, the REST API's answers to them |
| [`cli`](cli/CLAUDE.md) | What an `idp-cli` command does to a running stack |
| [`web_ui`](web_ui/CLAUDE.md) | What a user sees and does in the browser |

These names are reserved for areas that have no test yet. Create the folder with its first
test.

| Reserved theme | For |
|---|---|
| `configuration` | Profiles, revisions and activation |
| `review` | Review holds, review queues, and what runs again after a review |
| `evaluation` | Baselines, test sets, Test Studio runs and reporting data |
| `discovery` | Finding document classes from sample documents |
| `workflows` | Case workflows, their triggers and their decisions |

A test that crosses themes goes where its last assertion is. For example, an upload through
the browser that checks the result on the screen is `web_ui`. An upload that checks the
result in the output bucket is `processing`.

## How to write one

1. Copy the closest test in the theme, and its data folder.
2. Name both for the behaviour: `<scenario>_test.py` and `data/<scenario>/`. The names
   must match, because the `scenario` fixture finds the data by the file's name.
3. Write the documents as text files: `data/<scenario>/<document>.txt`. The harness makes
   each one a PDF. A line of `---` starts a new page.
4. Write `profile.yaml`: only the classes and the settings this test needs. The harness
   sends every model to the fake.
5. Write `answers.yaml`: the answers of the fake model, by processing step.
6. Assert the mechanism as well as the result. For example, assert the workflow state that
   ran with `scenario.states_entered(key)`.
7. Run it with `ONLY=<theme>/<scenario> KEEP=1`, as below.
8. Break the application code that the test covers, and run it again. If the test still
   passes, change the test. Then restore the code.

Keep each test independent. Every test shares one deployed stack, so a test that changes a
setting must put it back, and must look up documents by the key `scenario.upload` returns.

### The answer file

```yaml
Extraction:                      # the step, as the pipeline names it
  - document: Harbor Supplies    # text that is in the document
    answer: {supplier: Harbor Supplies, total_due: 125.5}
```

The first entry whose `document` text is in the request answers it, so an edited prompt
changes nothing. If no entry matches, the test fails and names the step and the file that
holds the request.

### What the fixtures give you

| Fixture | Use it for |
|---|---|
| `scenario` | The profile, uploads, waiting for a status, results and workflow history (`harness/scenario.py`) |
| `deployment` | AWS clients for the emulator, the stack's outputs, and the worker that runs the handlers (`harness/scenario.py`) |

To make a handler fail once, call `deployment.worker.fail_next(member, message, error)`. The
member is the function's template and logical ID, for example
`patterns/unified/template.yaml#EvaluationFunction`. `error` is the error's class name, which
the workflow's retries match. It is `RuntimeError` when left out.

A setting whose value is known only when the test runs goes to
`scenario.install_profile(settings)`, by dotted path. The rest belong in `profile.yaml`.

## Run the tests

You need Docker. Run `emulator-setup` once: it creates the Python environment and installs
a browser, both inside `internal/emulator/`. The first test run also builds the emulator's
image. The `web_ui` theme needs Node 26, on the path or installed with nvm. Without it
those tests are reported as not run.

Run these from the root of the checkout to test. From a worktree, give the full path to
`internal/emulator/Makefile`.

```bash
make -f internal/emulator/Makefile emulator-setup                               # once
make -f internal/emulator/Makefile emulator-test                                # everything
make -f internal/emulator/Makefile emulator-test ONLY=processing                # one theme
make -f internal/emulator/Makefile emulator-test ONLY=processing/direct_upload  # one scenario
make -f internal/emulator/Makefile emulator-test ONLY=processing KEEP=1         # keep the stack
make -f internal/emulator/Makefile emulator-test-list                           # what there is to run
make -f internal/emulator/Makefile emulator-test-stop                           # remove a kept stack
```

A full run takes about four to six minutes. With `KEEP=1`, a run reuses the deployed stack
while the templates and the files they name are unchanged, which saves about 80 seconds.
Handler code is always read from the checkout, so a change to it needs no new deployment.

## Read a failure

Every run writes `scratch/emulator-tests/verdict.json` in the checkout it tested. For a
failed test it has:

- `error`: the assertion that failed.
- `workflows`: the states the document entered, and each failed state with its input.
- `functions`: each handler that raised, with its traceback and the end of its log.

`scratch/emulator-tests/logs/` has one log for each function, and `calls.log` lists every
call in order.

A run also writes `test-reports/emulator-tests.xml` in that checkout, for a CI system or
another tool that reads JUnit XML. It has each test's result, duration and error, and lists
a test that was not run as skipped. Only the verdict has `workflows` and `functions`.

If the failure is the emulator's own, do not change the product code. Work around it in
`harness/`, say why in a comment, and add the change to `substitutions`, so that the
verdict lists it.

## What a pass does not prove

| Not proved | What covers it |
|---|---|
| A function's image, the packages in it, and its delivery to the stack. The emulator runs no image functions, so a small function there passes each event to the real handler on this machine | `make images-smoke`, and the GitLab `integration_tests` deployment |
| Permissions. The emulator checks each role's grants, but not every condition, and its rules are not AWS's own | `integration_tests` |
| A function's memory, timeout and cold start | `integration_tests` |
| The quality of a model's answers, and the text of a prompt | Benchmarks |
| Textract on scans and dense pages | Benchmarks, and `integration_tests` |
| Blueprint mode, the document knowledge base and the sample datasets | `integration_tests` |
| The decision engine of case workflows, which is Java | `make dmn-engine-test` |
| Chat replies, which stream from a function URL | The UX test |
| The buckets' cross-origin rules, and the limits in the signed upload form | The UX test |
| An upgrade from an earlier release | The upgrade test |

The verdict lists everything a run changed or replaced, under `substitutions`.

## Add a theme

Use an existing theme if one fits. If none does:

1. Create `<theme>/` with its first test. Use a reserved name if one fits.
2. Write `<theme>/CLAUDE.md`: what belongs in it, and what goes elsewhere.
3. Add the theme's row to the first table under "Where it goes", and remove its reserved
   row.
4. Run `make -f internal/emulator/Makefile emulator-check`.

## Layout

```text
internal/emulator/
  Makefile                 the targets above
  checks/                  tests of the harness and of this layout, without Docker
  tests/
    CLAUDE.md              this file
    conftest.py            the options and fixtures every theme shares
    pytest.ini
    requirements-browser.txt
    harness/               support code, with no tests in it
    <theme>/
      CLAUDE.md
      conftest.py          fixtures only this theme needs (optional)
      <scenario>_test.py
      data/<scenario>/     profile.yaml, answers.yaml, <document>.txt (optional)
```

Run `make -f internal/emulator/Makefile emulator-check` after a change to the harness or the folders.
