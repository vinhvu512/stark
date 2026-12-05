# System Design: Agent Research Factory (v0.1)

Nov 28, 2026

## 1. Summary and design principles

ARF is a controller written in plain code. It coordinates LLM workers running in containers through five stages: intake, explore, exploit, writing and audit. All state for a campaign lives in one git repo. This doc designs the system for PRD v0.2 at MVP scope: one user, tier B, any kind of input.

The doc starts wide and zooms in. Section 2 shows the three logical blocks. Section 3 opens those blocks into components and shows how they call each other. Sections 4 to 6 go through each block. Section 7 covers what runs across the whole system: security, traceability and extension points.

Six principles drive the choices below:

1. Code decides the flow; LLMs do the work inside each step. Gates, budgets and state transitions are checked by code. Killing a direction is the one exception: an agent decides, because no one can write rules for every case, and the control plane records and applies the verdict.
2. Put the right resources on the right task. Each task type has its own harness, model, effort and budget. Tasks that don't need an LLM, such as hyperparameter tuning, don't use one.
3. Security lives in the infrastructure. An agent can't modify the evaluator because its container has no write access there, whatever the prompt says.
4. Everything is traceable. Every step writes an event, and every number in the paper points back to a run.
5. Boundaries between components are interfaces. Swapping a harness, changing the search strategy or adding a venue means writing an adapter; the controller stays the same.
6. Configuration lives in files. The contract and the config files in the repo fully determine how a campaign behaves.

Since this is a personal product, the design doesn't handle multiple users, per-user permissions or service infrastructure. Gates run through the CLI and markdown files.

Terms used throughout:

| Term | Meaning |
| --- | --- |
| Campaign | One ARF run from input to paper, tied to one contract and one git repo |
| Direction | One concrete research direction in a campaign. Several run at once; one is picked for the paper |
| Shortlist | The directions the user approves at G1 |
| Scaling ladder, fidelity level | The experiment levels from cheap to expensive: probe, subset, full, seeds. Each level is one fidelity level |
| Search strategy | How a worker improves code within a fidelity level: sequential (each step continues from the best version so far) or tree search (expand the best node in the whole tree). Set per level; the MVP uses sequential |
| Gate | A point where the user must approve: G0 (contract), G1 (shortlist), G2 (submission) |
| Kill, pause | Kill drops a direction for good; the kill reviewer agent decides and records its reason and evidence. Pause stops it but keeps its checkpoints so it can resume |
| Evaluator | The part that scores experiments. It runs separately and workers can't change it |
| Holdout | A benchmark or reviewer kept aside, not used during search, only for the final check |
| Worker | One LLM session in a container doing one task |

## 2. Logical view

From a distance, ARF has three blocks.

&#91;embedded content: logical view · 3 blocks, 2 channels\]

The control plane is the coordinator. It holds the contract the user approved, holds the state of the campaign and of each direction, and decides what runs next, with which resources, and which direction moves up a fidelity level, and applies kill verdicts made by an agent. All of it is deterministic code.

The execution plane is where the actual work happens. It takes a task from the control plane, starts a worker in a container, calls LLMs, runs training on GPUs when needed, and sends the result back. Anything that needs thinking, including intake and idea generation, lives here.

The evaluator stands apart because the whole system's trust rests on it. The execution plane sends it checkpoints and gets scores back, but can't see how it scores. The control plane locks the evaluator version at G0, so every number in a campaign is measured with the same ruler.

The two main blocks talk over one channel only: the control plane hands out tasks, the execution plane returns results. As long as that channel stays stable, either block can be rebuilt without the other noticing.

The design rests on three invariants:

1. The control plane never calls an LLM. It only keeps checked results and applies rules, so it can be tested with fake data and every decision can be explained.
2. The execution plane holds no state. A worker lives for exactly one task and only reads the repo, so it can be killed or rerun at any time.
3. Nothing enters the repo without the control plane checking it, and every number in the paper points back to a run.

## 3. Component view

Opening the three blocks gives the components below. The control plane has five components running in one process, plus the campaign repo where state lives. The execution plane has the worker, the job runner and checkpoint storage. The evaluator sits in its own trust zone.

&#91;embedded content: component view · 12 interactions in one step\]

