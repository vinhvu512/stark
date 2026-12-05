"""The steps in progress at HEAD: recomputed from the state and the events, never stored.

A step is closed once a non-result event names it in `step`. A result names the work it belongs to
in its task id: the step's own id, or for a group step the member direction's work at its level.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from arf.control.state_machine.snapshot import WINNER_STAGES, CampaignSnapshot
from arf.schemas.campaign_events import RESULT_EVENT_TYPES, CampaignEvent, CampaignEventType
from arf.schemas.campaign_state import (
    LADDER_STAGES,
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
)
from arf.schemas.config import CampaignConfig
from arf.schemas.tasks.result import ResultStatus
from arf.schemas.tasks.task import TaskType

STEP_ID_PART_PATTERN = re.compile(r"[a-z0-9_]+")
TASK_ID_PATTERN = re.compile(
    r"(?P<work_id>[a-z0-9_]+(?:-[a-z0-9_]+)*)-s(?P<slot>[1-9][0-9]*)-a(?P<attempt>[1-9][0-9]*)"
)
GROUP_STEP_ID_PATTERN = re.compile(rf"[a-z0-9_]+-v[0-9]+-(?:{'|'.join(LADDER_STAGES)})-v[0-9]+")
REVIEW_PART = "review"
GROUP_ROUND_PREFIX = "v"
CAMPAIGN_ROUND_PREFIX = "r"
TERMINAL_STAGES = frozenset({CampaignStage.SUBMITTED, CampaignStage.STOPPED})
GATE_STAGES = frozenset(
    {CampaignStage.AWAITING_G0, CampaignStage.AWAITING_G1, CampaignStage.AWAITING_G2}
)
REVIEW_STAGES = WINNER_STAGES | {CampaignStage.PORTFOLIO}
DIRECTION_STEP_STAGES = frozenset({DirectionStage.PROPOSED, DirectionStage.CONFIRM})


class StepKind(StrEnum):
    """What a step decides: a campaign move, a gate, a ladder level's group, one direction, or a
    kill review."""

    CAMPAIGN = "campaign"
    GATE = "gate"
    GROUP = "group"
    DIRECTION = "direction"
    KILL_REVIEW = "kill_review"


@dataclass(frozen=True, kw_only=True)
class StepScope:
    """What one step is about; `direction_stage` is the group's level or the direction's stage."""

    step_id: str
    kind: StepKind
    stage: CampaignStage
    direction_stage: DirectionStage | None
    direction_ids: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class Slot:
    """One task a step needs, numbered within `work_id`, the id its task ids derive from.

    `direction_id` is the direction the task works on, None for a campaign step's.
    `attempts_used` is the highest attempt number any result used.
    """

    number: int
    task_type: TaskType
    direction_id: str | None
    work_id: str
    attempts_used: int
    succeeded_task_id: str | None
    is_exhausted: bool
    next_task_id: str

    @property
    def has_succeeded(self) -> bool:
        return self.succeeded_task_id is not None

    @property
    def is_settled(self) -> bool:
        """Nothing more will be started for this slot: it succeeded or ran out of retries."""
        return self.has_succeeded or self.is_exhausted


@dataclass(frozen=True, kw_only=True)
class OpenStep:
    """A step in progress and its slots, in slot order."""

    scope: StepScope
    slots: tuple[Slot, ...]


@dataclass(frozen=True, kw_only=True)
class TaskAttempt:
    """What a controller-minted task id names: the work, the slot and the attempt."""

    task_id: str
    work_id: str
    slot: int
    attempt: int


@dataclass(frozen=True)
class _SlotWork:
    direction_id: str | None
    work_id: str


@dataclass(frozen=True)
class _AttemptOutcome:
    attempt: int
    task_id: str
    is_success: bool


class SlotPlanner(Protocol):
    """Declares the task type of each slot a step needs; the same scope gives the same types.

    For a group step the types are those of each member direction's work at the level.
    """

    def build_slot_task_types(self, scope: StepScope) -> tuple[TaskType, ...]: ...


def build_open_steps(
    snapshot: CampaignSnapshot,
    events: Sequence[CampaignEvent],
    *,
    config: CampaignConfig,
    slot_planner: SlotPlanner,
) -> tuple[OpenStep, ...]:
    """Return the steps in progress, sorted by step id, each with its slots read from `events`.

    A group step has the declared slots once per member direction, under that member's work id,
    so its rounds and other members never change them. A terminal campaign has no steps.
    """
    outcomes = _build_attempt_outcomes(events)
    return tuple(
        OpenStep(
            scope=scope,
            slots=_build_step_slots(
                snapshot, scope, slot_planner.build_slot_task_types(scope), outcomes, config=config
            ),
        )
        for scope in build_step_scopes(snapshot, events)
    )


def build_step_scopes(
    snapshot: CampaignSnapshot, events: Sequence[CampaignEvent]
) -> tuple[StepScope, ...]:
    """Return the scope of every step in progress, sorted by step id; closed steps are left out."""
    stage = snapshot.campaign.stage
    if stage in TERMINAL_STAGES:
        return ()
    closed_step_ids = build_closed_step_ids(events)
    scopes = [
        _build_campaign_scope(snapshot.campaign, closed_step_ids),
        *_build_group_scopes(snapshot, closed_step_ids),
        *_build_direction_scopes(snapshot, events, closed_step_ids),
        *_build_review_scopes(snapshot, events, closed_step_ids),
    ]
    open_scopes = [scope for scope in scopes if scope.step_id not in closed_step_ids]
    return tuple(sorted(open_scopes, key=lambda scope: scope.step_id))


def build_closed_step_ids(events: Iterable[CampaignEvent]) -> frozenset[str]:
    """Return the steps some non-result event names: each was decided, or its trigger refused."""
    return frozenset(
        event.step
        for event in events
        if event.step is not None and event.event_type not in RESULT_EVENT_TYPES
    )


def build_slot(
    work_id: str,
    number: int,
    task_type: TaskType,
    events: Iterable[CampaignEvent],
    *,
    config: CampaignConfig,
    direction_id: str | None,
) -> Slot:
    """Return slot `number` of `work_id` from the results already saved.

    It is exhausted once its attempts reach its task type's `max_retries + 1` without success.
    """
    outcomes = _build_attempt_outcomes(events).get((work_id, number), ())
    max_attempts = config.tasks[task_type].max_retries + 1
    return _build_slot(
        _SlotWork(direction_id, work_id), number, task_type, outcomes, max_attempts=max_attempts
    )


def build_step_id(*parts: str) -> str:
    """Return the parts joined by `-`; raise ValueError on a part that is not `[a-z0-9_]+`."""
    bad_parts = [part for part in parts if not STEP_ID_PART_PATTERN.fullmatch(part)]
    if not parts or bad_parts:
        raise ValueError(f"step id parts must match [a-z0-9_]+, not {bad_parts or 'nothing'}")
    return "-".join(parts)


def build_task_id(work_id: str, slot: int, attempt: int) -> str:
    """Return `<work_id>-s<slot>-a<attempt>`; raise ValueError when it would not parse back."""
    task_id = f"{work_id}-s{slot}-a{attempt}"
    expected = TaskAttempt(task_id=task_id, work_id=work_id, slot=slot, attempt=attempt)
    if parse_task_id(task_id) != expected:
        raise ValueError(
            f"{task_id!r} does not name work {work_id!r}, slot {slot}, attempt {attempt}"
        )
    return task_id


def parse_task_id(task_id: str) -> TaskAttempt | None:
    """Return what a controller-minted task id names; None for any other id."""
    id_match = TASK_ID_PATTERN.fullmatch(task_id)
    if id_match is None:
        return None
    return TaskAttempt(
        task_id=task_id,
        work_id=id_match.group("work_id"),
        slot=int(id_match.group("slot")),
        attempt=int(id_match.group("attempt")),
    )


def is_group_step_id(step_id: str) -> bool:
    """Return whether `step_id` names a ladder level's group step."""
    return GROUP_STEP_ID_PATTERN.fullmatch(step_id) is not None


