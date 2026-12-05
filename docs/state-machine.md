# State machine

The controller keeps two kinds of state (system design §4.1): one for the whole campaign and one per
direction. `arf.control.state_machine` holds both machines as deterministic code, saves every transition as
one repo step, and rebuilds the state from the events at HEAD, so a restarted controller continues the step
that was in progress. This page is for developers of the control plane. The state and transition shapes are
`arf.schemas.campaign_state`; the events they write are described in [campaign-repo.md](./campaign-repo.md).

What it does not do yet: the step order inside a stage, the Scheduler and its queue, the DirectionAllocator
rule, the gate files and the CLI are separate work. The state machine defines the triggers those parts send
and the interfaces they implement (see [The loop](#the-loop)); until they exist, only the fakes in
`tests/control/state_machine/fake_campaign.py` drive it.

## Modules

| Module | Holds |
| --- | --- |
| `triggers.py` | the typed triggers, one frozen dataclass each |
| `campaign.py` | the campaign table `CAMPAIGN_TRANSITIONS`, the pairs it allows `CAMPAIGN_MOVES`, `build_campaign_transition`, `IllegalTransitionError` |
| `direction.py` | the direction table `DIRECTION_TRANSITIONS`, the pairs it allows `DIRECTION_MOVES`, `build_direction_transition` |
| `campaign_rules.py` | `build_snapshot_transition`: one trigger applied to the campaign and every direction, with the cross-level rules |
| `snapshot.py` | `CampaignSnapshot`, the replay `build_snapshot_from_events`, `read_snapshot`, `find_snapshot_problem`, the state file bytes |
| `consistency.py` | `find_state_problems`: the state files and Ledger kill verdicts checked against the replay at every commit |
| `transition_step.py` | `read_transition_step` and `build_transition_step`: a change as one repo `Step` |
| `open_steps.py` | `build_open_steps`: the steps in progress at HEAD, their ids, slots and attempts |
| `loop.py` | `save_next_transition`, `save_transitions_until_idle` and the interfaces the loop calls |

Every function that decides is pure: it reads a state or a snapshot and a trigger and returns the new one.
Only `read_*` and `save_*` functions touch the repo.

## States

Campaign stages (`CampaignStage`): `intake`, `awaiting_g0`, `explore`, `awaiting_g1`, `portfolio`, `writing`,
`audit`, `awaiting_g2`, `submitted`, `stopped`. The last two are terminal and accept nothing.

Direction stages (`DirectionStage`): `proposed`, the ladder `probe`, `subset`, `full`, `seeds`
(`LADDER_STAGES`), then `confirm`, `won`, `paused`, `killed`. Confirm is its own state, as in the SD's
direction-states table, not a fifth ladder level. A paused direction records in `paused_at` the stage it
stopped at, one of the ladder levels or `confirm`; `paused_at` is set exactly when the stage is `paused`.

`CampaignState` holds the stage and `visits`, and `DirectionState` holds its id, the idea it tries
(`IdeaKey`), its stage, `paused_at` and `visits`. `visits` counts every entry into each stage, a resume
included, so pause, resume, pause gives three distinct steps. No winner id is stored: the winner is the one
direction whose stage is `won`.

A new campaign starts at Intake with one visit and no directions (`build_starting_snapshot`); no step writes
that starting state.

## Triggers

A trigger is what the controller observed. Each one carries a non-blank `reason` that becomes the reason of
the events it causes, except `KillReviewed`, whose reason comes from the committed review. Each trigger
checks only its own fields; whether the current state accepts it is the machines' call.

| Trigger | Fields | Meaning |
| --- | --- | --- |
| `ContractReady` | | the contract and resource estimate are ready |
| `GateDecision` | `gate`, `is_approved` | the user's decision at G0 or G2, or a G1 rejection; `reason` holds the user's notes |
| `ShortlistReady` | | enough ideas cleared the bar |
| `ExploreExhausted` | | the exploration budget ran out with no idea over the bar |
| `ShortlistApproved` | `ideas` | the G1 approval, with the approved ideas in order |
| `ShortlistDry` | | the shortlist ran dry with no winner |
| `BudgetSpent` | | the approved budget is spent |
| `DraftComplete` | | a complete draft exists |
| `AuditFinding` | `kind`: `rewrite`, `rerun`, `passed` | what the audit of the frozen draft found |
| `ResourcesAllocated` | `direction_id` | the Scheduler can start a proposed direction |
| `AllocatorDecision` | `level`, `promoted`, `paused` | the allocator's outcome for every direction at one ladder level |
| `LeaderFailed` | `direction_ids` | the leader failed and budget remains: resume these paused directions |
| `SeedsPassed` | `direction_id` | the direction passed the seeds level |
| `ConfirmationHeld` | `direction_id` | the result held with new seeds |
| `ConfirmationFailed` | `direction_id` | the result did not hold; a kill review follows |
| `InfrastructureFailed` | `direction_id` | every retry of a task failed: pause, never kill (SD §4.2) |
| `KillReviewed` | `direction_id`, `review_task_id`, `review_trigger` | the kill reviewer's result is committed as `review_task_id` |

The first nine are campaign triggers (`CampaignTrigger`), the rest direction triggers (`DirectionTrigger`).
A G1 approval must come as `ShortlistApproved`, because it carries the ideas; a `GateDecision` approving G1
is illegal, as is a gate decision for a gate other than the one the stage waits for.

`AllocatorDecision` refuses a level that is not on the ladder, a direction both promoted and paused, and an
empty decision. Its two sets together must name exactly the directions at that level. At Seeds it can only
pause: a direction that passes Seeds leaves through `SeedsPassed` first, and the later decision covers the
rest.

`KillReviewed` carries no verdict. The step reads the verdict, reason and evidence from the committed
result of `review_task_id`, so a buggy trigger cannot invent a verdict (see
[Which events a change writes](#which-events-a-change-writes)).

## Transitions

Any pair of state and trigger that is in none of the tables below raises `IllegalTransitionError`, which
names the state and the trigger (set fields sorted, so the text is the same in every run).

### Campaign (SD §4.1)

| From | To | Trigger |
| --- | --- | --- |
| Intake | Awaiting G0 | `ContractReady` |
| Awaiting G0 | Explore | `GateDecision(g0, approved)` |
| Awaiting G0 | Intake | `GateDecision(g0, rejected)` |
| Explore | Awaiting G1 | `ShortlistReady` |
| Explore | Stopped | `ExploreExhausted` |
| Awaiting G1 | Portfolio | `ShortlistApproved` |
| Awaiting G1 | Explore | `GateDecision(g1, rejected)` |
| Portfolio | Writing | a direction reaches Won; no campaign trigger |
| Portfolio | Explore | `ShortlistDry` |
| Portfolio | Stopped | `BudgetSpent` |
| Writing | Audit | `DraftComplete` |
| Audit | Writing | `AuditFinding(rewrite)` |
| Audit | Portfolio | `AuditFinding(rerun)` |
| Audit | Awaiting G2 | `AuditFinding(passed)` |
| Awaiting G2 | Submitted | `GateDecision(g2, approved)` |
| Awaiting G2 | Writing | `GateDecision(g2, rejected)` |

### Direction (SD §4.1)

| From | To | Trigger |
| --- | --- | --- |
| Proposed | Probe | `ResourcesAllocated` |
| Probe, Subset, Full | the next level | `AllocatorDecision`, promoted |
| a ladder level | Paused | `AllocatorDecision`, paused |
| Paused | the level in `paused_at` | `LeaderFailed` |
| any stage but Killed | Killed | `KillReviewed` with a `kill` verdict |
| Seeds | Confirm | `SeedsPassed` |
| Confirm | Won | `ConfirmationHeld` |
| Confirm | Killed | `KillReviewed` with a `kill` verdict, after `ConfirmationFailed` |

### Derived rows

Rows the SD implies but does not list. Each is tested as its own table.

| From | To | When | Source |
| --- | --- | --- | --- |
| (none) | Proposed | `ShortlistApproved`: one direction per idea | SD §4.1, "Proposed: on the shortlist" |
| a ladder level or Confirm | Paused | another direction wins | SD §4.1, text below the direction table |
| Confirm | Paused, `paused_at = confirm` | `KillReviewed` with a `keep` verdict | decision 2 below |
| Paused at Confirm | Confirm | `LeaderFailed` | decision 2 below |
| a ladder level or Confirm | Paused | `InfrastructureFailed` | SD §4.2 |
| Writing, Audit, Awaiting G2 | Portfolio | the winner is killed | SD §4.1, text below the direction table |
| Won | Confirm | `AuditFinding(rerun)`; the campaign goes Audit → Portfolio in the same step | decision 3 below |

### Recorded rows

Two triggers are accepted but move nothing; they still produce a change, so their event and Ledger entry
are written:

- `KillReviewed` with a `keep` verdict on any live stage but Confirm.
- `ConfirmationFailed` on Confirm. The direction stays in Confirm until its kill review: kill → Killed,
  keep → Paused at Confirm.

### Cross-level rules

`build_snapshot_transition(snapshot, trigger, *, verdict=None)` applies one trigger to the whole snapshot
and returns a `SnapshotChange`: the new snapshot and its ordered changes, the campaign move first, then the
directions sorted by id. It holds these rules:

- Directions move only while the campaign is in Portfolio. `KillReviewed` is also accepted in Writing,
  Audit and Awaiting G2, for the winner or a backup.
- At most one direction is Won. A direction reaching Won moves the campaign Portfolio → Writing and pauses
  every other direction on the ladder or in Confirm, in the same step.
- Writing, Audit and Awaiting G2 need exactly one Won direction (`find_snapshot_problem` in
  `snapshot.py`, which the replay runs too).
- Killing the winner sends the campaign back to Portfolio.
- `ShortlistApproved` opens one Proposed direction per idea. Ids are minted in order as `d001`, `d002`,
  …, continuing past the highest existing id. An idea that already has a direction is refused.
- An `AllocatorDecision` is applied to its whole level in one step.

## Decisions on what the SD leaves open

1. **A win leaves Proposed directions alone.** The SD pauses the directions that are running, and
   Proposed → Paused is not a row.
2. **Confirm with a `keep` verdict goes to Paused at Confirm.** The SD lists Confirm as its own state, so
   the pause records `paused_at = confirm` and a `LeaderFailed` returns the direction to Confirm.
3. **An audit rerun confirms the winner again.** `AuditFinding(rerun)` moves the campaign Audit →
   Portfolio and the winner Won → Confirm in one step. Its Confirm step gets a new id, because the
   campaign's Portfolio visit is part of the id, so the earlier confirmation tasks do not count as done.
   `ConfirmationHeld` makes it Won again and the campaign returns to Writing; `ConfirmationFailed` leads to
   a kill review, and the backups resume through `LeaderFailed`.
4. **The Portfolio campaign step may give `LeaderFailed`.** A group step exists only while some direction
   is at its level, so when no direction is live, only the campaign step is left to wake the paused ones.
   The step has rounds, like a group step: a trigger closes the current round and the next one opens, so
   after `LeaderFailed` it can still give `BudgetSpent` or `ShortlistDry` in the same visit.

## Which events a change writes

A transition is one repo step, saved through `RepoWriter.save_step`: one commit or nothing. The step holds
the state file of every change that moves and one event per change. Every event of the step names the step
id in `step`.

| Change (`ChangeKind`) | Event | `transition` | Ledger entry |
| --- | --- | --- | --- |
| `opened`: a direction is created | `decision` | direction, `from_state` None → `proposed` | `direction_opened` |
| `campaign_gate`: moved by `GateDecision` or `ShortlistApproved` | `gate` | campaign | |
| `campaign_decision`: any other campaign move, a win and a killed winner included | `decision` | campaign | |
| `promotion`: allocated, promoted, seeds passed, confirmation held | `promotion` | direction | |
| `pause`: not promoted, infrastructure failed, another won, keep in Confirm | `pause` | direction, with `paused_at` | |
| `resume`: leader failed | `resume` | direction | |
| `kill` | `kill` | direction | `kill_verdict`, `kill` |
| `rerun`: Won → Confirm | `decision` | direction | |
| `verdict_kept`: keep outside Confirm | `decision` | none | `kill_verdict`, `keep` |
| `confirmation_failed` | `decision` | none | |

A `KillReviewed` step first reads the cited result (`read_kill_review`). It must be the
`tasks/<review_task_id>/result.json` committed at HEAD, accepted with status `success`, a `kill_review`
result, and about the same direction; otherwise `KillReviewRefusedError` is raised and nothing moves. The
reviewed direction's event, for keep and kill alike, then carries the reviewer's evidence, the reason
`"<change reason>: <reviewer reason>"` and `parent_id` set to the review's `result_accepted` event, and its
`kill_verdict` Ledger entry holds the verdict, reason and evidence from the result. That evidence was
checked when the result was saved: the writer rejects a `success` kill review citing a file that is
neither tracked at HEAD nor among the result's own files, so the slot is retried, and a review whose every
attempt cites a missing file ends as `InfrastructureFailed` (see [campaign-repo.md](./campaign-repo.md)).

The rules an event with a `transition` must meet are checked on the event itself; see
[campaign-repo.md](./campaign-repo.md#events-and-transitions).

## State files and the replay check

| Path | Holds |
| --- | --- |
| `state/campaign.json` | the `CampaignState` |
| `directions/<id>/state.json` | that direction's `DirectionState` |

A file holds `json.dumps(model_dump(mode="json"), sort_keys=True, indent=2)` and a newline
(`to_state_file_content`), so one state always gives the same bytes. A step writes the campaign file when
the campaign moves and a direction's file when that direction moves. A new campaign has no state files.

**The events are the history; the files are a readable copy.** `build_snapshot_from_events(events,
ledger_entries)` replays the transitions from the starting state; an opened direction takes its idea from
the `direction_opened` entry of its event. It raises `CorruptRepoError` on a transition that does not start
where the replay stands, and on one whose (from, to) pair no table allows: `CAMPAIGN_MOVES` and
`DIRECTION_MOVES` are derived from the two tables, derived rows included, and a direction may also open in
Proposed or resume from Paused to its `paused_at`; a pause must record `paused_at` equal to the stage it
left. It also raises when the replayed state breaks a cross-level rule (`find_snapshot_problem`).
`read_snapshot(git, commit)` replays the events at `commit` and compares the state files
there byte for byte; a mismatch raises `CorruptRepoError`. The loop calls it on every turn, so nothing is
cached across a restart.

`find_state_problems(git)` in `consistency.py` replays the history at every commit that adds a transition,
changes a state file or appends to the Ledger. It reports a state file changed without a transition event,
a state file unlike the replay, any replay error above, and a direction that is Killed without a Ledger
`kill` verdict or the reverse. It belongs to the state machine, so `arf.control.repo` imports nothing from
this package; `find_repo_problems` checks the rest of the history (see
[campaign-repo.md](./campaign-repo.md#opening-and-recovery)).

## Steps, slots and attempts

The step in progress is never stored: SD §3.1 redoes an uncommitted step, so starting one is not
committed. `build_open_steps(snapshot, events, *, config, slot_planner)` recomputes the open steps from
HEAD, sorted by step id. It reads no commit sha, no clock and no repo-level `resume` event, so the same
HEAD always gives the same steps.

| Kind (`StepKind`) | When | Step id |
| --- | --- | --- |
| `campaign` | every non-gate, non-terminal stage | `<stage>-v<visit>`, e.g. `intake-v1`; in Portfolio `portfolio-v<visit>-r<round>`, e.g. `portfolio-v1-r1` |
| `gate` | Awaiting G0, G1 or G2 | `<stage>-v<visit>`, e.g. `awaiting_g1-v1` |
| `group` | Portfolio, one per ladder level with directions | `<stage>-v<visit>-<level>-v<round>`, e.g. `portfolio-v1-probe-v1` |
| `direction` | Portfolio, one per direction in Proposed or Confirm | `<stage>-v<visit>-<direction>-<stage>-v<visit>`, e.g. `portfolio-v2-d001-confirm-v2` |
| `kill_review` | Portfolio, Writing, Audit, Awaiting G2 | `<direction>-<stage>-v<visit>-review`, e.g. `d001-paused-v1-review` |

- **Closing.** A step is closed once a non-result event names it in `step`. A decided step never reopens.
  A group step's round, and the Portfolio campaign step's, is the first one no event has closed, so each
  decision opens the next round. A campaign move out of Portfolio closes the current round.
- **Kill reviews.** A direction needs one when its last moving event is a `pause` saved by a group step
  (an `AllocatorDecision`), or when its Confirm step closed with a `decision` on it that moved nothing
  (`ConfirmationFailed`); its Confirm step stays closed while that review is pending, in this and any
  later Portfolio visit. The review id has no campaign part, so a pending review survives a campaign move
  and is not run again in Writing. A verdict,
  keep or kill, closes it.
- **Ids.** `build_step_id` joins parts that match `[a-z0-9_]+` with `-`; direction ids are minted by the
  controller. A task id is `<work_id>-s<slot>-a<attempt>` (`build_task_id`), and `parse_task_id` reads it
  back exactly; it returns None for an id the controller did not mint.
- **Slots.** A step's slots are the task types its `SlotPlanner` declares for its `StepScope`, numbered
  from 1. A step with no slots (a gate, in the fakes) is judged at once. Each `Slot` carries the
  direction it works on (`direction_id`, None for a campaign step's) and the `work_id` its task ids derive
  from. For most steps the work id is the step id. A group step's slots belong to each member direction's
  own work at that level: the planner's types are repeated per member, under the member's work id
  `<stage>-v<visit>-<direction>-<level>-v<visit>`, e.g. `portfolio-v1-d002-subset-v1-s1-a1`. That id does
  not depend on the group's round or on the other members, so a member joining, leaving or passing Seeds
  never reassigns or re-runs another member's finished work. The round id only decides and closes.
- **Attempts.** A slot has succeeded when one attempt has a `result_accepted` event with status `success`.
  Its next attempt number is one past the highest any result used, accepted or rejected, because the
  writer refuses a second result for a task id. A slot without a success is exhausted once its attempts
  reach the task type's `max_retries + 1`, read from the campaign's merged config.

## The loop

`save_next_transition(repo, launcher, judge)` takes one turn and returns whether it saved a step:

1. Read the merged config from `config.json`, the snapshot at HEAD (`read_snapshot`) and the open steps.
2. For each slot that has not settled, ask the launcher for its next attempt, re-read the slot, and repeat
   until it succeeds or is exhausted. It stops early when an attempt saved no result, which leaves the slot
   for a later turn.
3. Read HEAD again. Take the open steps in step-id order; skip any with an unsettled slot. For an exhausted
   slot of a `direction` or `kill_review` step the loop itself gives `InfrastructureFailed`; any other step
   is asked for a trigger. The first trigger that moves HEAD is saved as one step, and the turn ends; a
   campaign, gate or group step whose refusal is already recorded is passed over (see
   [Refused triggers](#refused-triggers)).

`save_transitions_until_idle(repo, launcher, judge)` repeats that until no step moves, which a terminal
stage reaches at the latest, and returns the number of saved steps.

The loop calls three interfaces, defined in `loop.py` and `open_steps.py`. The Scheduler and the stages
will supply them:

| Interface | Method | Contract |
| --- | --- | --- |
| `TaskLauncher` | `save_attempt(slot, open_step, saver)` | starts the attempt the loop picked, `slot.next_task_id`, for `slot.direction_id`, and saves its result through `saver` |
| `ResultSaver` | `save_result(task, task_result, session_folder)` | the one write a launcher may make; refuses any task but the attempt it was made for |
| `SlotPlanner` | `build_slot_task_types(scope)` | the task type of each slot a step needs, for a group each member's; the same scope always gives the same types |
| `StepJudge` | a `SlotPlanner`, plus `build_trigger(open_step, snapshot, events)` | pure: reads only what it is given and returns a trigger, or None while undecided |

A judge cites committed work: a slot keeps `succeeded_task_id`, so the judge builds `KillReviewed` from
the review's task id, and the step reads the verdict from that result.

Each kind of step may give only certain triggers (`STEP_TRIGGER_TYPES`):

| Step | Triggers |
| --- | --- |
| `campaign` | the campaign triggers, and `LeaderFailed` |
| `gate` | the campaign triggers |
| `group` | `AllocatorDecision` for its level, `SeedsPassed`, `LeaderFailed` |
| `direction` | `ResourcesAllocated`, `ConfirmationHeld`, `ConfirmationFailed`, `InfrastructureFailed` |
| `kill_review` | `KillReviewed`, `InfrastructureFailed` |

A trigger of another kind, or about a direction outside the step, raises `TriggerScopeError`.

### Refused triggers

A failure in one direction must not block the others or crash on every restart (SD §4.5). When saving a
trigger raises `IllegalTransitionError`, `KillReviewRefusedError`, `TriggerScopeError`,
`StepRefusedError` or `LedgerRuleError`:

- From a `direction` or `kill_review` step, the loop saves a `decision` event with `step` set to the step
  id, no `direction_id`, no transition, and the reason `"<TriggerType> refused: <error>"`
  (`build_refusal_step`). That closes the step, so it is not repeated, and the other directions go on. An
  `InfrastructureFailed` on a Proposed or Paused direction is refused and recorded this way. A
  `KillReviewed` that cites a task the open review step did not commit is refused here too.
- From a `campaign`, `gate` or `group` step, the loop saves a `decision` event with no `step`, so the step
  stays open (closing a campaign step would stall the campaign; closing a group round would open the next
  round, whose settled slots would give the same refusal at once, round after round), and the reason
  `"<step id>: <TriggerType> refused: <error>"` (`build_open_refusal_step`). A judge that gives the same
  trigger again builds the identical step, which the writer reports as already saved
  (`was_saved=False`); the loop then treats that step as idle and goes on to the next one. So the same
  user-input refusal, such as a `ShortlistApproved` naming an idea that already has a direction or was
  never recorded, is written once and does not crash on every restart.
- A `TriggerScopeError` from a `campaign` or `gate` step is raised and nothing is written: a step giving a
  trigger of the wrong kind is a controller bug.

When the writer reports a transition or a direction refusal as already saved (`was_saved=False`), the
loop raises `TransitionNotSavedError`: it decided a closed step again.

## Resume

There is nothing to resume from but HEAD. On start, `open_campaign_repo` discards anything uncommitted and
commits a repo-level `resume` event when it discarded something (see
[campaign-repo.md](./campaign-repo.md#opening-and-recovery)); that event has no `direction_id` and no
transition, and the open steps do not read it. The loop then recomputes the open steps: the step that was
in progress has the same id, its succeeded slots are skipped, and a failed slot is retried with the next
free attempt number. A kill review committed just before a stop is judged from its result on restart
without running again.

## What the tests prove, and what they do not

The tests are in `tests/control/state_machine/`, plus `tests/control/repo/test_step.py` (digest
stability) and `test_writer.py` (a kill review citing a missing file is rejected).

- Every SD row of both tables, every derived row and every recorded row has a test case, and every other
  pair of stage and trigger raises `IllegalTransitionError` (`test_campaign.py`, `test_direction.py`,
  `test_campaign_rules.py`).
- The cross-level rules, deterministic direction ids, the group decision applied whole, and the audit rerun
  from Won through Confirm back to Won (`test_campaign_rules.py`).
- Each change kind is saved as its event type with its state files and Ledger entries, a kill and a keep
  both record the reviewer's committed verdict, a review that is not an accepted kill review is refused,
  and the replay matches the files (`test_transition_step.py`, `test_snapshot.py`). The replay refuses a
  pair no table allows, a pause at another stage than the one it left, a resume to another level than
  `paused_at`, and a state that breaks a cross-level rule (`test_snapshot.py`). Planted mismatches are
  found by `find_state_problems` (`test_consistency.py`), and a step without a transition keeps the digest
  it had before the field existed.
- Fake campaigns driven by the loop end in Submitted (through an audit rerun) and in Stopped with
  `find_repo_problems` and `find_state_problems` clean; two fresh repos driven alike end with the same
  state files and moves; a refused direction trigger is recorded once and the campaign still finishes; a
  refused campaign, gate or group trigger is recorded once without closing its step, also across a restart,
  while a trigger outside a campaign step's scope is raised; a slot that fails every retry pauses its
  direction; a kill review whose first attempt cites a missing file is retried and the campaign goes on;
  the Portfolio campaign step can spend the budget after it woke paused directions; each direction's work
  in a group whose members change runs once and for that direction, and a member passing Seeds does not
  re-run the other members' work (`test_loop.py`, `test_open_steps.py`).
- Resume (`test_resume_kill.py`): a clean stop between two slots, a rejected attempt and a timed-out
  attempt each followed by a restart, and a kill review committed before a stop. Each restart reopens the
  same step id and asks the launcher for exactly the missing task ids. Ten seeded rounds SIGKILL a child
  controller, alternately right after a result commit and half way through a transition's event lines;
  each round must finish with the same state files, decided moves and task ids as an uninterrupted run, no
  task id run twice, a `resume` event exactly when the kill hit a transition write, and no repo problem. A
  failed run prints its seed; `ARF_LOOP_KILL_SEED=<seed>` replays it.

What they do not prove:

- The launcher and the judge are fakes. No real stage, Scheduler, allocator rule or worker drives the
  machines yet.
- Who approved a gate. Any judge that returns a `GateDecision` or `ShortlistApproved` moves the campaign;
  checking the decision against the committed gate file belongs to the gates work (SD §4.7).
- Jobs still running after a restart. Asking the job runner about them is the Scheduler's (SD §4.2).
- A kill review of the winner after an audit finding it cannot fix, or after a refutation. The machine
  accepts the `KillReviewed` trigger, but no step opens such a review yet; that belongs to the stages
  work.
- An infrastructure failure on a Proposed direction. `InfrastructureFailed` is refused there and recorded,
  which closes that Proposed step, so the direction stays Proposed (never killed) until a later Portfolio
  visit opens a new step for it.
- A launcher that saves no result. The attempt does not use up an attempt number, so the slot is offered
  again on a later turn without limit; bounding that is the Scheduler's concern.
- Power loss, and kills at points other than the two above; see the repo's own kill tests in
  [campaign-repo.md](./campaign-repo.md#what-the-tests-prove-and-what-they-do-not).
