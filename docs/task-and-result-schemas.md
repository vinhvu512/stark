# Task and result schemas

The control plane sends a task and gets back a result; nothing else crosses to the workers (system design
§2, §3.2). This document is for people who write worker skills and for developers. The exact shapes are
the models in `packages/arf-schemas/src/arf/schemas/tasks/`; this page says what they mean.

## What a task holds

| Field | Meaning |
| --- | --- |
| `task_id`, `task_type` | Which task this is, and what kind of work |
| `campaign_id`, `direction_id`, `fidelity_level` | Where it belongs. The last two are null when they don't apply |
| `role` | Who runs it; the sandbox grants permissions per role. Each task type has exactly one |
| `input_files` | The only campaign repo files the worker may read; includes every file `input` names. For a holdout review, exactly the paper and the rubric. An audit also reads everything at its `frozen_commit` |
| `limits` | Wall time, money, turns, tokens and allowed tools. `max_tokens` leaves out input read from a cache. An empty tool list means no tools |
| `routing` | Harness, model tier and effort, filled by the Resource Router. With harness `none`, the other two are null; only tuning and scripted audits may use it |
| `model_choice` | The model the Resource Router picked for the tier, and its family. Null exactly when the harness is `none`; the JSON Schema cannot say so, `to_task` checks it |
| `input` | What this task type needs (below) |

## What a result holds

| Field | Meaning |
| --- | --- |
| `task_id`, `task_type` | Must equal the task's |
| `status` | `success`, `error`, `schema_mismatch` or `timeout` |
| `failure_reason` | Required on failure, null on success |
| `failure_kind` | Required on failure, null on success: why it failed, so the scheduler can tell waiting from retrying from fixing (below) |
| `files` | Files to write to the campaign repo: `repo_path`, `workspace_path`, `sha256`. `workspace_path` is relative to the session's `workspace/` folder; the Claude Code adapters use `files/<repo_path>` |
| `measurements` | Scores of runs: run, metric, score, seed, fidelity level, evaluator hash. Only from search steps, tuning and audits |
| `evidence` | Runs, files, figures, tables and citations that back the result |
| `cost` | Tokens, money and GPU-hours really spent. `input_tokens` leaves out `cached_input_tokens`, which were read from a cache and cost far less. `usd` is at list price, so on a subscription it is not a bill. `usd` is -1 when a failed task never reported it (its session was killed or crashed): never add that to a total, and take the token counts beside it as a minimum |
| `actual_model` | The harness and model that really answered, as the worker side reports it. Required on success unless the task uses no LLM; on success it must equal the task's harness and `model_choice.model`, since there is no fallback |
| `output` | What this task type returns (below). Required on success, null on failure |

### Failure kinds

| Kind | Meaning | Spent |
| --- | --- | --- |
| `refused` | The adapter cannot answer this task: wrong harness, a tool or task type it does not run, an unreadable input | nothing |
| `not_started` | Something needed was missing: Docker, the image, a free session slot, a writable session folder | nothing |
| `auth_failed` | The sign-in was refused, before or during the session | maybe |
| `rate_limited` | The provider kept refusing for rate or usage limits until the deadline | maybe |
| `limit_reached` | A task limit stopped the session: wall time, money, turns, memory or output size | yes |
| `wrong_shape` | The session ended without an answer of the task type's shape | yes |
| `unsafe_output` | The output held the session's credential, and was deleted; or it held something that cannot become a file (a link, a device, too many files), or a file outside the role's folder (`contract/`, `frontier/`, `paper/`) | yes |
| `session_failed` | The session crashed or its stream cannot be believed | yes |

## Task types

| Task type | Input | Output |
| --- | --- | --- |
| `intake` | Answers to the one round of questions | Underlying problem, hidden assumptions, questions, contract draft path (TOML, see [configuration](./config.md)), estimate |
| `frontier_scan` | Topic, start date, paper limit | Papers, open assumptions, summary path |
| `idea_generation` | Operators, archive cells, idea limit | Idea bundles |
| `refutation_scan` | Idea and its delta statement | `refuted` or `not_refuted`, prior work |
| `tournament` | Two ideas, target level, venue | Winner and why |
| `resource_estimation` | What to estimate, probe runs | Estimate per fidelity level, basis, assumptions, cheaper alternatives |
| `search_step` | Step kind, parent version, main metric, mechanism metric | New version, code path, what changed, why its run crashed (null if it finished) |
| `hyperparameter_tuning` | Version, search space, trial budget, metric and whether to maximize it, optimizer | Best parameters, run and score, trials used |
| `kill_review` | Why the direction is under review | `kill` or `keep`, reason, evidence |
| `contribution_scoring` | Idea, claimed level, ablation and baseline runs | Level on real results, with evidence |
| `writing` | Sections, revision round, claim list path | Sections with their paths, claims with evidence |
| `internal_review` | Compiled paper, rubric, score scale, criteria, revision round | Scores and comments |
| `holdout_review` | Compiled paper, rubric, score scale, criteria | Scores and rationale |
| `audit` | Frozen commit, checks to run | Pass or fail, checks that ran, findings with evidence and what a blocking one needs: `rewrite`, `rerun` or `unfixable` |

Contribution levels run from L0 to L5. Targets are L1 to L4, but a score may be any level.

## Files

Both folders are under `packages/arf-schemas/src/arf/schemas/tasks/` and ship in the package:

- `generated/<task_type>/task.schema.json` and `result.schema.json`: JSON Schema (draft 2020-12). Never
  edit these by hand; a test fails when they do not match the models.
