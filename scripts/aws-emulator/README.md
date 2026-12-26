# Emulator tests

An optional tool that checks, on your own machine and with no AWS account, that this
checkout's templates, workflow and Lambda handlers work together. It deploys the templates to
[AWS's emulator](https://github.com/aws/aws-emulator) in Docker, puts documents through the
real workflow, and checks what comes out. A scripted fake answers every model call, so the
same code gives the same result.

**Nobody has to use it.** No CI job and no gate runs these tests, and no change is required to
update them. If a test fails because the accelerator changed on purpose, the test is out of
date. Update it if you use the tool, or leave it.

## When it helps

It can help after a change to how two or more parts work together. Unit tests check each part
alone, so they can all pass while the connection is broken.

| Changed | Example |
|---|---|
| An event or its rule | The rule that starts processing when a file is uploaded |
| A queue or its handler | The limit on workflows that run at once |
| A workflow state | A new step, a branch, a retry or a caught error |
| A connection in a template | An environment variable, an IAM grant, or an output that another stack reads |
| A value that one step writes and another reads | A field of the document, or a key in a bucket |

It adds nothing for a change inside one function that its unit tests cover.

## What a pass does not prove

The emulator does not run container-image functions, and every function here is one except the
image bootstrap. A small forwarder stands in for each image and passes the event to the real
handler, which runs as ordinary Python on your machine. A pass therefore proves nothing about:

| Not proved | What covers it |
|---|---|
| A function's image, the packages in it, and its delivery to the stack | `make images-smoke`, and the [integration suite](../../docs/testing.md#5-integration-smoke-suite-ci-only) |
| Permissions in AWS. The emulator checks each role's grants, but the tests remove a few conditions that it cannot evaluate | The integration suite |
| A function's memory, timeout and cold start | The integration suite |
| The quality of a model's answers, the text of a prompt, or Textract on scans | [Benchmarks](../../docs/testing.md#7-benchmarks) |
| Blueprint mode, the document knowledge base and the sample datasets | The integration suite |
| The decision engine of case workflows, which is Java | `make dmn-engine-test` |
| An upgrade from an earlier release | The [upgrade tests](../../docs/testing.md#6-live-stack-tiers-manual-plus-the-weekly-probe-schedule) |
| The web UI, chat replies and the buckets' cross-origin rules | The [UX review](../../docs/testing.md#the-ux-review-and-recording-it) |

## Run it

You need Docker with at least 6 GB of memory, [uv](https://docs.astral.sh/uv/), `make` and a
POSIX shell. On Windows, use WSL. Run every command from the root of the checkout.

1. Install the test environment once: `make -f scripts/aws-emulator/Makefile emulator-setup`.
2. Run one theme: `make -f scripts/aws-emulator/Makefile emulator-test ONLY=processing`.
3. Optional: Run every test: `make -f scripts/aws-emulator/Makefile emulator-test`.

| Target | What it does |
|---|---|
| `emulator-setup` | Creates a Python environment inside this folder. Run it again when the dependencies in `lib/` change |
| `emulator-test` | Deploys the checkout to the emulator and runs the tests |
| `emulator-test-list` | Lists the themes and their scenarios. Needs no Docker |
| `emulator-test-stop` | Removes the emulator that `KEEP=1` left running |
| `emulator-check` | Checks the tool's own support code. Needs no Docker |

`emulator-test` takes two options:

- `ONLY=<name>` runs one theme (`ONLY=processing`), one scenario (`ONLY=direct_upload`), or
  both named (`ONLY=processing/direct_upload`).
- `KEEP=1` leaves the stack running and uses the one an earlier run left. A changed handler
  needs no new deployment, so the next run is much shorter. A changed template is deployed
  again.

One run at a time uses the emulator on a machine. A second run, from any checkout, waits for
the first.

## What the tests cover

Each folder in `tests/` is a theme. Each `<scenario>_test.py` in it is a scenario.

| Theme | Its tests check |
|---|---|
| `install` | What the stack holds after a deployment: resources, outputs, the default configuration |
| `ingest` | What happens between an upload and the start of its workflow: events, queues, the workflow limit |
| `processing` | What the document workflow does: OCR to summarization, shards, failures |
| `access` | Sign-in, and what the REST API answers with and without a session |
| `cli` | What an `idp-cli` command does to a running stack |

## Read a failure

1. Open `scratch/emulator-tests/verdict.json`, and find the test whose `result` is `failed`.
2. Read `error`. It is the assertion, or the reason that the stack did not deploy.
3. Read `failures` in `workflows`. It names the workflow state that failed, its input and its
   error. If `workflows` is empty, no workflow started, so look at the upload event and the
   queue.
4. Read `functions`. It has each handler that raised, with its traceback and the end of its
   log.
5. If you need the order of events, read `scratch/emulator-tests/logs/calls.log`.

Then decide which part is wrong:

- **The code is wrong.** Fix the code.
- **The test is out of date.** The behaviour changed on purpose, and the test expects the old
  one.
- **The emulator is at fault.** Leave the product code alone. Work around the fault in
  `tests/harness/`, say why in a comment, and add the change to the run's `substitutions`.
  `_work_around` in `tests/harness/templates.py` has examples.

| What you see | Cause |
|---|---|
| `the scenario … has no answer for the step …` | The pipeline asked the fake model something that `answers.yaml` does not cover. The message names the file that holds the request |
| `calls to hosts other than the emulator` | A client ignores the endpoint in its environment. The call was refused, so nothing left your machine |
| `AccessDenied` in a traceback | The function's role in the template lacks a grant. The handler runs with that role's own session |
| `told to fail, and nothing called` | The test queued a failure with `fail_next`, and the document never reached that function |
| `test_every_resource_can_be_read_back` names a type | A template has a type that the tests cannot read. Add a reader to `READERS` in `tests/harness/resources.py`, or add the type to `NOT_READ` with the reason |
| `the stack was still CREATE_IN_PROGRESS` | The emulator stopped making progress. Restart Docker, then run the tests again |

## Add a test

1. Copy the closest test in the theme, and its folder in `data/`.
2. Name both for the behaviour: `<scenario>_test.py` and `data/<scenario>/`. The names must
   match, because the `scenario` fixture finds the data by the test file's name.
3. Write each document as text, in `data/<scenario>/<document>.txt`. The tests make it a PDF.
4. Write `profile.yaml` with only the document classes and settings that the test needs.
5. Write `answers.yaml` with the fake model's answer for each step.
6. Write the test. This one is complete:

   ```python
   def test_direct_upload(scenario):
       profile = scenario.install_profile()
       key = scenario.upload("invoice", profile)

       scenario.wait(key)

       assert scenario.results(key) == [
           {"supplier": "Harbor Supplies", "invoice_number": "HS-1042", "total_due": 125.5}
       ]
   ```

7. Break the application code that the test covers, and see the test fail. Then restore the
   code.

Name test files `*_test.py`. `make test` stops when it finds a folder of `test_*.py` files
that it does not know.

All tests of a run share one stack. Find a document by the key that `scenario.upload`
returns, and put back any setting that the test changes.

### The document

- A line of `---` starts a new page.
- The letters `C`, `G`, `Q` and `ff` are refused, because the emulator's Textract mistakes
  them for others.

### The answers

```yaml
Extraction:                      # the step, as the pipeline names it
  - document: Harbor Supplies    # text that is in the request
    answer: {supplier: Harbor Supplies, total_due: 125.5}
```

The first entry whose `document` is in the request answers it, so put the most specific one
first. Match on a line of the document, not on the prompt. Without `document`, an entry
answers every request of its step.

With one class and one page, the pipeline does not ask the model for the class. Add a second
class to get that call.

### What a test can call

| Call | What it does |
|---|---|
| `scenario.install_profile(settings=None)` | Saves `profile.yaml` to the stack and returns its name. `settings` adds values by dotted path |
| `scenario.upload(document, profile=None)` | Uploads `<document>.txt` as a PDF and returns its key |
| `scenario.wait(key, *statuses)` | Waits for one of the statuses, `COMPLETED` when none is given |
| `scenario.results(key)` | The extracted values of each section, in order |
| `scenario.states_entered(key)` | The workflow states that the document reached, in order. Assert these when the test is about a state |
| `scenario.model.steps()` | The step of each call to the fake model, in order |
| `scenario.deployment.client(service)` | A boto3 client for the emulator |
| `scenario.deployment.worker.fail_next(member, message, error="RuntimeError")` | Makes the next call to a function fail. `member` is its template and logical ID, such as `patterns/unified/template.yaml#EvaluationFunction`. `error` is the class name that a workflow's `Retry` and `Catch` match |

## How it works

1. A test uploads a PDF to the input bucket in the emulator. The emulator's EventBridge, SQS
   and Step Functions take it from there, with this checkout's rules and workflow definition.
2. Each function in the emulator is a forwarder. It leaves the event in a bucket and a message
   in a queue.
3. The worker, a part of the test process on your machine, runs the real handler in a process
   of its own. The handler has the deployed function's environment variables and its role's
   credentials.
4. The forwarder returns the handler's answer, or raises its error under its own name, so that
   the workflow's `Retry` and `Catch` work.

**Model calls** go through the accelerator's own [Lambda hook](../../docs/lambda-hook-inference.md)
to a function that reads `answers.yaml`.

**Nothing reaches AWS.** Each client gets the emulator's address, no credentials of yours, and
a proxy that refuses every other host. A test fails when something called one, even if the
handler hid the error.

**The templates are changed where the emulator needs it.** `substitutions` in the verdict
lists every change of a run. The main ones, apart from the function images:

| Changed | Why |
|---|---|
| A few conditions in IAM policies are removed | The emulator has no value for their keys, and would refuse every call |
| Tables have no item expiry and no point-in-time recovery | Each adds a wait that would push the deployment past the emulator's time limit |
| The workflow waits one second before its first state | Without a wait, the emulator runs the whole workflow inside the call that starts it |
| The conditions of a very large template are resolved first | The emulator reads a limited number of nodes |
| The sample datasets and the knowledge base are off | They need downloads from outside, or a managed model |
| The web UI is one placeholder page | No test opens it |

**The emulator's version is pinned** in `tests/harness/emulator.py`, with a checksum for each
processor type, so a new release of it cannot change a result.
