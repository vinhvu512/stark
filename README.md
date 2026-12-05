# Agent Research Factory

Agent Research Factory (ARF) takes a research input, from a broad topic to a rejected paper, and runs on
its own until it produces a paper with a full verification record for the venue tier the user picks. A
deterministic controller coordinates LLM workers running in containers, and every number in the paper
traces back to a run.

**Status:** the repo holds the package layout, the task, result, contract and config schemas, config
loading, the Claude Code adapters (tasks without tools, and tasks with tools in a container), lint, type
check, tests and CI. No campaign can run yet.

## Prerequisites

- git
- [uv](https://docs.astral.sh/uv/). It installs the right Python version itself.

## Run it locally

Run the tests. On a fresh clone this one command creates the environment and installs every package:

```bash
uv run pytest
```

The other checks CI runs on every push:

```bash
uv run ruff check .          # lint
uv run ruff format --check . # formatting
uv run pyright               # type check, strict mode
```

`uv run ruff format .` fixes formatting.

Tests that start real containers or spend money skip by default. With Docker running and the worker image
built (`docker build -t arf-claude-code:dev containers/claude-code`):

```bash
ARF_DOCKER_TESTS=1 uv run pytest tests/workers   # real containers, a stand-in model API, no login
ARF_LIVE_TESTS=1 uv run pytest tests/workers     # a real Claude login; uses your subscription
```

The job runner's Docker tests need the `python:3.12-slim` image pinned in `tests/jobrunner/test_docker_jobs.py`;
with `ARF_JOB_HOST` and `ARF_JOB_STORAGE_ROOT` set they run on the GPU server over SSH
([docs/job-runner.md](./docs/job-runner.md)):

```bash
ARF_DOCKER_TESTS=1 uv run pytest tests/jobrunner
```

Container live tests read the token `claude setup-token` prints from `ARF_CLAUDE_OAUTH_TOKEN`; export it without
echo (`read -rs ARF_CLAUDE_OAUTH_TOKEN && export ARF_CLAUDE_OAUTH_TOKEN`), never in a file or command line.
[containers/claude-code/README.md](./containers/claude-code/README.md) covers the image and both sign-in
modes, a Claude subscription and a LiteLLM gateway.

Enable the commit-message check once per clone:

```bash
git config core.hooksPath .githooks
```

Commit subjects carry the ClickUp ticket: `[ARF-02] feat: add scheduler task queue`. CI rejects pushes
and pull requests whose commits don't follow it. `main` is protected, so every change lands as a
squash-merged pull request once CI passes; [AGENTS.md](./AGENTS.md) has the full workflow.

## Layout

| Folder | What it holds |
| --- | --- |
| `packages/arf-schemas/` | The shapes every plane agrees on: tasks, results, events, the Research Contract |
| `packages/arf-control/` | The control plane: deterministic code that never calls an LLM |
| `packages/arf-workers/` | The worker side: harness adapters, sandbox policy, task types |
| `packages/arf-evaluator/` | The evaluator: scores runs; workers can never see or change it |
| `packages/arf-jobrunner/` | The job runner: GPU training jobs in containers, and their checkpoints |
| `worker-kit/` | What a worker session starts with: skills, rules, settings, hooks |
| `containers/` | Images workers run in, with the egress proxy beside them |
| `configs/` | Shipped defaults and sample venue and taste files |
| `tests/` | Tests for every package; `tests/architecture/` checks the boundaries between them |
| `docs/` | Product requirements, system design and codebase architecture |

Each package is installed on its own from the same workspace, and a test fails if one plane imports
another. The campaign repo that ARF creates for each campaign at run time is a separate repo, not this one.

## Documents

- [Task and result schemas](./docs/task-and-result-schemas.md): what crosses between the controller and the workers.
- [Configuration](./docs/config.md): config layers, how they merge and what a contract may change.
- [PRD](./docs/PRD%20Agent%20Research%20Factory%20%28v0.2,%20English%29.md): what ARF must do and why.
- [System design](./docs/System%20Design%20Agent%20Research%20Factory%20%28v0.1%29.md): how ARF is built.
- [Codebase architecture](./docs/codebase-architecture.md): where code goes and which parts may depend
  on which.
- [AGENTS.md](./AGENTS.md): instructions for coding agents working on this repo.
