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
| `input_files` | The only campaign repo files the worker may read; includes every file `input` names |
| `limits` | Wall time, money, turns, tokens and allowed tools. An empty tool list means no tools |
| `routing` | Harness, model tier and effort, filled by the Resource Router. With harness `none`, the other two are null |
| `input` | What this task type needs (below) |

## What a result holds

| Field | Meaning |
| --- | --- |
| `task_id`, `task_type` | Must equal the task's |
| `status` | `success`, `error`, `schema_mismatch` or `timeout` |
| `failure_reason` | Required on failure, null on success |
| `files` | Files to write to the campaign repo: `repo_path`, `workspace_path`, `sha256` |
| `measurements` | Scores of runs: run, metric, score, seed, fidelity level, evaluator hash |
| `evidence` | Runs, files, figures, tables and citations that back the result |
| `cost` | Tokens, money and GPU-hours really spent |
| `actual_model` | The harness and model that really answered. Required on success unless the task uses no LLM. It may differ from the routing, to expose fallbacks |
| `output` | What this task type returns (below). Required on success, null on failure |

## Task types

| Task type | Input | Output |
| --- | --- | --- |
| `intake` | Answers to the one round of questions | Underlying problem, hidden assumptions, questions, contract draft path, estimate |
| `frontier_scan` | Topic, start date, paper limit | Papers, open assumptions, summary path |
| `idea_generation` | Operators, archive cells, idea limit | Idea bundles |
| `refutation_scan` | Idea and its delta statement | `refuted` or `not_refuted`, prior work |
| `tournament` | Two ideas, target level, venue | Winner and why |
| `resource_estimation` | What to estimate, probe runs | Estimate per fidelity level, basis, assumptions, cheaper alternatives |
| `search_step` | Step kind, parent version, mechanism metric | New version, code path, what changed |
| `hyperparameter_tuning` | Version, search space, trial budget, metric, optimizer | Best parameters and score, trials used |
| `kill_review` | Why the direction is under review | `kill` or `keep`, reason, evidence |
| `contribution_scoring` | Idea, claimed level, ablation and baseline runs | Level on real results, with evidence |
| `writing` | Sections, revision round, claim list path | Section paths, claims with evidence |
| `internal_review` | Paper, rubric, revision round | Scores and comments |
| `holdout_review` | Paper, rubric | Scores and rationale |
| `audit` | Frozen commit, checks to run | Pass or fail, checks that ran, findings with evidence |

Contribution levels run from L0 to L5. Targets are L1 to L4, but a score may be any level.

## Files

Both folders are under `packages/arf-schemas/src/arf/schemas/tasks/` and ship in the package:

- `generated/<task_type>/task.schema.json` and `result.schema.json`: JSON Schema (draft 2020-12). Never
  edit these by hand; a test fails when they do not match the models.
- `samples/<task_type>/task.json` and `result.json`: one valid example of each. The examples follow one
  fictional campaign.

One name per task type: Python modules and JSON folders use the value (`kill_review`), skill folders its
kebab-case form (`kill-review`).

## Checking a payload

```python
from arf.schemas.tasks.validation import to_result, to_task

task = to_task(task_json)
task_result = to_result(result_json, task=task)  # raises SchemaViolation; see .errors
```

Use the model `to_result` returns and never re-read the raw JSON: when a key repeats, the last one wins.

Without `arf`, any JSON Schema validator can check a payload against the generated file. That catches
missing and unknown fields, wrong types, unsafe paths and the wrong `role`. **`to_result` rejects more**:

- A success has an `output` and no `failure_reason`; a failure is the other way round.
- The ids and task type equal the task's. `actual_model` is present exactly when the task needs a model
  (a failure may leave it out).
- Every file that an intake, frontier scan or writing output names is in `files`. A search step's
  `code_path` is in `files` or is a folder with files in it. No path repeats or is both file and folder.
- Ids and names in a list do not repeat, and a run has one score per metric.
- Measurements of a search step or tuning task are at the task's fidelity level.
- Intake asks nothing once the user has answered; scans and idea generation stay within their limits.
  Ideas use the operators and archive cells the task asked for.
- A `refuted` verdict cites prior work. The tournament winner is one of the two ideas.
- A `measured` estimate has probe runs. A search step keeps the parent the task named.
- Tuning stays within its trial budget and returns the parameters it searched.
- Review scores are within the scale.
- An audit ran exactly the checks requested, and fails exactly when a finding is blocking.

`to_task` has similar rules for tasks: the direction and fidelity level a type needs, model settings that
fit the harness, no LLM for tuning, and usable search ranges. Some JSON Schema validators also accept a
date that does not exist, `NaN`, `Infinity`, or `1.0` for a whole number; the check rejects them.

The check covers shape, not truth. The repo writer still has to check:

- that a file exists, matches its hash, and is not a symlink out of the workspace;
- that git accepts the name (such as `git~1`) and the file system its length;
- that the role may write there; the schema lets any role propose any path;
- that runs are real. Tuned values are not compared with the search range either.

A failed result may carry `files` and `measurements`; whether they are kept is the control plane's choice.

## Adding a task type

1. Add the value to `TaskType` in `tasks/task.py`, and its role to `Role` if it needs a new one.
2. Add `tasks/task_types/<task_type>.py` with its input, output, task and result.
3. Add both models to the unions and to `MODELS_BY_TASK_TYPE` in `tasks/catalog.py`.
4. If a rule compares the input with the output, add a `find_<task_type>_mismatches` function to the
   module and a case to `_find_content_mismatches` in `tasks/validation.py`.
5. Write `samples/<task_type>/task.json` and `result.json`, and the tests.
6. Run `uv run python -m arf.schemas.tasks.json_schema`.

The tests fail while the models, samples or generated files are missing.