def _build_campaign_scope(campaign: CampaignState, closed_step_ids: frozenset[str]) -> StepScope:
    kind = StepKind.GATE if campaign.stage in GATE_STAGES else StepKind.CAMPAIGN
    return StepScope(
        step_id=_build_campaign_step_id(campaign, closed_step_ids),
        kind=kind,
        stage=campaign.stage,
        direction_stage=None,
        direction_ids=(),
    )


def _build_group_scopes(
    snapshot: CampaignSnapshot, closed_step_ids: frozenset[str]
) -> tuple[StepScope, ...]:
    """One group per ladder level with directions; each decision on it starts the next round."""
    if snapshot.campaign.stage is not CampaignStage.PORTFOLIO:
        return ()
    level_ids = {
        level: tuple(state.direction_id for state in snapshot.directions if state.stage is level)
        for level in LADDER_STAGES
    }
    return tuple(
        StepScope(
            step_id=_build_open_group_step_id(snapshot.campaign, level, closed_step_ids),
            kind=StepKind.GROUP,
            stage=snapshot.campaign.stage,
            direction_stage=level,
            direction_ids=direction_ids,
        )
        for level, direction_ids in level_ids.items()
        if direction_ids
    )


def _build_campaign_step_id(campaign: CampaignState, closed_step_ids: frozenset[str]) -> str:
    """Portfolio's step has rounds: waking paused directions must not close it for the visit."""
    campaign_parts = _to_campaign_parts(campaign)
    if campaign.stage is not CampaignStage.PORTFOLIO:
        return build_step_id(*campaign_parts)
    return _build_open_round_id(campaign_parts, CAMPAIGN_ROUND_PREFIX, closed_step_ids)