### 3.1 One task through the system

Take the case where the state machine needs to run a probe for a direction.

The state machine creates a probe task and hands it to the Scheduler (2). The Scheduler asks the Resource Router which harness this task type uses, which model tier, how many turns and how much money it gets (3). The task waits in the queue until resources free up, then the Scheduler starts a worker for it (4).

The worker needs context, so it gets the campaign repo mounted read-only (5). For a probe it reads the contract to learn the problem and the bar to beat, reads the direction's idea bundle, and reads the code and results of the version it will improve on. It reads only the files the task names and can't change anything in the repo. Everything it produces sits in a private workspace and only enters the repo once the repo writer accepts the result (11, 12). It calls an LLM to write the experiment code (6), then submits a training job to the job runner (7). When training finishes, the job runner stores the checkpoint, hands it to the evaluator and gets back a score with a hash (8). The worker packs code, logs and score into a result, returns it to the Scheduler (9), and its container is destroyed.

The Scheduler passes the result to the state machine. If this was the last probe of the fidelity level, the state machine asks the DirectionAllocator to decide for the whole group of directions (10). For directions that don't move up, the state machine also sends a task to the kill reviewer agent, which decides whether to kill them. The result and the decision go to the repo writer (11), which checks them, writes an event and commits (12). The step only counts as done once committed; if the controller dies before that, the next start redoes the step from scratch.

The CLI (1) only takes part at the start of a campaign and at gates. Checking status or tracing a number reads straight from the repo and doesn't touch the main loop.

### 3.2 Data across the boundary

Only two kinds of payload cross the boundary between the control plane and the execution plane.

A task tells the worker what to do: the task type, the related direction if any, the input files in the repo, the expected result shape, and limits on turns, tokens, time and allowed tools. The harness and model config picked by the Resource Router travel with the task.

A result tells the control plane what happened: success, error, schema mismatch or timeout; the result content in the agreed shape; the files the worker produced; the runs with their scores and evaluator hash; the real cost; and which model actually answered. A result in the wrong shape is rejected and counts as a failure.

## 4. Control plane

The five control plane components run in one process and call each other directly. None of them calls an LLM.

### 4.1 State machine

The state machine is the controller's main loop. On each turn it reads the current state, picks up new results from the Scheduler, decides the next step and hands the write to the repo writer. It keeps two kinds of state: one for the whole campaign and one per direction. Every transition becomes an event with a reason, so later we can rebuild why the campaign took the path it did.

&#91;embedded content: campaign states · 3 gates\]

Campaign states:

| State | Meaning |
| --- | --- |
| Intake | Turn the input into a contract and a resource estimate |
| Awaiting G0 | Wait for the user to approve the contract |
| Explore | Generate, filter and probe ideas to build a shortlist |
| Awaiting G1 | Wait for the user to approve the shortlist |
| Portfolio | Shortlisted directions climb the scaling ladder in parallel |
| Writing | Write the paper for the winning direction |
| Audit | Integrity checks on a frozen copy |
| Awaiting G2 | Wait for the user to sign off |
| Submitted | Done, with a paper |
| Stopped | Done, no paper; a report of what was tried |

Campaign transitions:

| From | To | When |
| --- | --- | --- |
| Intake | Awaiting G0 | Contract and resource estimate are ready |
| Awaiting G0 | Explore | The user approves the contract |
| Awaiting G0 | Intake | The user asks for contract changes |
| Explore | Awaiting G1 | Enough ideas clear the bar to form a shortlist |
| Explore | Stopped | Exploration budget runs out and no idea clears the bar |
| Awaiting G1 | Portfolio | The user approves the shortlist |
| Awaiting G1 | Explore | The user rejects it, with notes |
| Portfolio | Writing | A direction passes its confirmation run |
| Portfolio | Explore | The shortlist runs dry with no winner |
| Portfolio | Stopped | The approved budget is spent |
| Writing | Audit | A complete draft exists |
| Audit | Writing | A claim is wrong or missing and a rewrite can fix it |
| Audit | Portfolio | Runs must be redone to get correct numbers |
| Audit | Awaiting G2 | Audit passes |
| Awaiting G2 | Submitted | The user approves and submits |
| Awaiting G2 | Writing | The user asks for changes |

