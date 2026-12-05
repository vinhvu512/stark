"""The direction state machine of SD §4.1, plus the rows it implies for a win and an audit rerun."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import assert_never

from arf.control.state_machine.campaign import IllegalTransitionError, build_visits_with_entry
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    ConfirmationFailed,
    ConfirmationHeld,
    DirectionTrigger,
    InfrastructureFailed,
    KillReviewed,
    LeaderFailed,
    ReasonedDirectionTrigger,
    ResourcesAllocated,
    SeedsPassed,
)
from arf.schemas.campaign_state import (
    LADDER_STAGES,
    DirectionStage,
    DirectionState,
    ResumableStage,
)
from arf.schemas.tasks.task_types.kill_review import KillVerdict


class DirectionCause(StrEnum):
    """Why a direction moves; the last two come from the campaign rules, never from a trigger."""

    ALLOCATED = "allocated"
    PROMOTED = "promoted"
    NOT_PROMOTED = "not_promoted"
    LEADER_FAILED = "leader_failed"
    KILLED = "killed"
    KEPT = "kept"
    SEEDS_PASSED = "seeds_passed"
    CONFIRMATION_HELD = "confirmation_held"
    CONFIRMATION_FAILED = "confirmation_failed"
    INFRASTRUCTURE_FAILED = "infrastructure_failed"
    OTHER_WON = "other_won"
    AUDIT_RERUN = "audit_rerun"


_Stage = DirectionStage
_Cause = DirectionCause
_NEXT_LEVELS = {_Stage.PROBE: _Stage.SUBSET, _Stage.SUBSET: _Stage.FULL, _Stage.FULL: _Stage.SEEDS}
PAUSABLE_STAGES = frozenset({*LADDER_STAGES, _Stage.CONFIRM})
_LIVE_STAGES = frozenset(_Stage) - {_Stage.KILLED}
# Every row but a resume, whose target is the stage the pause stopped at. A row whose target is
# its source records the cause without moving: a keep verdict, or a failed confirmation.
DIRECTION_TRANSITIONS: Mapping[tuple[DirectionStage, DirectionCause], DirectionStage] = (
    MappingProxyType(
        {
            (_Stage.PROPOSED, _Cause.ALLOCATED): _Stage.PROBE,
            **{(level, _Cause.PROMOTED): to_level for level, to_level in _NEXT_LEVELS.items()},
            **{(level, _Cause.NOT_PROMOTED): _Stage.PAUSED for level in LADDER_STAGES},
            **{(stage, _Cause.KILLED): _Stage.KILLED for stage in _LIVE_STAGES},
            **{(stage, _Cause.KEPT): stage for stage in _LIVE_STAGES - {_Stage.CONFIRM}},
            (_Stage.CONFIRM, _Cause.KEPT): _Stage.PAUSED,
            (_Stage.SEEDS, _Cause.SEEDS_PASSED): _Stage.CONFIRM,
            (_Stage.CONFIRM, _Cause.CONFIRMATION_HELD): _Stage.WON,
            (_Stage.CONFIRM, _Cause.CONFIRMATION_FAILED): _Stage.CONFIRM,
            **{(stage, _Cause.INFRASTRUCTURE_FAILED): _Stage.PAUSED for stage in PAUSABLE_STAGES},
            **{(stage, _Cause.OTHER_WON): _Stage.PAUSED for stage in PAUSABLE_STAGES},
            (_Stage.WON, _Cause.AUDIT_RERUN): _Stage.CONFIRM,
        }
    )
)

# Every (from, to) pair a direction transition may record but a resume, which returns a paused
# direction to its `paused_at`; a row that records without moving writes no transition.
DIRECTION_MOVES: frozenset[tuple[DirectionStage, DirectionStage]] = frozenset(
    (from_stage, to_stage)
    for (from_stage, _), to_stage in DIRECTION_TRANSITIONS.items()
    if to_stage is not from_stage
)


def build_direction_transition(
    state: DirectionState, trigger: DirectionTrigger, *, verdict: KillVerdict | None = None
) -> DirectionState:
    """Return the state `trigger` moves the direction to; `state` itself when nothing moves.

    `verdict` is the committed kill review's verdict, required for KillReviewed and refused
    otherwise (ValueError). Raises IllegalTransitionError when the trigger is not for this
    direction at its stage, or when no row matches.
    """
    cause = get_direction_cause(state, trigger, verdict=verdict)
    return build_caused_direction_transition(state, cause, trigger)


def build_caused_direction_transition(
    state: DirectionState, cause: DirectionCause, trigger: object
) -> DirectionState:
    """Return the state `cause` moves the direction to, one visit added; `trigger` names the error.

    Returns `state` itself for a row that records without moving. Raises IllegalTransitionError
    when no row starts at the current stage with `cause`.
    """
    to_stage = _find_to_stage(state, cause)
    if to_stage is None:
        raise IllegalTransitionError(state.stage, trigger, detail=f"in {state.direction_id}")
    if to_stage is state.stage:
        return state
    paused_at = to_resumable_stage(state.stage) if to_stage is _Stage.PAUSED else None
    return DirectionState(
        direction_id=state.direction_id,
        idea=state.idea,
        stage=to_stage,
        paused_at=paused_at,
        visits=build_visits_with_entry(state.visits, to_stage),
    )


def is_trigger_for_direction(state: DirectionState, trigger: DirectionTrigger) -> bool:
    """Return whether `trigger` names this direction; an allocator decision also names its level."""
    match trigger:
        case AllocatorDecision():
            is_named = state.direction_id in trigger.promoted | trigger.paused
            return is_named and state.stage is trigger.level
        case LeaderFailed():
            return state.direction_id in trigger.direction_ids
        case (
            ResourcesAllocated()
            | KillReviewed()
            | SeedsPassed()
            | ConfirmationHeld()
            | ConfirmationFailed()
            | InfrastructureFailed()
        ):
            return state.direction_id == trigger.direction_id
        case _:
            assert_never(trigger)


def get_direction_cause(
    state: DirectionState, trigger: DirectionTrigger, *, verdict: KillVerdict | None
) -> DirectionCause:
    """Return the cause `trigger` stands for in this direction.

    Raises IllegalTransitionError when the trigger is not for this direction at its stage, and
    ValueError when `verdict` is missing for a kill review or given for any other trigger.
    """
    if not is_trigger_for_direction(state, trigger):
        raise IllegalTransitionError(state.stage, trigger, detail=f"not for {state.direction_id}")
    if isinstance(trigger, KillReviewed):
        return _to_verdict_cause(verdict)
    if verdict is not None:
        raise ValueError(f"a verdict comes only with a kill review, not {trigger!r}")
    return _to_trigger_cause(state, trigger)


def _to_trigger_cause(state: DirectionState, trigger: ReasonedDirectionTrigger) -> DirectionCause:
    match trigger:
        case ResourcesAllocated():
            return _Cause.ALLOCATED
        case AllocatorDecision():
            is_promoted = state.direction_id in trigger.promoted
            return _Cause.PROMOTED if is_promoted else _Cause.NOT_PROMOTED
        case LeaderFailed():
            return _Cause.LEADER_FAILED
        case SeedsPassed():
            return _Cause.SEEDS_PASSED
        case ConfirmationHeld():
            return _Cause.CONFIRMATION_HELD
        case ConfirmationFailed():
            return _Cause.CONFIRMATION_FAILED
        case InfrastructureFailed():
            return _Cause.INFRASTRUCTURE_FAILED
        case _:
            assert_never(trigger)


def to_resumable_stage(stage: DirectionStage) -> ResumableStage:
    """Return `stage` as a stage a pause can stop at; raise ValueError for any other stage."""
    match stage:
        case _Stage.PROBE | _Stage.SUBSET | _Stage.FULL | _Stage.SEEDS | _Stage.CONFIRM:
            return stage
        case _Stage.PROPOSED | _Stage.WON | _Stage.PAUSED | _Stage.KILLED:
            raise ValueError(f"a direction cannot pause at {stage}")
        case _:
            assert_never(stage)


def _to_verdict_cause(verdict: KillVerdict | None) -> DirectionCause:
    match verdict:
        case KillVerdict.KILL:
            return _Cause.KILLED
        case KillVerdict.KEEP:
            return _Cause.KEPT
        case None:
            raise ValueError("a kill review needs the verdict of its committed result")
        case _:
            assert_never(verdict)


def _find_to_stage(state: DirectionState, cause: DirectionCause) -> DirectionStage | None:
    if cause is _Cause.LEADER_FAILED:
        return state.paused_at
    return DIRECTION_TRANSITIONS.get((state.stage, cause))