def _build_open_group_step_id(
    campaign: CampaignState, level: DirectionStage, closed_step_ids: frozenset[str]
) -> str:
    group_parts = (*_to_campaign_parts(campaign), level.value)
    return _build_open_round_id(group_parts, GROUP_ROUND_PREFIX, closed_step_ids)


def _build_open_round_id(
    parts: tuple[str, ...], round_prefix: str, closed_step_ids: frozenset[str]
) -> str:
    """The first round of the step named by `parts` that no event has closed."""
    round_number = 1
    while build_step_id(*parts, f"{round_prefix}{round_number}") in closed_step_ids:
        round_number += 1
    return build_step_id(*parts, f"{round_prefix}{round_number}")


def _build_direction_scopes(
    snapshot: CampaignSnapshot, events: Sequence[CampaignEvent], closed_step_ids: frozenset[str]
) -> tuple[StepScope, ...]:
    if snapshot.campaign.stage is not CampaignStage.PORTFOLIO:
        return ()
    return tuple(
        StepScope(
            step_id=_build_direction_step_id(snapshot.campaign, state),
            kind=StepKind.DIRECTION,
            stage=snapshot.campaign.stage,
            direction_stage=state.stage,
            direction_ids=(state.direction_id,),
        )
        for state in snapshot.directions
        if state.stage in DIRECTION_STEP_STAGES
        and not _has_failed_confirmation(snapshot.campaign, state, events, closed_step_ids)
    )


def _build_review_scopes(
    snapshot: CampaignSnapshot, events: Sequence[CampaignEvent], closed_step_ids: frozenset[str]
) -> tuple[StepScope, ...]:
    if snapshot.campaign.stage not in REVIEW_STAGES:
        return ()
    return tuple(
        StepScope(
            step_id=_build_review_step_id(state),
            kind=StepKind.KILL_REVIEW,
            stage=snapshot.campaign.stage,
            direction_stage=state.stage,
            direction_ids=(state.direction_id,),
        )
        for state in snapshot.directions
        if _needs_kill_review(snapshot.campaign, state, events, closed_step_ids)
    )


def _needs_kill_review(
    campaign: CampaignState,
    state: DirectionState,
    events: Sequence[CampaignEvent],
    closed_step_ids: frozenset[str],
) -> bool:
    """A group decision paused it, or its confirmation failed; a verdict closes the review."""
    if state.stage is DirectionStage.CONFIRM:
        return _has_failed_confirmation(campaign, state, events, closed_step_ids)
    if state.stage is not DirectionStage.PAUSED:
        return False
    pausing_event = _find_last_direction_move(events, state.direction_id)
    if pausing_event is None or pausing_event.event_type is not CampaignEventType.PAUSE:
        return False
    return pausing_event.step is not None and is_group_step_id(pausing_event.step)


def _has_failed_confirmation(
    campaign: CampaignState,
    state: DirectionState,
    events: Sequence[CampaignEvent],
    closed_step_ids: frozenset[str],
) -> bool:
    """The Confirm step closed with a decision on this direction that moved nothing."""
    if state.stage is not DirectionStage.CONFIRM:
        return False
    confirm_step_id = _build_direction_step_id(campaign, state)
    if confirm_step_id not in closed_step_ids:
        return False
    return any(
        event.step == confirm_step_id
        and event.direction_id == state.direction_id
        and event.event_type is CampaignEventType.DECISION
        and event.transition is None
        for event in events
    )