While the campaign is in Portfolio, Explore keeps running in the background so the archive always has backup ideas. That is an activity the Scheduler funds separately, not a campaign state.

&#91;embedded content: direction lifecycle · 5 fidelity levels, 3 outcomes\]

Direction states:

| State | Meaning |
| --- | --- |
| Proposed | On the shortlist, not started |
| Probe, Subset, Full, Seeds | At that fidelity level of the scaling ladder |
| Confirm | Rerun with new seeds to get the paper's numbers |
| Won | Picked for the paper. Only one direction can be here at a time |
| Paused | Stopped, checkpoints kept, can resume |
| Killed | Dropped for good, reason recorded |

Direction transitions:

| From | To | When |
| --- | --- | --- |
| Proposed | Probe | The Scheduler can allocate resources |
| A fidelity level | The next level | The DirectionAllocator promotes it |
| A fidelity level | Paused | It doesn't qualify for promotion |
| Paused | The level it stopped at | The leading direction fails and budget remains |
| Any | Killed | The kill reviewer agent decides to kill it, with reason and evidence |
| Seeds | Confirm | It passes the seeds level |
| Confirm | Won | The result holds with new seeds |
| Confirm | Killed | The result doesn't hold with new seeds and the kill reviewer decides to kill |

When a direction wins, the others move to Paused and are kept as backups until G2. If the winner's audit fails in a way that can't be fixed, the kill reviewer looks at it again; once it is killed, the state machine sends the campaign back to Portfolio to continue with a backup.

### 4.2 Scheduler

The Scheduler decides which task runs and when. It keeps a task queue and two resource pools: GPUs, with as many slots as the contract declares, and an LLM budget in tokens, with an optional limit in money. A task that trains needs both; a pure LLM task such as idea generation or paper writing needs only LLM budget.

When there aren't enough resources for every waiting task, the Scheduler picks in this order:

1. Tasks of directions at the highest fidelity level go first. That is where the most has been invested and the result is closest, so making it wait wastes the most.
2. Within one level, the higher-ranked direction goes first. The DirectionAllocator sets this ranking at its latest decision, from the scores the evaluator returned.
3. Background Explore has its own quota, the exploration budget in the contract. Exploit can't eat into it, so Explore never starves.
4. Early writing uses whatever LLM budget is left.

If a worker dies or times out, the Scheduler writes an error result for that task and retries it as many times as configured for the task type. If every retry fails, the related direction is paused with an infrastructure-error reason so the user can look at it. An infrastructure error is never a reason to kill an idea.

The Scheduler adds up the real cost from each result. When total spend reaches 80% of the approved budget, it stops accepting new tasks and alerts the user. When the controller restarts, the Scheduler asks the job runner for the state of running jobs instead of rerunning them.

### 4.3 DirectionAllocator

The DirectionAllocator answers one question: at the end of a fidelity level, which directions go on. This is the problem of picking the best option when every evaluation costs money, is noisy, and comes at several fidelity levels with different prices. Successive halving, Hyperband and ASHA are the standard answers to it. The design aims at two things: don't kill a good direction by mistake, and don't pick a direction that only looks good because of noise or extra tuning.

All three methods share one idea: spread the budget across many candidates at a cheap level, keep only the best after each round, and give the survivors more budget. Successive halving does exactly that with a fixed cut, for example keeping half each round. Hyperband runs several successive halving brackets with different starting levels, so it doesn't depend on guessing the right cheap level. ASHA is the asynchronous version: a candidate moves up as soon as it has enough results instead of waiting for the whole round, which suits many GPUs in parallel. ARF uses the same idea but replaces the fixed cut with the confidence-interval rule below.

Further reading:

