# Campaign repo

Each campaign keeps its state in one git repo: the event log, the Novelty Ledger, every task and result,
and the files workers propose (system design §4.5, §7.2). This page is for developers of the control plane
and for anyone who reads a campaign repo. The code is `arf.control.repo` and `arf.control.ledger`; the line
shapes are `arf.schemas.campaign_events` and `arf.schemas.ledger`.

## Layout and who writes what

| Path | Holds | Written by |
| --- | --- | --- |
| `campaign.json` | campaign id, layout version, creation time | `create_campaign_repo`, once |
| `config.json` | the merged config the campaign runs with | `create_campaign_repo` |
| `events.jsonl` | the event log, one `CampaignEvent` per line, ids 1, 2, 3… | the writer, appended only |
| `ledger/novelty.jsonl` | the Novelty Ledger, one `LedgerEntry` per line | the writer, appended only |
| `tasks/<task_id>/task.json`, `result.json` | each answered task and its result | the writer, from a result |
| `contract/` | the Research Contract | an `intake` result |
| `state/campaign.json`, `directions/<id>/state.json` | the campaign's state and each direction's state: a readable copy of the transitions in the event log ([state machine](./state-machine.md)) | a transition step of `arf.control.state_machine` |
| `state/evaluator-lock.json` | the evaluator hash every score is checked against | the G0 step `build_evaluator_lock_step`, once |
| `state/`, `gates/`, `archive/`, `directions/<id>/protocol*`, `directions/<id>/state*`, and a file named `directions` or `directions/<id>` | controller state | controller steps only |
| anything else | files a result proposes, such as `paper/` | a `success` result |

Beside the repo, never in it, `<repo>.quarantine/` (mode 0700) keeps the raw output of rejected results as
`<sha256>.raw` (mode 0600). The writer lock is `.git/arf/writer.lock`.

Git runs as a subprocess with an environment built from scratch and settings pinned on every call: no hooks,
no user ignore or attribute files, no signing, `core.fsync=committed,index`, no automatic gc. Git 2.36 or
newer is required. Files are written 0644 and folders 0755 whatever the controller's umask, so workers can
read the repo they get mounted read-only.

## Writing

Every change goes through one writer while the campaign is open; nothing else commits.

```python
from arf.control.repo.campaign import create_campaign_repo, open_campaign_repo

create_campaign_repo(path, campaign_id="camp-1", config=config, now=utc_clock)
with open_campaign_repo(path, now=utc_clock) as repo:  # holds the writer lock
    saved = repo.writer.save_result(task, task_result, session_folder)
    # saved.commit is HEAD; saved.was_saved is False when HEAD already held this step
```

- `save_result(task, task_result, session_folder)` stores an adapter's result. It never raises for a worker's
  fault: a bad file becomes a `result_rejected` event instead. A `success` kill review whose `evidence`
  cites a file that is neither tracked at HEAD nor one of the result's own files is rejected the same way,
  its reason naming the path, so the slot is retried instead of the verdict being refused later.
