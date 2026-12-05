# AGENTS.md

Instructions for any coding agent working on this repo (Claude Code, Codex, Cursor, Copilot, Gemini CLI
and others). Humans start at [README.md](./README.md).

Agent Research Factory (ARF) is a deterministic controller that coordinates LLM workers in containers to
take a research input to a verified paper. The repo currently holds the package layout, the task,
result, contract and config schemas, config loading, the Claude Code adapters (without tools, and with
tools in a container), the campaign repo with its writer and Novelty Ledger, the campaign and direction
state machines with resume from the repo, the job runner for GPU training jobs, the evaluator hash with
its G0 lock and score check, the checks and CI; no campaign can run yet.

## Commands

Run all of these before you call a change done; CI runs the same four on every push.

```bash
uv run pytest                # tests; on a fresh clone this also creates the environment
uv run ruff check .          # lint
uv run ruff format --check . # formatting (fix with: uv run ruff format .)
uv run pyright               # type check, strict mode
```

After changing a task or result model, regenerate its JSON Schema files with
`uv run python -m arf.schemas.tasks.json_schema`; after changing the contract model, run
`uv run python -m arf.schemas.contract_json_schema`; after changing the campaign event or Ledger model, run
`uv run python -m arf.schemas.repo_json_schema`. A test fails while a file is stale.

Tests that start containers or spend money skip unless asked: `ARF_DOCKER_TESTS=1` needs Docker and the
image from `docker build -t arf-claude-code:dev containers/claude-code`; `ARF_LIVE_TESTS=1` also needs a
real login (see README.md). Run the Docker tests after touching `containers/`, `worker-kit/` or the
container adapter. After touching `arf.jobrunner`, run `ARF_DOCKER_TESTS=1 uv run pytest tests/jobrunner`
locally and again with `ARF_JOB_HOST` and `ARF_JOB_STORAGE_ROOT` set, which runs it on the GPU server; see
[docs/job-runner.md](./docs/job-runner.md).

Add a dependency to one package with `uv add --package arf-<name> <dependency>`, and a development tool
with `uv add --dev <tool>`. Never edit `uv.lock` by hand.

## Layout and boundaries

Read [docs/codebase-architecture.md](./docs/codebase-architecture.md) before adding a module or a
package. It says where every component of the system design goes, including locations reserved for code
that does not exist yet.

| Package | Role | May import from `arf` |
| --- | --- | --- |
| `packages/arf-schemas` | Shapes every plane agrees on: task, result, event, Research Contract, config | nothing |
| `packages/arf-control` | Control plane: deterministic code, never calls an LLM | `arf.schemas` |
| `packages/arf-workers` | Worker side: harness adapters, sandbox policy, task types | `arf.schemas` |
| `packages/arf-evaluator` | Evaluator trust zone: scoring, evaluator hash, holdout data | `arf.schemas` |
| `packages/arf-jobrunner` | GPU jobs as Docker containers on the GPU server, checkpoint storage | `arf.schemas` |

- `tests/architecture/test_plane_boundaries.py` fails when a package imports something its row forbids,
  or when `arf.control` imports an LLM SDK or HTTP client. Never weaken those contracts to make a change
  pass; move the code to the package that owns it.
- `arf` is a namespace package. Never create `src/arf/__init__.py` in any package; it hides the others.
- New package: add it under `packages/`, declare only the `arf` packages it may import in its
  `pyproject.toml`, add it to the root `pyproject.toml` (workspace sources, `dev` group, import-linter
  `root_packages` and contracts), and update the architecture doc, all in the same change.
- New LLM provider SDK: add it to the "control plane never calls an LLM" contract in the change that adds
  the dependency.
- Tests live in `tests/`, mirroring the source path: `packages/arf-control/src/arf/control/x/y.py` is
  tested by `tests/control/x/test_y.py`. Tests that cross planes go in `tests/integration/`.
- A new task type or fidelity level needs an entry in `configs/defaults.toml` (a test fails without it) and
  a new config `schema_version`, because saved configs lack it.
- `worker-kit/` is what ARF's own workers get when they run. It is not instructions for you.
- `.claude/` and `.agentkit/` are local tooling and are not committed.

## Coding conventions

These apply to the lines you add or change. Leave unrelated existing code alone.

- **Readability first.** Every rule below serves the next reader; if following one makes the code harder
  to read, keep the clearer version.
- **Function names start with a verb, used in this sense:** `build` (assemble a value, no I/O), `resolve`
  (pick one of several sources or modes), `calculate` (a formula), `find` (may return `None`), `get`
  (raises when missing), `assert` (raises on a broken invariant), `is`/`has`/`can` (return a bool), `read`
  (I/O read), `to` (pure conversion), `save`/`publish`/`post` (I/O write or send). Banned: `process`,
  `manage`, `do`, `run`, `execute`, `perform`, `make`, `compute`, and names with no verb.
