# Codebase architecture

Dec 5, 2026

This document says where code goes in this repo and which parts may depend on which. It follows the
[PRD](./PRD%20Agent%20Research%20Factory%20%28v0.2,%20English%29.md) (v0.2) and the
[system design](./System%20Design%20Agent%20Research%20Factory%20%28v0.1%29.md) (v0.1); section numbers below
refer to those two documents as "PRD §n" and "SD §n".

How the system behaves at run time (how the scheduler starts a worker container, how a worker submits a
training job, where data is stored) is not designed yet. The layout is built to hold whichever way those
decisions go; section 9 lists what that design must settle.

## 1. What the layout guarantees

The system design rests on a few invariants. The layout exists to make each one hard to break by accident.

| Invariant | How the layout enforces it |
| --- | --- |
| The control plane never calls an LLM (SD §2) | `arf.control` may not import LLM SDKs, HTTP clients or any other plane. A test fails on a violation |
| The two planes talk over one channel: tasks out, results back (SD §2, §3.2) | `arf.control` and `arf.workers` never import each other; the payload types they share live in `arf.schemas` |
| Workers can't read or change the evaluator (SD §6, PRD FR-X2) | The evaluator is its own package, so installing any other plane installs no evaluator code; the import rules forbid importing it; container mounts enforce it at run time |
| The execution plane holds no state (SD §2) | `arf.workers` has no storage module; anything a later task needs goes back through a result. Checked in review |
| Nothing enters the campaign repo unchecked (SD §2, §7.3) | One module, `arf.control.repo`, owns every write; workers get the repo read-only |

## 2. Decisions

1. **A uv workspace with one package per plane and one shared `uv.lock`.** Each package lists only the
   `arf` packages it may import, so installing one plane leaves out the others' code and dependencies.
   The import name stays `arf.<plane>`: `arf` is a namespace package, so no package may contain
   `src/arf/__init__.py`.
2. **The import rules are checked twice.** Declared dependencies make an undeclared import fail when a
   package is installed alone; an import-linter test (`tests/architecture/`) catches the same mistake in
   the development environment, where every package is installed.
3. **The execution plane is two packages.** `arf-workers` holds harness adapters, sandbox policy and task
   types; `arf-jobrunner` runs GPU jobs and stores checkpoints. The job runner is the only caller of the
   evaluator (SD §6), so inside `arf-workers` it would make the workers depend on evaluator code.
4. **Harness adapters are host-side code.** The control plane talks to an adapter, and the adapter starts
   the harness in a container (SD §5.1). So `arf.workers.harness` runs in the controller's process, handed
   to the scheduler by `arf.cli` through an interface, `arf.schemas.harness.HarnessAdapter`. Short tasks
   without tools need no container: they run in Claude Code with tools off, in place of the direct API
   call the SD names, so they are routed to `claude_code` with no allowed tools.
5. **The shared package is `arf.schemas`.** "Contract" already means the Research Contract, so the
   package that holds the shapes both planes agree on is not called `contracts`.
6. **`worker-kit/` sits at the root, outside every package.** It holds what a worker session is set up
   with (section 6). No `arf` code imports it; a link ships it inside `arf-workers` as data.
7. **Python modules use snake_case names.** Package directories, skill folders, docs and config files use
   kebab-case.
8. **`plans/` is not committed.** Plans are local working files; durable decisions belong in `docs/`.

## 3. Layout

Locations marked *exists* are in the repo today. The others are reserved: the work that needs them
creates them, so the repo holds no empty stubs.