- `save_step(step)` saves a controller step: `RepoFile`s and `EventDraft`s, built with `build_result_step`,
  `build_rejected_step` and `merge_steps` from `arf.control.repo.step`. A kill review is saved in two steps:
  first its result, through `save_result`; then the transition step that applies the verdict. That
  step's `kill` (or `decision`) event carries the Ledger `kill_verdict` entry and points back to the
  review's `result_accepted` event with `parent_id`
  ([state machine](./state-machine.md#which-events-a-change-writes)).
- A step is one commit, or nothing of it. Before writing, the writer refuses a dirty work tree, a step without
  an event, a path it cannot store, a name or folder spelled unlike the tracked one (case or Unicode), a file where a
  folder is tracked or the reverse, an event pointing to a file that will not exist, and a broken Ledger rule.
  Each raises `StepRefusedError` or `LedgerRuleError` with nothing written. After `git add`, the writer
  checks the index holds every path as spelled, and rolls back with `StepRefusedError` if not.
- Task and direction ids the controller mints must be lowercase: `tasks/T1/` and `tasks/t1/` are one folder
  on macOS. `build_result_step` raises `ValueError` for a task id that is not.
- The clock must give UTC times (`ValueError` otherwise); the writer stamps each event's id, time, campaign
  and step digest.

**Write order:** quarantine (fsynced, named by its hash), then the step's files, the Ledger lines, the event
lines, and one commit. HEAD is the only truth: anything written but not committed is discarded on the next
open. When a write fails, the writer removes stale git locks, resets to HEAD and cleans the work tree; when git
moved HEAD and then failed, it keeps that commit. A restore that fails too is added as a note to the original
error; reopen the campaign then.

**Saving twice:** a step whose digest (files, events and quarantine; ids and times left out) is already at
HEAD writes nothing and returns `was_saved=False`. So a crashed step can be saved again safely. A step meant
to repeat, such as the same pause reason twice, must differ: name its trigger in `parent_id`.

**One result per task:** each attempt is a new task with a new `task_id`. A different result for a task that
already has one raises `ResultConflictError`; the same result again is a no-op, even after the evaluator
lock changed what its flags would be.

**Scores:** `save_result(…, stored_scores=…)` takes the job runner's stored `JobScores` by run id. An
accepted result whose scores carry no locked hash, another evaluator's hash, or a score the job runner
never stored gets a `score_flagged` event in the same commit, a child of its `result_accepted`. The
evaluator lock is written once: a step rewriting it raises `StepRefusedError`. See
[Evaluator](./evaluator.md).

### Where a result goes

| Status | In the repo | Event |
| --- | --- | --- |
| `success` | `tasks/<id>/task.json`, `result.json`, and the proposed files | `result_accepted`, with each file's sha256 in `outputs` |
| `error`, `timeout` | `tasks/<id>/task.json`, `result.json` | `result_accepted` with that status |
| `schema_mismatch` | nothing; the session's `raw_output.json` goes to the quarantine | `result_rejected`, pointing at the payload by `quarantine_sha256` |
| any, with a refused file | nothing | `result_rejected`, the refusal in `reason` |
| `success` kill review citing a missing file | nothing | `result_rejected`, the missing path in `reason` |

A proposed file is refused when the result failed, when it is a link, under a linked folder, not a regular
file, over 64 MiB (256 MiB and 1000 files per step), in an area the task type may not write, has a part
starting with `.git` (invisible format characters ignored) or named `git~1`, spells its name or a folder
unlike the tracked one, spells a controller folder (`contract/`, `directions/<id>/` and the others) in
anything but lowercase, is not NFC, is longer than 255 bytes in one part or 512 in all, or when its bytes
differ from the declared sha256. A result spelling one folder two ways fails the schema check. The raw output
is cut at 1 MiB. A rejected event's reason holds the refusal and the paths involved, never the worker's own
text such as `failure_reason`.

### Events and transitions

An event that moves the campaign or a direction carries a `transition` (`arf.schemas.campaign_state`):
its `level` (`campaign` or `direction`), `from_state`, `to_state`, and `paused_at` when it pauses a
direction. Events written before the field existed have none and stay valid, and a step without a
transition keeps the digest it had before. `CampaignEvent` checks on each event:

- A transition's states belong to its level. `from_state` is None only when a direction opens in
  `proposed`. `paused_at` is set exactly when `to_state` is `paused`.
- Only `promotion`, `pause`, `kill`, `resume`, `decision` and `gate` events carry a transition, and each
  one that does needs a `reason`.
- A direction transition needs `direction_id`; a campaign transition forbids it.
- `promotion`, `pause` and `kill` always carry a direction transition. A `resume` with a `direction_id`
  carries one too; the repo-level `resume` written on open has neither.

Which event each state change writes is in
[state-machine.md](./state-machine.md#which-events-a-change-writes).

## Opening and recovery

`open_campaign_repo` first proves read-only that the folder is a campaign; a folder that is not one is left
untouched (`NotACampaignError`). Then it takes the writer lock (`RepoLockedError` while another writer, or
a git it left running, holds it), recreates a missing quarantine folder, removes stale git locks, rebuilds an
unreadable index, resets to HEAD and checks HEAD's invariants (`CorruptRepoError`), among them that an
evaluator lock at HEAD is the one a G0 `evaluator_lock` event wrote. If anything was
discarded, it commits a `resume` event naming the HEAD it resumed from and up to 20 discarded paths. Right
after a crash the lock can stay held for a moment: a killed git finishes a system call such as an fsync
before it dies, so a controller that restarts should retry on `RepoLockedError`.

`find_repo_problems(git, campaign_id=…)` in `arf.control.repo.consistency` checks the whole history: each
commit's invariants, logs that only grow, one step per commit, no step saved twice, and outputs whose bytes
match their hash at the commit that added them, and score flags that a lock requires but are missing or
name no score. It reports every problem it finds, but stops at the first
commit whose logs cannot be read. Its cost grows with history, so open checks HEAD only.

The state files are checked by the state machine, not here, so `arf.control.repo` imports nothing from
it: `find_state_problems(git)` in `arf.control.state_machine.consistency` replays the transitions at every
commit that adds one, changes `state/campaign.json` or a `directions/<id>/state.json`, or appends to the
Ledger. It reports a state file changed without a transition event, a state file unlike the replay (a
transition without its file included), a transition that does not apply or that no table row allows, a
replayed state that breaks a cross-level rule, and a direction that is Killed without a Ledger `kill`
verdict or the reverse. The same check at HEAD is `read_snapshot`, which the state machine runs on every
turn; see [state-machine.md](./state-machine.md#state-files-and-the-replay-check).

A kill during `create_campaign_repo` leaves a `.arf-new-*` folder beside the target and no campaign; nothing
removes that folder, and creating the campaign again works.

## Novelty Ledger

| Kind | Records | Rule |
| --- | --- | --- |
| `idea_recorded` | an idea as proposed, keyed by `IdeaKey(source_task_id, idea_id)` | recorded once |
| `idea_dropped` | an idea that will not be tried: a `duplicate` names the idea it repeats, `refuted` cites prior work | its ideas were recorded |
| `direction_opened` | an idea that became a direction | its idea was recorded; each direction opens once |
| `kill_verdict` | a kill reviewer's verdict on a direction, with reason and evidence | its direction was opened; nothing after a `kill` |

Each entry's `event_id` is the event of the step that wrote it; the writer sets it. To read, call
`read_ledger(repo)`, then `find_idea_history(entries, key)`, `find_direction_verdicts(entries, direction_id)`
and `is_idea_stopped(history)` from `arf.control.ledger.reads`.

## What the tests prove, and what they do not

`tests/control/repo/test_kill.py` SIGKILLs a real writer process: before the Ledger, between the Ledger and
the event log, in the middle of an event line, after `git add`, after the commit, as `git commit` starts (the
whole process group, or the controller alone while git goes on to finish) and during create. After each, the
repo opens, `find_repo_problems` finds nothing and `git fsck --strict` passes. Ten rounds of random group
kills follow; each round's reopen must keep every earlier commit, and the whole history is checked after the
last round. A failed run prints its seed; `ARF_KILL_SEED=<seed>` replays it.

No case kills git while it holds its own lock files; recovery from the locks a killed git leaves is tested
by planting them (`test_campaign.py`).

Power loss is not tested: it rests on `core.fsync` and on the quarantine's fsync, which a SIGKILL does not
exercise.