- `samples/<task_type>/task.json` and `result.json`: one valid example of each. The examples follow one
  fictional campaign.

One name per task type: Python modules and JSON folders use the value (`kill_review`), skill folders its
kebab-case form (`kill-review`). A new task type also needs an entry in `configs/defaults.toml`
and a new config `schema_version`.

## Checking a payload

```python
from arf.schemas.tasks.validation import to_result, to_task

task = to_task(task_json)
task_result = to_result(result_json, task=task)  # raises SchemaViolation; see .errors
```

Use the model `to_result` returns and never re-read the raw JSON: when a key repeats, the last one wins.

Without `arf`, any JSON Schema validator can check a payload against the generated file. That catches
missing and unknown fields, wrong types, unsafe paths or ones over 1,024 characters, the wrong `role` and
scores from a role that runs nothing. **`to_result` rejects more**:

- A success has an `output` and no `failure_reason`; a failure is the other way round.
- The ids and task type equal the task's. `actual_model` is present exactly when the task needs a model
  (a failure may leave it out), and on success it names the task's harness and model; a failure keeps
  whichever model answered.
- Every file that an intake, frontier scan or writing output names is in `files`. A search step's
  `code_path` is in `files` or is a folder with files in it. No path repeats or is both file and
  folder, also when only case or Unicode spelling differs, and no folder is spelled two ways.
- Ids, names and choices in a list do not repeat, and a list of papers names each paper once; evidence may
  cite one run or paper more than once. A run has one seed, one fidelity level, and one score per
  metric and evaluator hash.
- Measurements of a search step or tuning task are at the task's fidelity level.
- Intake asks nothing once the user has answered. A scan lists each paper once, up to its paper limit, and
  idea generation stays within its idea limit; paper years are not compared with `published_after`.
  Ideas use the operators and archive cells the task asked for.
- A `refuted` verdict cites prior work. The tournament winner is one of the two ideas.
- A `measured` estimate has probe runs. A search step keeps the parent the task named.
- A search step's version is not its own parent. Unless its run crashed it has a score for the main metric,
  and for the mechanism metric when the task names it. A crashed version is a `success` with a
  `crash_reason`, so its code is kept and a `fix` step can build on it.
- Tuning stays within its trial budget and returns the parameters it searched. Its best score is
  what the best run measured for the task's metric, and no run with the same evaluator hash did better.
- A review scores every criterion the task named, within the task's scale.
- A rating of L3 or above has an isolated mechanism, a gain kept after tuning and a confirmed holdout.
- Writing returns exactly the sections requested.
- An audit ran exactly the checks requested, and fails exactly when a finding is blocking. Only blocking
  findings have a remedy; with several, the worst decides. `rerun_numbers` needs a measurement or a
  blocking finding.

`to_task` has similar rules for tasks: the direction and fidelity level a type needs, model settings that
fit the harness, an LLM for the types that need one and none for tuning, and search ranges the optimizer can
use. Some JSON Schema validators also accept a date that does not exist, `NaN`, `Infinity`, or `1.0` for a
whole number; the check rejects them.

The check covers shape, not truth. The repo writer ([campaign-repo.md](./campaign-repo.md)) checks that a
file exists, matches its hash and is not a link; that git accepts its name and the file system its length;
that neither its name nor a folder differs only in case or Unicode spelling from the repo's; and that the task
type may write there, since the schema lets any role propose any path. Nothing checks yet that runs are real,
or compares tuned values with the search range.

A failed result may carry `measurements`, but a failed result that proposes `files` is rejected whole.

## Where a result is stored

The repo writer stores a `success`, `error` or `timeout` result as `tasks/<task_id>/task.json` and
`result.json` (plus, on success, its files) with a `result_accepted` event, all in one commit. A
`schema_mismatch` result leaves only a `result_rejected` event. Its raw answer stays out of the repo: for
that status alone, the Claude Code adapters write `raw_output.json` (the final event's `structured_output`
and `answer_text`) to the session folder, and the writer copies it to the campaign's quarantine folder.

Each attempt is a new task with a new `task_id`: a task has at most one result, and a second, different one
is refused. Details in [campaign-repo.md](./campaign-repo.md#where-a-result-goes).

## Session events

`arf.schemas.events` defines what a session writes to `events.jsonl` in its session folder, one JSON object
per line, beside `transcript.jsonl`. Every event names its task, campaign, direction and sign-in mode
(`subscription`, `gateway` or `host_login`).

- `tool_call`: one per tool call, in transcript order. `outcome` is `succeeded`, `failed` or
  `unfinished` (no result came back). The input and output appear only as SHA-256 hashes of canonical JSON;
  `is_in_transcript` and `is_recorded` say whether the stream and the tool hook each saw the call.
- `llm_call`: one per session, with the requested routing, the model that answered and the cost.

## Adding a task type

1. Add the value to `TaskType` in `tasks/task.py`, and its role to `Role` if it needs a new one.
2. Add `tasks/task_types/<task_type>.py` with its input, output, task and result.
3. Add both models to the unions and to `MODELS_BY_TASK_TYPE` in `tasks/catalog.py`.
4. Add a case to `_find_content_mismatches` in `tasks/validation.py`: a `find_<task_type>_mismatches`
   function in the module when a rule compares the input with the output, else the list of types without one.
5. Write `samples/<task_type>/task.json` and `result.json`, and the tests.
6. Run `uv run python -m arf.schemas.tasks.json_schema`.

The tests fail while the models, samples, generated files or that case are missing.
