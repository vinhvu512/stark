"""The main loop: start the missing attempts of the open steps, then save one transition.

Everything is read again from HEAD on every call, so a restart continues where a stop left off.
"""

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from arf.control.config.merged_file import read_merged_config
from arf.control.ledger.rules import LedgerRuleError
from arf.control.repo.campaign import CampaignRepo
from arf.control.repo.layout import CONFIG_FILE
from arf.control.repo.step import EventDraft, Step
from arf.control.repo.writer import RepoWriter, SavedState, SavedStep, StepRefusedError
from arf.control.state_machine.campaign import IllegalTransitionError
from arf.control.state_machine.open_steps import (
    OpenStep,
    Slot,
    SlotPlanner,
    StepKind,
    StepScope,
    build_open_steps,
    build_slot,
)
from arf.control.state_machine.snapshot import CampaignSnapshot, read_snapshot
from arf.control.state_machine.transition_step import (
    KillReviewRefusedError,
    read_transition_step,
)
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    AuditFinding,
    BudgetSpent,
    ConfirmationFailed,
    ConfirmationHeld,
    ContractReady,
    DraftComplete,
    ExploreExhausted,
    GateDecision,
    InfrastructureFailed,
    KillReviewed,
    LeaderFailed,
    ResourcesAllocated,
    SeedsPassed,
    ShortlistApproved,
    ShortlistDry,
    ShortlistReady,
    Trigger,
)
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.config import CampaignConfig
from arf.schemas.jobs import JobScores
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.violations import to_log_line

CAMPAIGN_TRIGGER_TYPES = (
    ContractReady,
    ShortlistReady,
    ExploreExhausted,
    ShortlistDry,
    BudgetSpent,
    DraftComplete,
    GateDecision,
    ShortlistApproved,
    AuditFinding,
)
CAMPAIGN_STEP_KINDS = frozenset({StepKind.CAMPAIGN, StepKind.GATE})
OPEN_REFUSAL_STEP_KINDS = CAMPAIGN_STEP_KINDS | {StepKind.GROUP}
DIRECTION_STEP_KINDS = frozenset({StepKind.DIRECTION, StepKind.KILL_REVIEW})
# The triggers each kind of step may give; a direction step's exhausted slot gives the last one.
STEP_TRIGGER_TYPES: Mapping[StepKind, tuple[type[Trigger], ...]] = MappingProxyType(
    {
        # Only the campaign step outlives every live direction, so it can wake the paused ones.
        StepKind.CAMPAIGN: (*CAMPAIGN_TRIGGER_TYPES, LeaderFailed),
        StepKind.GATE: CAMPAIGN_TRIGGER_TYPES,
        StepKind.GROUP: (AllocatorDecision, SeedsPassed, LeaderFailed),
        StepKind.DIRECTION: (
            ResourcesAllocated,
            ConfirmationHeld,
            ConfirmationFailed,
            InfrastructureFailed,
        ),
        StepKind.KILL_REVIEW: (KillReviewed, InfrastructureFailed),
    }
)


class TriggerScopeError(ValueError):
    """A step gave a trigger of another kind of step, or for a direction outside the step."""


class TransitionNotSavedError(RuntimeError):
    """The writer found the step already saved: the loop decided a closed step again."""


class ResultSaver:
    """The one write a launcher may make: the result of the attempt it was asked to start."""

    def __init__(self, writer: RepoWriter, *, task_id: str) -> None:
        self._writer = writer
        self._task_id = task_id

    def save_result(
        self,
        task: Task,
        task_result: TaskResult,
        session_folder: Path,
        *,
        stored_scores: Mapping[str, Sequence[JobScores]],
    ) -> SavedStep:
        """Save the attempt's result, its scores checked against `stored_scores` by run id;
        raise ValueError for a task other than the attempt's."""
        if task.task_id != self._task_id:
            raise ValueError(f"this saver saves {self._task_id!r}, not {task.task_id!r}")
        return self._writer.save_result(
            task, task_result, session_folder, stored_scores=stored_scores
        )


class TaskLauncher(Protocol):
    """Starts the attempt the loop picked, `slot.next_task_id`, and saves its result through
    `saver` when it ends.
    """

    def save_attempt(self, slot: Slot, open_step: OpenStep, saver: ResultSaver) -> None: ...