```text
stark/
├── pyproject.toml                  exists     workspace root: members, dev tools, ruff, pyright, pytest, import rules
├── uv.lock                         exists     one lock for every package
├── AGENTS.md, CLAUDE.md            exists     instructions for coding agents working on this repo
├── .github/workflows/ci.yml        exists     lint, format, type check, tests and commit messages on every push
├── .githooks/commit-msg            exists     requires "[ARF-<ticket>] <type>: <summary>" commit subjects
├── packages/
│   ├── arf-schemas/                exists     task, result, event, Research Contract and config schemas; interfaces
│   │   └── src/arf/schemas/
│   │       ├── base.py             exists     base model and shared field types
│   │       ├── references.py, levels.py, cost.py   exists   shapes every schema may use
│   │       ├── harness.py          exists     the interface every harness adapter fits; session folder names
│   │       ├── violations.py, toml.py             exists   the errors and the TOML check at the file boundary
│   │       ├── contract.py, contract_text.py      exists   the Research Contract; what its text may hold
│   │       ├── config.py           exists     the merged config of a campaign
│   │       ├── contract_json_schema.py, generated/   exists   the contract's JSON Schema; never edited by hand
│   │       ├── contract_samples/   exists     one valid contract
│   │       ├── events.py           exists     session events: tool calls and LLM calls
│   │       ├── campaign_state.py   exists     campaign and direction states, one transition between two states
│   │       ├── campaign_events.py, ledger.py   exists   the campaign event log and the Novelty Ledger lines
│   │       ├── repo_json_schema.py exists     their JSON Schema files in generated/; never edited by hand
│   │       └── tasks/              exists     task and result schemas
│   │           ├── task.py, result.py         fields every task and every result share
│   │           ├── task_types/     one module per task type
│   │           ├── catalog.py, validation.py, json_schema.py   unions, the check, the exporter
│   │           ├── generated/      JSON Schema files; never edited by hand
│   │           └── samples/        one valid task and result per task type
│   ├── arf-control/                exists     control plane (SD §4), deterministic code only
│   │   └── src/arf/control/
│   │       ├── state_machine/      exists     campaign and direction state machines, replay from events, state checks, open steps, main loop
│   │       ├── stages/             per stage: which step comes next, which transition to propose
│   │       ├── scheduler/          queue, GPU and LLM-budget pools, retries, spend
│   │       ├── allocator/          DirectionAllocator: confidence-interval promotion rule
│   │       ├── search/             which code version a direction builds on next
│   │       ├── router/             exists     Resource Router: task type to harness, model, effort, limits
│   │       ├── repo/               exists     campaign repo: create and open, repo writer, git, layout, checks
│   │       ├── ledger/             exists     Novelty Ledger rules and reads; later: idea archive, search-quality metrics
│   │       ├── config/             exists     load, schema-check, merge by precedence
│   │       └── gates/              G0, G1, G2 files and the user's decisions
│   ├── arf-workers/                exists     execution plane, worker side (SD §5.1, §5.2)
│   │   └── src/arf/workers/
│   │       ├── harness/            exists     one folder per harness; the files beside them are shared
│   │       │   ├── kit.py, input_files.py, session_folder.py, one_line_text.py   kit, session inputs and leftovers, safe reason text
│   │       │   ├── container/      exists     for any harness: Docker client, session lifecycle, frozen commit, scans
│   │       │   └── claude_code/    exists     shared by both adapters: stream reading, sign-in, result building
│   │       │       ├── no_tool/    exists     adapter.py: tasks without tools, run on the host
│   │       │       └── container/  exists     adapter.py: tasks with tools, one locked-down container per attempt
│   │       ├── worker_kit              exists     link to `worker-kit/`; ships it in the package
│   │       ├── sandbox/            exists     container options, egress plan, roles.py: what each role may have (SD §7.1)
│   │       ├── tasks/              per task type: build the context, pack the result
│   │       ├── literature/         Semantic Scholar, OpenAlex, arXiv clients
│   │       ├── tuning/             Optuna and CMA-ES; no LLM
│   │       ├── venue/              template, page limit, format checks
│   │       └── audit/              deterministic integrity checks
│   ├── arf-evaluator/              exists     trust zone (SD §6): scoring, the evaluator hash, holdout data
│   ├── arf-jobrunner/              exists     GPU jobs as Docker containers, checkpoint storage (SD §5.3)
│   ├── arf-environment/            Frontier Map, Venue Model, Taste Profiles: data that outlives a campaign (PRD §11.1)
│   └── arf-cli/                    the `arf` command; the one place that wires the planes together
├── worker-kit/                     exists     what a worker session is set up with (section 6)
│   ├── skills/                     exists     one folder per task type; every harness reads these
│   ├── claude-code/                exists     managed settings and the tool-call hook; later: rules, agents
│   └── pi/                         Pi pieces
├── configs/                        exists     shipped defaults, sample venue and taste files (SD §4.6)
├── containers/                     exists     images: one per harness, the training job, the evaluator
│   └── claude-code/                exists     the Claude Code worker image and its egress proxy
├── evals/                          checks of the factory itself: planted faults, seeded prior-art set, reviewer calibration, backtests (PRD §8)
├── tests/
│   ├── architecture/               exists     the plane-boundary test
│   ├── schemas/, control/, workers/, evaluator/, …   unit tests; mirror the packages
│   └── integration/                exists     tests that cross planes, such as the fake campaign
└── docs/                           exists
```