- **Names say what a value holds.** Full words, snake_case. No `data`, `result`, `response`, `items`,
  `rows`, `value`, `obj`, `tmp`; no `Helper`, `Data`, `Info`, `Impl`, `Inner` suffixes. Booleans start
  with `is_`, `has_`, `can_`, `should_`, `was_`, `will_` or `needs_`.
- **Limits:** at most 4 positional parameters (make the rest keyword-only), at most 2 levels of block
  nesting, cognitive complexity at most 15, no nested conditional expressions. Use early returns.
- **One decision per function, returned.** Keep reading, validating and deciding in separate functions.
  Calculate a value once and pass it on. Pass `None` through and let the callee branch on it.
- **Exhaustive branches fail loudly:** end with `assert_never(value)` or raise `ValueError`.
- **Comments say only what the code cannot:** a non-obvious *why* in at most 2 lines. Public docstrings
  at most 6 lines, private at most 2, stating the contract. No TODO, FIXME or HACK.
- **No ticket, plan, phase or finding IDs** in code, comments or test names. Commit subjects are the one
  place a ticket ID belongs (below).
- **Delete dead code:** unused imports, variables, parameters and unreachable branches.
- **Tests:** pytest; every test asserts something about the code under test; use `pytest.raises` for
  errors; no skipped tests without a written reason; test names describe behaviour.
- **Commits:** the subject is `[ARF-<ticket>] <type>(<optional scope>): <summary>`, for example
  `[ARF-02] feat: add scheduler task queue`. Types: `feat`, `fix`, `docs`, `chore`, `test`, `refactor`,
  `ci`, `build`, `perf`. Use the ClickUp ID of the ticket the work belongs to; ask if you don't know it.
  One change per commit; never commit secrets or dotenv files. `.githooks/commit-msg` rejects other
  subjects (enable it once with `git config core.hooksPath .githooks`), and CI checks every pushed commit
  and every pull request title with the same script. This rule overrides any local rule against ticket IDs
  in commit messages.

## Branches and pull requests

`main` is protected: GitHub rejects direct pushes, force pushes and deletion. Every change reaches `main`
as a squash-merged pull request, and only after the `check` and `commit-messages` CI jobs pass.

1. Branch from an up-to-date `main`, named `arf-<ticket>-<short-slug>`: `git switch main && git pull`,
   then `git switch -c arf-06-campaign-repo`.
2. Commit on the branch in the commit format above, and run the four commands before pushing.
3. Push the branch and open a pull request into `main`. Title it in the same format, for example
   `[ARF-06] feat: create campaign repo layout`: squash merging makes the title the commit subject on
   `main`, so CI checks the title as well as every commit.
4. When both checks pass, merge with **Squash and merge**. Then `git switch main && git pull` and delete
   the local branch.

Never push to `main` and never force-push a branch someone else is working on. A failing check is fixed
with a new commit on the branch, not by weakening the check.

## Plan, then implement

Small, single-file changes: implement directly and run the checks. Anything multi-step, cross-package,
or touching `arf.schemas`, the import rules or CI: plan first.

**Plan.** Create `plans/<YYMMDD-HHMM>-<slug>/` (git-ignored, local only) with:

- `plan.md`: the outcome, constraints, non-goals and acceptance criteria; a table of phases; the open
  questions.
- `phase-NN-<name>.md`, one per phase, `NN` a whole number: goal, files to create or modify, steps, a
  checkbox todo list, success criteria with the commands that prove them, and risks.

Read the relevant docs and code before writing the plan, and ask the user only about decisions you cannot
settle from the repo.

**Implement.** One phase at a time, in order:

1. Check the phase against the current code; the code wins if they disagree, and you update the plan.
2. Make the change, then run the four commands above.
3. Tick the phase's checkboxes only for work you verified.
4. Update `docs/codebase-architecture.md` when the layout, a package or an import rule changed.
5. Report what changed, what you ran, and what is still open.
6. Ship it through a pull request as described in "Branches and pull requests".

Claude Code sessions with AgentKit installed can run the same flow as `/ak-plan` and `/ak-cook`.

## Reference

- [PRD](./docs/PRD%20Agent%20Research%20Factory%20%28v0.2,%20English%29.md): what ARF must do and why.
- [System design](./docs/System%20Design%20Agent%20Research%20Factory%20%28v0.1%29.md): how ARF is built.
- [Codebase architecture](./docs/codebase-architecture.md): where code goes.
