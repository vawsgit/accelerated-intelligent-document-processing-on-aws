# Emulator tests

These tests deploy this checkout's templates to AWS's emulator in Docker, run this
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
| Logic inside one function or one `idp_common` module | A unit test beside the code ([testing rules](../.claude/rules/testing.md)) |
| The quality of a model's answers, or the text of a prompt | [Benchmarks](../.claude/skills/run-benchmarks/SKILL.md), because the fake model ignores prompts |
| A function's image or its installed packages | `make images-smoke` |
| Which group may call which API operation | `make api-test-static`, then `make api-test` |
| How a screen looks or reads | [The UX test](../.claude/skills/ux-test/SKILL.md) |
| Lambda memory and timeouts, Blueprint mode, real Textract or Bedrock | The GitLab `integration_tests` deployment |

[docs/testing.md](../docs/testing.md) describes every tier, and lists what a pass here
does not prove.

## Where it goes

Each folder is a theme: one area of the application, named for the outcome its tests
assert.

| Theme | A test belongs here when it asserts |
|---|---|
| [`install`](install/CLAUDE.md) | What the stack holds after a deployment: resources, outputs, the default configuration |
| [`ingest`](ingest/CLAUDE.md) | What happens between an upload and the start of its workflow: events, queues, the workflow limit |
| [`processing`](processing/CLAUDE.md) | What the document workflow does: OCR to summarization, shards, retries, failures |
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
| `agents` | Chat and analytics agents, and external agents the application calls |

A test that crosses themes goes where its last assertion is. For example, an upload through
the browser that checks the result on the screen is `web_ui`. An upload that checks the
result in the output bucket is `processing`.

## How to write one

1. Copy the closest test in the theme, and its data folder.
2. Name both for the behaviour: `test_<scenario>.py` and `data/<scenario>/`. The names
   must match, because the `scenario` fixture finds the data by the file's name.
3. Write the documents as text files: `data/<scenario>/<document>.txt`. The harness makes
   each one a PDF. A line of `---` starts a new page.
4. Write `profile.yaml`: only the classes and the settings this test needs. The harness
   sends every model to the fake.
5. Write `answers.yaml`: the answers of the fake model, by processing step.
6. Assert the mechanism as well as the result. For example, assert the workflow state that
   ran with `scenario.states_entered(key)`.
7. Run it: `make emulator-test ONLY=<theme>/<scenario> KEEP=1`.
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

To make a handler fail once, call `deployment.worker.fail_next(member, message)`. The
member is the function's template and logical ID, for example
`patterns/unified/template.yaml#EvaluationFunction`.

## Run the tests

You need Docker, and the Python environment from `make setup-venv`. The first run builds
the emulator image. The `web_ui` theme also needs Node 26 and a browser, which
`make emulator-test-browser` installs. Without them its tests are reported as not run.

```bash
make emulator-test                                     # everything
make emulator-test ONLY=processing                     # one theme
make emulator-test ONLY=processing/direct_upload       # one scenario
make emulator-test-list                                # what there is to run
make emulator-test ONLY=processing KEEP=1              # leave the stack for the next run
make emulator-test-stop                                # remove a stack KEEP=1 left
```

With `KEEP=1`, a run reuses the deployed stack while the templates and the files they name
are unchanged. Handler code is always read from the checkout, so a change to it needs no
new deployment.

## Read a failure

Every run writes `scratch/emulator-tests/verdict.json`. For a failed test it has:

- `error`: the assertion that failed.
- `workflows`: the states the document entered, and each failed state with its input.
- `functions`: each handler that raised, with its traceback and the end of its log.

`scratch/emulator-tests/logs/` has one log for each function, and `calls.log` lists every
call in order.

If the failure is the emulator's own, do not change the product code. Work around it in
`harness/`, say why in a comment, and add the change to `substitutions`, so that the
verdict lists it.

## Add a theme

Use an existing theme if one fits. If none does:

1. Create `<theme>/` with its first test. Use a reserved name if one fits.
2. Write `<theme>/CLAUDE.md`: what belongs in it, and what goes elsewhere.
3. Add the theme's row to the first table under "Where it goes", and remove its reserved
   row.
4. Add `emulator-tests/<theme>` to `QUARANTINE` in `scripts/run_all_tests.py`, so that
   `make test` leaves it out.
5. Add the same folder to the table "Suites `make test` does not run" in
   `docs/testing.md`.
6. Run `python3 -m pytest scripts/tests/test_emulator_tests_layout.py
   scripts/tests/test_testing_doc.py`.

## Layout

```text
emulator-tests/
  CLAUDE.md                this file
  conftest.py              the options and fixtures every theme shares
  pytest.ini
  requirements-browser.txt what the web_ui theme needs besides the project's packages
  harness/                 support code, with no tests in it
  <theme>/
    CLAUDE.md
    conftest.py            fixtures only this theme needs (optional)
    test_<scenario>.py
    data/<scenario>/       profile.yaml, answers.yaml, <document>.txt (optional)
```

`scripts/tests/test_emulator_tests_layout.py` checks this layout, and
`scripts/tests/test_emulator_harness.py` tests the harness. Both run without Docker, in
both CIs.