The subfolder names inside `arf-control` and `arf-workers` are proposals; the work that creates each one
confirms or renames it. The packages and their import rules are the fixed part.

### Tests and evals

All tests live in one top-level `tests/` folder, outside every package, so no installed package carries
test code and a test may use fakes the import rules would forbid in package code. A unit test mirrors its
source path: `packages/arf-control/src/arf/control/scheduler/queue.py` is tested by
`tests/control/scheduler/test_queue.py`. Tests that wire several planes together, such as the fake
campaign in SD §8 milestone 1, go in `tests/integration/`. pytest runs in `importlib` mode, so mirrored
test files may share a name; shared fixtures go in a `conftest.py`.

`evals/` is different: tests check that code does what it says, evals measure how well the factory does
its job. The integrity audit's catch rate on planted faults, which gates PRD phase 0, is an eval.

## 4. Import rules

Each package's `pyproject.toml` declares exactly the `arf` packages in its "may import" column, and the
import-linter contracts in the root `pyproject.toml` state the same table.

| Package | May import from `arf` | Must not import |
| --- | --- | --- |
| `arf.schemas` | nothing | every other `arf` package |
| `arf.control` | `arf.schemas`, `arf.environment` | `arf.workers`, `arf.evaluator`, `arf.jobrunner`, LLM SDKs, HTTP clients |
| `arf.workers` | `arf.schemas`, `arf.environment` | `arf.control`, `arf.evaluator`, `arf.jobrunner` |
| `arf.evaluator` | `arf.schemas` | `arf.control`, `arf.workers`, `arf.jobrunner`, `arf.environment` |
| `arf.jobrunner` | `arf.schemas`, `arf.evaluator` | `arf.control`, `arf.workers` |
| `arf.environment` (reserved) | `arf.schemas` | every plane; LLM SDKs and HTTP clients, so the control plane may use it |
| `arf.cli` (reserved) | everything | n/a: it is the one place that wires implementations together |

The control plane reaches workers and the job runner through interfaces declared in `arf.schemas` and
supplied by `arf.cli` at start-up. A test can supply a fake worker launcher and the control plane cannot
tell, which is how SD milestone 1 runs a fake campaign.

The import-linter config covers the five packages that exist. A reserved package adds its row to the
contracts in the same change that creates it.

Limits to keep in mind:

- The LLM rule is a deny-list (`anthropic`, `claude_agent_sdk`, `openai`, `google`, `litellm`, `httpx`,
  `requests`, `aiohttp`, `urllib3`). A new provider SDK must be added to it in the change that adds the
  dependency. It works before the SDK is installed.
- import-linter accepts only top-level external packages, so `google.genai` is covered by forbidding `google`.
- The rules cannot see the standard library's `urllib`; review covers that.

## 5. Where each system design component lives

| SD component | Location |
| --- | --- |
| Task and result payloads (§3.2) | `arf.schemas.tasks`; see [task and result schemas](./task-and-result-schemas.md) |
| Event payloads (§7.2) | `arf.schemas` |
| Research Contract and config schemas (§4.6) | `arf.schemas.contract`, `arf.schemas.config` |
| State machine (§4.1) | `arf.control.state_machine`; states and transitions in `arf.schemas.campaign_state`; it builds on `arf.control.repo`, which imports nothing from it; see [state machine](./state-machine.md) |
| Step ordering inside a stage (§5.2, "Stage" in §7.3) | `arf.control.stages` |
| Scheduler and budget control (§4.2) | `arf.control.scheduler` |
| DirectionAllocator (§4.3) | `arf.control.allocator` |
| Search within a direction (§5.2, §7.3) | `arf.control.search` |
| Resource Router and the different-family rule (§4.4); no fallback model | `arf.control.router`; its default table in `configs/` |
| Repo writer, campaign repo, event log (§4.5, §7.2) | `arf.control.repo`; see [campaign-repo.md](./campaign-repo.md) |
| Novelty Ledger, idea archive, search-quality metrics (§4.5, §5.2, §7.2) | `arf.control.ledger` |
| Configuration loading (§4.6) | `arf.control.config`; shipped defaults in `configs/`; see [configuration](./config.md) |
| Gates (§4.7) | `arf.control.gates` |
| CLI (§4.7) | `arf.cli` |
| Harness adapters (§5.1) | `arf.workers.harness` |
| Hooks that record tool calls and block writes to locked areas (§5.1) | `worker-kit/claude-code/hooks/`, installed by the adapter |
| Container roles and permissions (§7.1) | `arf.workers.sandbox`, `containers/` |
| Task types in the Router table (§4.4, §5.2), kill reviewer and both reviewers included | `arf.workers.tasks` for code, `worker-kit/skills/<task-type>/` for instructions |
| Frontier scan (§7.3) | `arf.workers.tasks`, `arf.workers.literature`; results stored in `arf.environment` |
| Hyperparameter tuning (§4.4) | `arf.workers.tuning` |
| Venue (§7.3) | data in `configs/` and `arf.environment`; format checks in `arf.workers.venue` |
| Integrity audit scripts (§5.2) | `arf.workers.audit` |
| Job runner, checkpoint storage (§5.3) | `arf.jobrunner`, behind `arf.schemas.job_runner`; jobs and reports in `arf.schemas.jobs`; see [job runner](./job-runner.md) |
| Evaluator, holdout benchmark (§6) | `arf.evaluator` |