- Jamieson and Talwalkar (2016), [Non-stochastic Best Arm Identification and Hyperparameter Optimization](https://arxiv.org/abs/1502.07943): successive halving.
- Li et al. (2018), [Hyperband: A Novel Bandit-Based Approach to Hyperparameter Optimization](https://arxiv.org/abs/1603.06560), JMLR.
- Li et al. (2020), [A System for Massively Parallel Hyperparameter Tuning](https://arxiv.org/abs/1810.05934): ASHA, MLSys.

The more expensive the level, the fewer directions go on: many at probe, fewer at subset, and usually only the leader at full and seeds. The rule computes how many survive each level from the results; we don't fix the number in advance.

The MVP promotion rule:

1. At each fidelity level, every direction runs the number of seeds set in the contract, and the DirectionAllocator computes a confidence interval for the main metric. The evaluator only returns raw scores per run; the DirectionAllocator, part of the control plane, uses them to compare directions and decide which one moves up.
2. The current leader always moves up.
3. Another direction moves up if its upper bound is still above the leader's lower bound and the Scheduler has GPUs for that level.
4. A direction that doesn't qualify is paused.
5. The DirectionAllocator never kills a direction. Killing is the kill reviewer agent's call (section 5.2), made after the DirectionAllocator runs.

Each risk in picking a direction has a guard:

| Risk | Guard |
| --- | --- |
| Killing a good direction because the probe was noisy | Every kill must cite evidence: runs, confidence intervals, or prior work that already did the idea. A direction that isn't killed is only paused. The false-kill rate checks the agent (section 7.2) |
| Ranking on a single number | Several seeds and a confidence interval instead of one score |
| Probe results don't predict full results | Measure rank correlation between levels and store it per domain. If it is low, widen the funnel or let some directions skip straight to subset |
| The probe only looks at the final metric | The probe also checks the mechanism the idea claims: if the idea says it reduces X, measure X |
| A direction wins because it got more tuning | At each level, every direction and the baseline get the same tuning budget |
| Directions all fail the same way | Promoted directions must span several mechanism types |
| Winner's curse: the chosen direction's score is inflated | The paper's numbers come from the confirmation run with new seeds, plus holdout once it exists |

The rule is simple and every decision can be explained, so the MVP uses it. Once a few campaigns give us correlation data between levels, it can be replaced with bandit-style allocation or multi-fidelity BO that puts GPUs where the top two directions are closest. That swap doesn't touch other components.

### 4.4 Resource Router

The Resource Router takes a task type and returns four settings: harness, model, effort and budget. No other component picks a model on its own; to change one, edit the config.

Models are named by tier rather than by exact name, so a new model only changes the tier mapping. Strong is the best model available, mid balances quality and price, and alt is a model from a second family.

| Task | Harness | Model | Effort | Why |
| --- | --- | --- | --- | --- |
| Intake, problem lifting | Claude Code | strong | high | A mistake here sends the whole campaign the wrong way; it runs once, so cost is low |
| Frontier scan, survey mode | Claude Code | strong | high | Needs wide reading and good synthesis |
| Frontier scan, refutation mode (red team) | Pi | alt | high | Must be a different model family from the idea generator |
| Idea generation | Claude Code, read-only | strong | high | Idea quality sets the ceiling of the campaign |
| Pairwise tournament | Direct API call | mid | medium | Many calls, each simple |
| Experiment code, probe | Claude Code | mid | medium | Routine coding; upgrade to strong after two failed probes |
| Proposing an Exploit step (sequential or tree search) | Claude Code | strong | high | This is where the contribution is made |
| Kill review (kill reviewer) | Claude Code, read-only | strong | high | A kill can't be undone, so a strong model reads the runs and Ledger first |
| Hyperparameter tuning | No LLM | Optuna or CMA-ES | n/a | Classic optimizers do it better and cheaper |
| Contribution-level scoring (second novelty audit) | Pi | alt | high | A model shouldn't grade its own ideas |
| Paper writing | Claude Code | strong | high | The paper is the final product |
| Internal reviewer | Direct API call | strong | medium | Used to revise the paper |
| Holdout reviewer | Direct API call | alt | high | Used to score; must differ in family from the internal reviewer |
| Integrity audit | Scripts, plus read-only Claude Code | mid | medium | Scripts do the deterministic part; the LLM only checks method against code |
| Resource estimation | Direct API call, plus probe measurements | mid | medium | Uses real measurements once they exist |

The table holds defaults to tune after the first few campaigns. The Router enforces two hard rules. First, the red team, the contribution scorer and the holdout reviewer must be a different model family from the work they check; a config that breaks this won't start a campaign. Second, when a model doesn't respond, fallback is only allowed within the same family, and the model that actually answered is always recorded.

### 4.5 Repo writer and campaign repo

Each campaign is a git repo, and that repo is the only source of truth. The controller keeps no state outside it, so stopping the process and starting it again is enough to resume. The repo writer is the only component allowed to write to the repo. It checks the result, writes files, writes the event, then commits, in that order, so the repo never has an event pointing to a file that doesn't exist.

| Part of the repo | Contents |
| --- | --- |
| Contract | The current contract; older versions live in git history |
| Merged config | The config actually used for the campaign (section 4.6) |
| State | State of the campaign and of each direction |
| Event log | One line per step and decision, append-only (section 7.2) |
| Ledger | Novelty Ledger, killed directions with reasons, cost, search-quality metrics |
| Frontier scan | Results of each scan, by date |
| Archive | Explore's idea store |
| Direction | Per direction: state, locked protocol, code versions tried, runs, claim list |
| Paper | LaTeX, plus figures and tables generated from runs |
| Gate | Markdown files for G0, G1, G2 and the user's decisions |
| Dossier | The final output bundle |

Each commit is a checkpoint. On restart, the controller reads the campaign and direction state, compares it with the last commit, and continues any unfinished steps. Every step is safe to rerun: if a result already exists for the same step and the same inputs, it is skipped. Directions are independent, so one broken direction doesn't block the others.

Model checkpoints and large datasets live in checkpoint storage; the repo keeps only paths and hashes. Checkpoints of paused directions are kept until G2 so resuming doesn't mean training from scratch.

### 4.6 Configuration

Everything tunable lives in config files, schema-checked on load. If a file fails the schema, the controller won't run.

| Config | Scope | Contents |
| --- | --- | --- |
| System | Whole system | Paths, providers, where API keys come from, job runner, default cost limits |
| Roles | Whole system | The Resource Router table: task type to harness, model tier, effort, budget, model family |
| Venue | Per venue | Tier, deadline, page limit, template, review rubric, AI policy |
| Taste | Per user or venue | Example papers, excluded directions, style preferences |
| Contract | Per campaign | The 8 blocks of the Research Contract, locked after G0 |

Precedence from low to high is defaults, system, roles, venue, taste, then contract. The contract can only override fields that allow it, such as one task type's budget, and can't turn off the Router's two hard rules.

When a campaign starts, the controller merges everything into one merged config and commits it to the repo. Editing config files mid-run doesn't change a running campaign unless the user explicitly reloads, and that reload is also logged as an event.

### 4.7 CLI and gates

The CLI is the user's way into the control plane: start a campaign, check status, trace a number and approve gates. Each gate is a markdown file the controller generates, summarizing what the user needs to decide. The user writes the decision into it and tells the controller through the CLI. In the MVP, campaigns run at autonomy level A1 or A2, so all three gates need a human.

## 5. Execution plane

### 5.1 Worker and harness adapter

A worker is one harness session in a container that takes a task and returns a result. The control plane doesn't know whether Claude Code or Pi is inside; it only talks to the harness adapter. The adapter does three things: starts the harness in a container with the right permissions (section 7.1), turns the harness's logs into ARF's common events, and collects the result files.

| Adapter | Notes |
| --- | --- |
| Claude Code | Default harness for the main model family. Hooks record every tool call and add one more layer that blocks writes to locked areas. Skills package the instructions for each task type |
| Pi | Used for the second model family. Pi has no sandbox of its own, so isolation relies entirely on the container |
| Direct API call | For short tasks that need no tools, such as tournaments or reviewers |

A worker keeps nothing between tasks. Anything a later task needs has to be written to the repo by the control plane as a checked conclusion. That way every task starts with a clean context made only of the files it was given.

### 5.2 What workers do in each stage

The state machine decides the order of steps; each step is one or more tasks for workers. Each stage uses the kind of search that fits it, borrowed from existing systems.

| Stage | Search style | Borrowed from | What ARF changes |
| --- | --- | --- | --- |
| Intake | One problem-lifting pass, at most one round of questions | PRD proposal | The underlying problem and hidden assumptions go into the contract |
| Explore | Quality-diversity portfolio, ranked by tournament, filtered by cheap probes | AlphaEvolve, AI co-scientist, ScientistTwo | The archive is split by contribution level and mechanism type; first novelty audit before probing |
| Exploit | Sequential or best-first tree search over experiment code, set per level; tuning handed to classic optimizers | AI Scientist-v2, The Agentic Scientist, Centaur | Scores come from the evaluator; promotion is decided by the control plane (section 4.3) |
| Writing | Critique then refine, with a round limit | ScientistTwo | The final yardstick is a holdout reviewer from another model family; stop when the two scores diverge |
| Audit | Deterministic checks, plus an agent reading a read-only copy | ScientistTwo, The Agentic Scientist | A hard gate; runs on frozen code |

Intake turns arbitrary input into a contract in one pass, asking the user at most one round of questions. The underlying problem, hidden assumptions and the resource estimate all go into the contract for the user to approve at G0.

Explore keeps an idea archive split along two axes: target contribution level (L1 to L4) and mechanism type (architecture, objective, data, optimizer, and so on). Each cell keeps only its few best ideas, so the search doesn't pile into one narrow area, which is the failure The Agentic Scientist hit when it added workers. Each Explore cycle goes like this:

&#91;embedded content: Explore cycle · from frontier to shortlist\]

1. Frontier scan in survey mode, if there is none yet or it is stale.
2. Generate ideas with the FR-N2 operators: break an assumption, transfer a mechanism from another field, invert the formulation, merge two lines of work.
3. Drop ideas that are malformed or duplicate a direction already in the Novelty Ledger.
4. First novelty audit: a red-team worker on the second model family, through Pi, looks for prior work that already did the idea (refutation scan). Refuted ideas are logged in the Ledger and dropped.
5. Tournament: the remaining ideas are compared in pairs against the venue's taste and the target contribution level.
6. Cheap probe for the top ideas in each cell: the shortest experiment that could refute the hypothesis.

In Exploit, a worker improves one direction's experiment code over many steps. Each step makes a new version of the code and runs it: a first draft, a fix for a run that crashed, or an improvement. How the next version to build on is chosen is a strategy set per fidelity level. Sequential search always continues from the best version so far, as the first AI Scientist did; the MVP uses this first. Best-first tree search keeps the whole tree of versions and expands the highest-scoring node, possibly several at once, as in AI Scientist-v2; it can be switched on later through config, without touching the controller. With either strategy, scores come from the evaluator rather than from the agent that just wrote the code, each level has its own step budget, and the best version only moves to a costlier level when the control plane approves. Workers only propose structural changes; tuning goes to a classic optimizer with the same budget for every direction and for the baseline (FR-X3). The winning direction gets a confirmation run with new seeds, then ablations generated from the code diff, then a second novelty audit that re-scores its contribution level on real results.

&#91;embedded content: search loop of one direction · within one fidelity level\]

The kill reviewer is the worker that decides whether to drop a direction for good. After each fidelity level, the state machine hands it the directions that didn't move up, plus any direction with new evidence, such as a refutation scan finding prior work or a failed confirmation run. The agent reads the runs, confidence intervals, Novelty Ledger and the direction's history, and returns kill or keep with a reason and evidence. We let an agent decide instead of writing rules because there are too many situations worth a kill for a user to list them in the contract. The control plane doesn't second-guess the verdict; it only checks that the result has the right shape and cites evidence, then applies it and records it in the Ledger. A direction that is kept stays paused. Over time, the false-kill rate (section 7.2) is how we check this agent.

Writing can start early: once a direction passes subset, the writer drafts the method and related work; results, tables and figures wait for the confirmation run. The paper is built from a claim list, and every claim points to a run, figure, table or citation. The internal reviewer gives feedback for revision, the holdout reviewer scores independently after each round, and revision stops when the internal score rises while the holdout score stays flat, or when the round limit is reached.

Audit runs on a frozen copy of the code and paper: rerun the key numbers, check citations, compare method against code, look for test leakage and protocol changes. Anything a script can check uses a script; only the method-versus-code comparison needs an LLM.

### 5.3 Job runner and checkpoint storage

The job runner runs training and eval jobs on GPU machines, reports their status and cancels them on request. When training ends it stores the checkpoint, sends it to the evaluator and returns the score to the worker. The job runner keeps its own job state, so running jobs survive a controller restart. In the MVP the job runner is a queue on a 2×H200 machine; at 16×H200 it can be swapped for Slurm without changing anything else.

## 6. Evaluator

The evaluator scores a checkpoint or program on the benchmark the contract declares and returns a score with a hash. The hash is the evaluator's fingerprint, computed from its code, data and benchmark config; change any one of the three and the hash changes.

We need it because every ARF decision, from promotion and kills to the numbers in the paper, rests on comparing scores across runs. Scores are only comparable when they come from the same evaluator version, meaning the same code, data and config, even if the runs were scored on different days. The hash checks that automatically: a bug fixed midway, an agent trying to change how scoring works, or a benchmark version bump all make the hash drift. At G0 the control plane writes the hash into the campaign's locked protocol (`state/evaluator-lock.json` in the campaign repo), and every later score is checked against it, so even a small change to the evaluator shows up right away in the event log.

Only the job runner may call the evaluator. Workers can't read the evaluator code, can't read holdout data and can't change how the metric is computed.

The holdout evaluator and holdout reviewer will be built by the team once we enter testing. Until then, the submission bundle states clearly that it hasn't passed holdout.

## 7. Cross-cutting concerns

### 7.1 Security and isolation

Each worker role runs in its own container type. Permissions are set by which folders are mounted and by network policy, so a worker can't get past them whatever the prompt says.

| Role | Campaign repo | Private workspace | Evaluator | Holdout | Network | GPU |
| --- | --- | --- | --- | --- | --- | --- |
| Intake, idea generation | Read | No | No | No | Literature search | No |
| Frontier scan, red team | Read | No | No | No | Literature search | No |
| Kill reviewer | Read | No | No | No | Literature search | No |
| Execution (probe, Exploit) | Read | Read and write | Only through the job runner | No | Package registries only | Through the job runner |
| Writer | Read | Read and write the paper folder | No | No | Literature search | No |
| Holdout reviewer | Paper only, read | No | No | No | No | No |
| Integrity audit | Read the frozen copy | No | No | No | Citation checks | Yes, to rerun |

Each container gets only the API key for the provider its role needs.

### 7.2 Traceability and observability

The core requirement is that every number in the paper traces back to a run, and every system decision traces back to an event. The event log is append-only, one event per line:

| Field | Purpose |
| --- | --- |
| Timestamp, id, parent id | Order and relations between events |
| Stage, step, direction | Position in the state machine |
| Event type | LLM call, tool call, job, scoring, decision, promotion, pause, resume, kill, gate, config reload |
| Requested vs actual | The model and harness requested versus what actually ran, to expose fallbacks |
| Input, output | Hash of the input and where the output lives in the repo |
| Cost | Tokens, money, GPU-hours |
| Reason | For promotion decisions: which rule applied and which numbers led to it. For kills: the reason and evidence the agent gave |

The full transcript of each worker session is stored separately; the event log keeps only a pointer, so it stays small on long campaigns. The trace for a number in the paper goes from the table cell, to the claim, to the run, to the config, code hash, evaluator hash and logs. Tables and figures are generated from runs, and no number is typed by hand. The integrity audit checks this chain for every number and reruns a sample of runs to compare.

The control plane also measures the quality of the search itself, to tell whether the funnel is too tight or too loose:

- Rank correlation between fidelity levels: how directions rank at probe compared with subset and full. Stored per domain and benchmark for later campaigns.
- False-kill rate: a small slice of budget, declared in the contract, picks a few killed directions at random and runs them one more level. If one of them beats the winner, the funnel is too tight. Since kills are made by an agent, this is also the main measure of that agent's quality.
- How often a paused direction, once resumed, overtakes the current leader.

For observability, the MVP only needs the CLI: status, the current funnel, spend against budget, alerts, and the trace for a number. The controller stops the campaign and alerts the user when spend passes 80% of the approved budget or when a role falls back more often than allowed.

### 7.3 Extension points

Each extension point is an interface; adding a new implementation doesn't touch the controller.

| Extension point | What it must do | Implementations in the MVP |
| --- | --- | --- |
| Stage | Take state, run one step, propose a transition | Intake, Explore, Exploit, Writing, Audit |
| Harness adapter | Run a task in a container, emit common events | Claude Code, Pi, direct API call |
| DirectionAllocator | Decide after each fidelity level | Successive halving with the confidence-interval rule |
| Kill reviewer | Read a direction's evidence, return kill or keep with a reason | Agent through a harness, reading runs and Ledger |
| Search within a direction | Pick the next version to improve | Sequential search; tree search in a later phase |
| Scheduler | Split GPUs and LLM budget | By GPU count and budget in the contract |
| Evaluator | Score and return a score with a hash | Per the contract's benchmark |
| Reviewer | Read the paper, score against a rubric | Internal reviewer; holdout reviewer later |
| Venue | Template, page limit, rubric, format checks, later submission | A few tier B venues |
| Frontier scan | Run a scan in survey or refutation mode | Deep research through a harness and literature APIs |
| Job runner | Run GPU jobs, report status, cancel | Queue on a GPU machine; Slurm in a later phase |

One rule for every extension: never write to the repo directly. Everything goes through the repo writer, so the event log stays complete even when an extension is sloppy.

## 8. MVP scope

The MVP takes any input, targets tier B (L2), and runs at autonomy level A1 or A2 with all three gates approved by the user.

Build order; each milestone must run before moving to the next:

1. Control plane skeleton: two-level state machine, Scheduler, campaign repo, event log, Resource Router, Claude Code adapter. Run a fake campaign whose stages return fixed results, to test resume, tracing and several directions running at once.
2. Intake and G0: from any input to a contract with a resource estimate, plus frontier scan in survey mode.
3. Toy project on 2×RTX 3090: Explore and Exploit on a small problem with an existing evaluator, several directions in parallel, sequential search, kill reviewer. This is also where we first measure rank correlation between fidelity levels. Add the Pi adapter and refutation scan.
4. Writing and Audit: the paper generated from the claim list, integrity audit as a hard gate, G2.
5. First real campaign on 2×H200, targeting a tier B venue.

Deferred past the MVP:

- Holdout evaluator and holdout reviewer, built by the team once we enter testing. Per the ladder, L2 doesn't require holdout, so the MVP isn't blocked.
- Bandit-style or multi-fidelity BO allocation for the DirectionAllocator, once a few campaigns give us correlation data.
- Best-first tree search inside a direction. The interface exists; the MVP runs sequential search first.
- Auto-submit and autonomy levels A3, A4.
- Tiers A and A\*, multi-scale checks.
- Slurm and running several campaigns in parallel.
- Web UI.
- Multiple users and per-user permissions.

## 9. Open questions for the review

1. Claude Max or an API key. Anthropic's docs say Max plan OAuth is meant for normal Claude Code use, while products built on the Agent SDK should use an API key. Can the personal MVP run on a Max account, or do we go straight to an API key to prepare for an open source release?
2. What the second model family is. The red team, contribution scorer and holdout reviewer need a family other than Anthropic's. The team needs to pick a provider and a budget for it.
3. Literature sources for the frontier scan. Semantic Scholar, OpenAlex, arXiv and web search differ in coverage and limits; the refutation scan needs the widest coverage we can get.
4. Inputs with no evaluator. When the contract lets ARF propose a benchmark, do we accept an evaluator ARF writes if the user approves it at G0, or only allow public benchmarks?
5. Explore budget. 30% is the contract default; the toy project should re-measure it for tier B.
6. First venue. We need a tier B venue whose deadline fits milestone 5.
7. Venue policies on AI-generated content. Each venue has its own disclosure rules; we store the policy in the venue config and put the disclosure in the G2 checklist, but someone needs to double-check each venue.
8. No orchestration framework. The control plane is a hand-written state machine rather than LangGraph or Temporal, because the git repo is already the checkpoint and all directions run in one process. If we later need many campaigns across many machines, this decision should be revisited.
9. How many seeds per direction at probe make the confidence interval narrow enough for the promotion rule to mean something, without making probe as expensive as subset? We need numbers from the toy project.
10. How much budget goes to false-kill checks? Too little and the metric isn't statistically meaningful; too much and it takes GPU away from the leading direction.
11. Which model family should the kill reviewer use? The same family as the idea generator may go easy on its own ideas; the second family makes kill quality depend on that model.