class StepJudge(SlotPlanner, Protocol):
    """Declares each step's slots, and turns a step whose slots are settled into a trigger.

    `build_trigger` is pure: it reads only what it is given and returns None while undecided.
    """

    def build_trigger(
        self,
        open_step: OpenStep,
        snapshot: CampaignSnapshot,
        events: tuple[CampaignEvent, ...],
    ) -> Trigger | None: ...


@dataclass(frozen=True, kw_only=True)
class _HeadSteps:
    saved: SavedState
    snapshot: CampaignSnapshot
    open_steps: tuple[OpenStep, ...]


def save_next_transition(repo: CampaignRepo, launcher: TaskLauncher, judge: StepJudge) -> bool:
    """Start every missing attempt, then save the first trigger an open step gives; return
    whether a step was saved.

    A refusal is saved as a `decision`: from a direction or review step it closes the step; from
    a campaign, gate or group step it leaves the step open and is saved once, a repeat moving
    nothing. A trigger outside a campaign or gate step's scope is raised, as is a transition HEAD
    held.
    """
    config = read_merged_config(repo.path / CONFIG_FILE)
    for open_step in _read_head_steps(repo, judge, config).open_steps:
        _save_step_attempts(repo.writer, launcher, open_step, config)
    head_steps = _read_head_steps(repo, judge, config)
    for open_step in head_steps.open_steps:
        trigger = _find_step_trigger(open_step, head_steps, judge)
        if trigger is not None and _save_trigger(repo, head_steps, open_step, trigger):
            return True
    return False


def save_transitions_until_idle(
    repo: CampaignRepo, launcher: TaskLauncher, judge: StepJudge
) -> int:
    """Save transitions until no step moves, at a terminal stage at the latest; return how many
    steps were saved.
    """
    transition_count = 0
    while save_next_transition(repo, launcher, judge):
        transition_count += 1
    return transition_count


def build_refusal_step(step_id: str, trigger: Trigger, refusal: Exception) -> Step:
    """Return the `decision` that records why `trigger` was refused and closes `step_id`."""
    refused = EventDraft(
        event_type=CampaignEventType.DECISION,
        step=step_id,
        reason=_to_refusal_reason(trigger, refusal),
    )
    return Step(events=(refused,))


def build_open_refusal_step(step_id: str, trigger: Trigger, refusal: Exception) -> Step:
    """Return the `decision` that records why `trigger` was refused; its reason names `step_id`,
    but it sets no `step`, so the step stays open.
    """
    reason = to_log_line(f"{step_id}: {_to_refusal_reason(trigger, refusal)}")
    refused = EventDraft(event_type=CampaignEventType.DECISION, reason=reason)
    return Step(events=(refused,))


def _read_head_steps(repo: CampaignRepo, judge: StepJudge, config: CampaignConfig) -> _HeadSteps:
    saved = repo.writer.read_saved_state()
    snapshot = read_snapshot(repo.git, saved.head)
    open_steps = build_open_steps(snapshot, saved.events, config=config, slot_planner=judge)
    return _HeadSteps(saved=saved, snapshot=snapshot, open_steps=open_steps)


def _save_step_attempts(
    writer: RepoWriter, launcher: TaskLauncher, open_step: OpenStep, config: CampaignConfig
) -> None:
    for slot in open_step.slots:
        _save_slot_attempts(writer, launcher, open_step, slot, config=config)


def _save_slot_attempts(
    writer: RepoWriter,
    launcher: TaskLauncher,
    open_step: OpenStep,
    slot: Slot,
    *,
    config: CampaignConfig,
) -> None:
    """Start attempts until the slot settles; stop early when an attempt saves no result."""
    current_slot = slot
    while not current_slot.is_settled:
        saver = ResultSaver(writer, task_id=current_slot.next_task_id)
        launcher.save_attempt(current_slot, open_step, saver)
        events = writer.read_saved_state().events
        next_slot = build_slot(
            slot.work_id,
            slot.number,
            slot.task_type,
            events,
            config=config,
            direction_id=slot.direction_id,
        )
        if next_slot.attempts_used == current_slot.attempts_used:
            return
        current_slot = next_slot