def _find_last_direction_move(
    events: Sequence[CampaignEvent], direction_id: str
) -> CampaignEvent | None:
    return next(
        (
            event
            for event in reversed(events)
            if event.direction_id == direction_id and event.transition is not None
        ),
        None,
    )


def _build_direction_step_id(campaign: CampaignState, state: DirectionState) -> str:
    """The direction's own step, or its work in a group step, at its stage and visit."""
    return build_step_id(
        *_to_campaign_parts(campaign), state.direction_id, state.stage, _to_visit_part(state)
    )


def _build_review_step_id(state: DirectionState) -> str:
    """Keyed by the direction's visit alone: a pending review survives a campaign move."""
    return build_step_id(state.direction_id, state.stage, _to_visit_part(state), REVIEW_PART)


def _to_campaign_parts(campaign: CampaignState) -> tuple[str, str]:
    return campaign.stage.value, f"v{dict(campaign.visits)[campaign.stage]}"


def _to_visit_part(state: DirectionState) -> str:
    return f"v{dict(state.visits)[state.stage]}"


def _build_step_slots(
    snapshot: CampaignSnapshot,
    scope: StepScope,
    task_types: Sequence[TaskType],
    outcomes_by_slot: Mapping[tuple[str, int], tuple[_AttemptOutcome, ...]],
    *,
    config: CampaignConfig,
) -> tuple[Slot, ...]:
    return tuple(
        slot
        for work in _build_slot_works(snapshot, scope)
        for slot in _build_indexed_slots(work, task_types, outcomes_by_slot, config)
    )


def _build_slot_works(snapshot: CampaignSnapshot, scope: StepScope) -> tuple[_SlotWork, ...]:
    """The work a step's slots belong to: the step itself, or each member of a group."""
    if scope.kind is not StepKind.GROUP:
        return (_SlotWork(next(iter(scope.direction_ids), None), scope.step_id),)
    return tuple(
        _SlotWork(state.direction_id, _build_direction_step_id(snapshot.campaign, state))
        for state in snapshot.directions
        if state.direction_id in scope.direction_ids
    )


def _build_attempt_outcomes(
    events: Iterable[CampaignEvent],
) -> dict[tuple[str, int], tuple[_AttemptOutcome, ...]]:
    outcomes_by_slot: dict[tuple[str, int], list[_AttemptOutcome]] = {}
    for event in events:
        attempt = _find_result_attempt(event)
        if attempt is not None:
            outcome = _AttemptOutcome(attempt.attempt, attempt.task_id, _is_success(event))
            outcomes_by_slot.setdefault((attempt.work_id, attempt.slot), []).append(outcome)
    return {slot_key: tuple(outcomes) for slot_key, outcomes in outcomes_by_slot.items()}


def _find_result_attempt(event: CampaignEvent) -> TaskAttempt | None:
    if event.event_type not in RESULT_EVENT_TYPES or event.task_id is None:
        return None
    return parse_task_id(event.task_id)


def _is_success(event: CampaignEvent) -> bool:
    is_accepted = event.event_type is CampaignEventType.RESULT_ACCEPTED
    return is_accepted and event.result_status is ResultStatus.SUCCESS


def _build_indexed_slots(
    work: _SlotWork,
    task_types: Sequence[TaskType],
    outcomes_by_slot: Mapping[tuple[str, int], tuple[_AttemptOutcome, ...]],
    config: CampaignConfig,
) -> tuple[Slot, ...]:
    return tuple(
        _build_slot(
            work,
            number,
            task_type,
            outcomes_by_slot.get((work.work_id, number), ()),
            max_attempts=config.tasks[task_type].max_retries + 1,
        )
        for number, task_type in enumerate(task_types, start=1)
    )


def _build_slot(
    work: _SlotWork,
    number: int,
    task_type: TaskType,
    outcomes: Sequence[_AttemptOutcome],
    *,
    max_attempts: int,
) -> Slot:
    attempts_used = max((outcome.attempt for outcome in outcomes), default=0)
    succeeded_task_id = next((outcome.task_id for outcome in outcomes if outcome.is_success), None)
    return Slot(
        number=number,
        task_type=task_type,
        direction_id=work.direction_id,
        work_id=work.work_id,
        attempts_used=attempts_used,
        succeeded_task_id=succeeded_task_id,
        is_exhausted=succeeded_task_id is None and attempts_used >= max_attempts,
        next_task_id=build_task_id(work.work_id, number, attempts_used + 1),
    )