A stage is split on purpose. Its step order is code and lives in the control plane (SD §1, principle 1);
the work inside each step is a task type on the worker side. One folder per stage would be easier to
browse, but it would put LLM-calling code and control code in the same package, and the import rule could
no longer be stated per plane.

## 6. Worker kit

`worker-kit/` holds what a worker session starts with: skills, base rules, settings, hooks and subagents.
It is for ARF's workers, not for the agents developing this repo; those read `AGENTS.md`.

- **Skills are shared, everything else is per harness.** One `SKILL.md` per task type in the Router table
  (SD §4.4). Every adapter reads the same skill and delivers it in its harness's form, so moving a task to
  another harness (PRD FR-O5) moves no instructions. Rules, settings, hooks and subagents live under the
  harness that has them.
- **The adapter sets up each session per task.** It copies the base pieces, the pieces for the task's
  role, and exactly one skill into the container. The most a role may have (network, Bash, the repo
  folder its files go in) is the table in `arf/workers/sandbox/roles.py`; the tools a task type asks for,
  within that ceiling, are in `configs/`. A session never sees another task's skill; otherwise the writer
  could read the holdout reviewer's rubric (PRD FR-R1, §15.3).
- **The kit is mounted read-only.** Hooks and settings are an extra layer; the container's mounts and
  network policy are what actually stop a worker (SD §1, principle 3; SD §7.1).
- **Hooks stand alone.** They run inside the worker container, which does not install `arf`, so they
  import nothing from it.
- **Skills say how, not what.** The result shape is defined in `arf.schemas`; a skill refers to it.

The kit sits at the root while it is built. An installed `arf` needs it at run time, so the link
`arf/workers/worker_kit` puts its files inside the `arf-workers` package.

A short task without tools gets a smaller setup: the adapter puts the skill in the system prompt and the
task's input files in the user message, and starts Claude Code in an empty folder with tools, MCP servers
and customizations off. It is the only session that does not run in a container.

A task with tools runs in a container. The adapter stages a session folder and mounts it, writable only
where the worker writes:

| In the container | From | Mode |
| --- | --- | --- |
| `/campaign` | the task's input files, or for an audit the whole frozen commit read from git objects | read-only |
| `/kit` | the system prompt built from the skill | read-only |
| `/etc/claude-code` | `worker-kit/claude-code/`: managed settings and the tool-call hook | read-only |
| `/workspace` | empty; proposed files go in `/workspace/files/<repo path>` | writable |
| `/records` | empty; the hook writes one JSON record per tool event | writable |

After the container is gone, the adapter reads the records and the transcript into `events.jsonl`, hashes
the proposed files itself, and scans everything for the session's credential before trusting any of it.
Network access goes through a per-task egress proxy that allows the model API or the gateway, plus the
role's scholarly hosts when the task allows WebFetch (host lists in `arf/workers/sandbox/roles.py`). A
session never holds Bash and a scholarly host together, so an audit that checks citations runs apart from
the Bash audit. Roles SD §7.1 does not list (tournament judge, resource estimator, contribution scorer,
internal reviewer) get no network. The holdout reviewer and execution are not answered by this adapter.
Proposed files must sit in the role's folder: `contract/` for intake, `frontier/` for frontier scan,
`paper/` for the writer.

## 7. Where each PRD requirement lands