def _find_step_trigger(
    open_step: OpenStep, head_steps: _HeadSteps, judge: StepJudge
) -> Trigger | None:
    """None until every slot settles; a direction's exhausted slot pauses it; else ask the judge."""
    if not all(slot.is_settled for slot in open_step.slots):
        return None
    exhausted_slot = next((slot for slot in open_step.slots if slot.is_exhausted), None)
    scope = open_step.scope
    if exhausted_slot is None or scope.kind not in DIRECTION_STEP_KINDS:
        return judge.build_trigger(open_step, head_steps.snapshot, head_steps.saved.events)
    attempts = exhausted_slot.attempts_used
    return InfrastructureFailed(
        reason=f"slot {exhausted_slot.number} of {scope.step_id} failed {attempts} attempts",
        direction_id=scope.direction_ids[0],
    )


def _save_trigger(
    repo: CampaignRepo, head_steps: _HeadSteps, open_step: OpenStep, trigger: Trigger
) -> bool:
    """Return whether HEAD moved; only a repeated open refusal leaves it alone."""
    scope = open_step.scope
    try:
        saved_step = _save_transition(repo, head_steps, open_step, trigger)
    except (
        IllegalTransitionError,
        KillReviewRefusedError,
        StepRefusedError,
        LedgerRuleError,
        TriggerScopeError,
    ) as refusal:
        if scope.kind in CAMPAIGN_STEP_KINDS and isinstance(refusal, TriggerScopeError):
            raise
        if _is_open_refusal(scope):
            open_refusal = build_open_refusal_step(scope.step_id, trigger, refusal)
            return repo.writer.save_step(open_refusal).was_saved
        saved_step = repo.writer.save_step(build_refusal_step(scope.step_id, trigger, refusal))
    if not saved_step.was_saved:
        raise TransitionNotSavedError(f"{scope.step_id}: HEAD already holds this step")
    return True


def _save_transition(
    repo: CampaignRepo, head_steps: _HeadSteps, open_step: OpenStep, trigger: Trigger
) -> SavedStep:
    scope = open_step.scope
    _assert_trigger_fits(scope, trigger)
    _assert_review_from_step(open_step, trigger)
    transition_step = read_transition_step(repo.git, head_steps.saved, head_steps.snapshot, trigger)
    return repo.writer.save_step(_to_named_step(transition_step.step, scope.step_id))


def _assert_review_from_step(open_step: OpenStep, trigger: Trigger) -> None:
    """A kill review must cite a result this step committed, never an older review."""
    if not isinstance(trigger, KillReviewed):
        return
    succeeded_task_ids = {slot.succeeded_task_id for slot in open_step.slots}
    if trigger.review_task_id not in succeeded_task_ids:
        raise TriggerScopeError(
            f"{trigger.review_task_id} is no result of {open_step.scope.step_id}"
        )


def _assert_trigger_fits(scope: StepScope, trigger: Trigger) -> None:
    if not isinstance(trigger, STEP_TRIGGER_TYPES[scope.kind]):
        raise TriggerScopeError(f"a {scope.kind} step gives no {type(trigger).__name__}")
    if not _is_trigger_in_scope(scope, trigger):
        raise TriggerScopeError(f"{type(trigger).__name__} is not about {scope.step_id}")


def _is_trigger_in_scope(scope: StepScope, trigger: Trigger) -> bool:
    """A group decides its own level; a one-direction trigger names a direction of the step."""
    match trigger:
        case AllocatorDecision():
            return trigger.level is scope.direction_stage
        case (
            ResourcesAllocated()
            | KillReviewed()
            | SeedsPassed()
            | ConfirmationHeld()
            | ConfirmationFailed()
            | InfrastructureFailed()
        ):
            return trigger.direction_id in scope.direction_ids
        case _:
            return True


def _is_open_refusal(scope: StepScope) -> bool:
    """A refusal on these steps leaves them open: closing a campaign step would stall the
    campaign, and closing a group round would open the next one to the same refusal.
    """
    return scope.kind in OPEN_REFUSAL_STEP_KINDS


def _to_refusal_reason(trigger: Trigger, refusal: Exception) -> str:
    return to_log_line(f"{type(trigger).__name__} refused: {refusal}")


def _to_named_step(step: Step, step_id: str) -> Step:
    """Every event of a decided step names it, which closes the step."""
    named_events = tuple(dataclasses.replace(draft, step=step_id) for draft in step.events)
    return dataclasses.replace(step, events=named_events)