| PRD requirements | Location |
| --- | --- |
| FR-E1 Frontier Map | scan tasks in `arf.workers`; the map itself in `arf.environment` |
| FR-E2 Venue Model, FR-W2 | schema in `arf.schemas`, data in `arf.environment` and `configs/`, format checks in `arf.workers.venue` |
| FR-E3 Taste Profile, FR-H2 preference log | `arf.environment`; decisions captured by `arf.control.gates` |
| FR-E4 decision predictor (P1) | `arf.environment` data; no code location reserved yet |
| FR-E5 generation and evaluation data kept apart | generation data in `arf.environment`, evaluation and holdout data in `arf.evaluator`; every set records its cutoff date |
| FR-N1 exploration budget, FR-O4 budget controller | `arf.control.scheduler` |
| FR-N2 idea operators and archive | idea-generation task in `arf.workers.tasks`; archive in `arf.control.ledger` |
| FR-N3 idea bundle, FR-W1 claim list, FR-X1 scaling ladder | types in `arf.schemas` |
| FR-N4, FR-N5 novelty audits; FR-R1 reviewers | tasks in `arf.workers.tasks`; the different-family rule in `arf.control.router` |
| FR-N6 kill criteria | kill-review task in `arf.workers.tasks`; verdict applied by `arf.control.state_machine` |
| FR-N7 Novelty Ledger | `arf.control.ledger` |
| FR-R2 reviewer calibration | calibration sets in `arf.evaluator`; the calibration run in `evals/` |
| FR-X2 protocol lock | `arf.evaluator` (hash), `arf.control.repo` (locked protocol, hash check), `arf.workers.sandbox` (mounts) |
| FR-X3 equal tuning budget, FR-R3 stop revising | `arf.control.stages` |
| FR-X4 ablations, FR-O6 resource estimation | `arf.workers.tasks` |
| FR-X5 append-only logs, FR-O1 state in git | `arf.control.repo` |
| FR-X6 classical optimizer | `arf.workers.tuning` |
| FR-W3, FR-I1 to FR-I5 integrity checks | `arf.workers.audit`, with the audit role in `arf.workers.sandbox`; planted-fault suite in `evals/` |
| FR-H1 gate pages, FR-H3 intervention defects | `arf.control.gates`, `arf.cli` |
| FR-O2 separate roles | `arf.workers.sandbox`, `containers/` |
| FR-O3 context pruned between cycles | workers keep nothing; a task lists its input files (`arf.schemas`) |
| FR-O5 swappable harness | `arf.workers.harness`; instructions in `worker-kit/skills/` are shared by every harness |
| PRD §8 seeded prior-art set, time-split backtest | `evals/` |
| FR-S1 to FR-S4 submission, FR-H4 dashboard (all P1) | no location reserved until the work is scheduled |

## 8. Adding a harness: a check on the boundaries

Adding the Pi adapter (SD §8, milestone 3) touches `arf.workers.harness`, `worker-kit/pi/` and one
container image; the role table is per role, not per harness. `arf.control` and `arf.schemas` stay
unchanged, because the control plane only sees a harness name inside a task. If adding Pi needed a change in `arf.control`, that change
would have to import worker code and the boundary test would fail.

## 9. Open: what the run-time design must settle

Each answer lands inside an existing or reserved location; none is expected to move a package. If one
needs code in two planes at once, or needs the control plane to call an LLM, revisit the plane split first.

- How the scheduler starts and watches a worker container.
- Which account a session without a container runs on. Claude Code tells the model the account's email
  and has no documented switch for it. A separate config folder without the account record kept it out
  against a stub API; a real login is untested. Settle this before holdout reviews run.
- How a controller that is killed stops its running sessions: one started without a container outlives it,
  until it finishes or spends its budget.
- Whether a worker waits for a long training job, or ends at submission and a new task picks up the score.
- How a worker reaches the job runner, given SD §7.1 lets worker containers reach only package
  registries. An in-container client would become a small package of its own.
- Whether the evaluator runs as a library inside the job runner or as a separate process. As a separate
  process, `arf.jobrunner` stops importing `arf.evaluator` and calls it through a message in `arf.schemas`.
- Where `arf.environment` keeps its data, and what updates it outside a campaign: the weekly Frontier Map
  refresh and daily arXiv watch (PRD FR-E1, §15.2) run across campaigns, while the SD's controller runs one
  campaign. The SD defines no store for this data yet.
- Where transcripts and private workspaces are stored, and when they and checkpoints are deleted.
  Checkpoints live in each job's folder on the GPU server; the job runner runs in the controller's process
  and reaches that server over SSH ([job runner](./job-runner.md)).

Two packaging assumptions to watch:

- **One lock for all packages.** If two planes ever need different versions of one library, move that
  plane out of the workspace into its own project with its own lock; its import name does not change.
- **CI is GitHub Actions** (`origin` is on GitHub). Another CI needs only a new workflow file.
