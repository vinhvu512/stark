"""Cross-level rules: apply one trigger to the whole snapshot, as one ordered list of changes."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import assert_never

from arf.control.state_machine.campaign import (
    CampaignCause,
    IllegalTransitionError,
    build_campaign_transition,
    build_caused_campaign_transition,
)
from arf.control.state_machine.direction import (
    PAUSABLE_STAGES,
    DirectionCause,
    build_caused_direction_transition,
    get_direction_cause,
)
from arf.control.state_machine.snapshot import CampaignSnapshot
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    AuditFinding,
    AuditOutcome,
    BudgetSpent,
    CampaignTrigger,
    ConfirmationFailed,
    ConfirmationHeld,
    ContractReady,
    DirectionTrigger,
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
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
    Transition,
    TransitionLevel,
)
from arf.schemas.ledger import IdeaKey
from arf.schemas.tasks.task_types.kill_review import KillVerdict


class ChangeKind(StrEnum):
    """What one change is; each kind maps to exactly one campaign event type.

    Opened, rerun, verdict kept and confirmation failed are `decision` events; the last two carry
    no transition. A campaign move is `decision` or `gate`; the rest share their event's name.
    """

    OPENED = "opened"
    CAMPAIGN_DECISION = "campaign_decision"
    CAMPAIGN_GATE = "campaign_gate"
    PROMOTION = "promotion"
    PAUSE = "pause"
    RESUME = "resume"
    KILL = "kill"
    RERUN = "rerun"
    VERDICT_KEPT = "verdict_kept"
    CONFIRMATION_FAILED = "confirmation_failed"


@dataclass(frozen=True, kw_only=True)
class StateChange:
    """One change to save as one event; `transition` is None only when nothing moved.

    `direction_id` is None exactly for a campaign move.
    """

    kind: ChangeKind
    direction_id: str | None
    transition: Transition | None
    reason: str


@dataclass(frozen=True, kw_only=True)
class SnapshotChange:
    """The snapshot after `trigger`, and its changes: the campaign move first, then the
    directions sorted by id.
    """

    snapshot: CampaignSnapshot
    changes: tuple[StateChange, ...]
    trigger: Trigger


@dataclass(frozen=True)
class _DirectionMove:
    state: DirectionState
    change: StateChange


_DIRECTION_CHANGE_KINDS: Mapping[DirectionCause, ChangeKind] = MappingProxyType(
    {
        DirectionCause.ALLOCATED: ChangeKind.PROMOTION,
        DirectionCause.PROMOTED: ChangeKind.PROMOTION,
        DirectionCause.NOT_PROMOTED: ChangeKind.PAUSE,
        DirectionCause.LEADER_FAILED: ChangeKind.RESUME,
        DirectionCause.KILLED: ChangeKind.KILL,
        DirectionCause.KEPT: ChangeKind.VERDICT_KEPT,
        DirectionCause.SEEDS_PASSED: ChangeKind.PROMOTION,
        DirectionCause.CONFIRMATION_HELD: ChangeKind.PROMOTION,
        DirectionCause.CONFIRMATION_FAILED: ChangeKind.CONFIRMATION_FAILED,
        DirectionCause.INFRASTRUCTURE_FAILED: ChangeKind.PAUSE,
        DirectionCause.OTHER_WON: ChangeKind.PAUSE,
        DirectionCause.AUDIT_RERUN: ChangeKind.RERUN,
    }
)
WINNER_STAGES = frozenset({CampaignStage.WRITING, CampaignStage.AUDIT, CampaignStage.AWAITING_G2})
_KILL_REVIEW_STAGES = WINNER_STAGES | {CampaignStage.PORTFOLIO}
_DIRECTION_ID_PATTERN = re.compile(r"d(\d+)")


def build_snapshot_transition(
    snapshot: CampaignSnapshot, trigger: Trigger, *, verdict: KillVerdict | None = None
) -> SnapshotChange:
    """Return the snapshot after `trigger` and the changes that lead there.

    `verdict` is the committed kill review's verdict, required for KillReviewed only. Raises
    IllegalTransitionError when a level refuses the trigger or the result would break a rule.
    """
    campaign_state, direction_moves = _build_moves(snapshot, trigger, verdict=verdict)
    sorted_moves = sorted(direction_moves, key=lambda move: move.state.direction_id)
    moved_snapshot = _build_moved_snapshot(snapshot, campaign_state, sorted_moves)
    problem = find_snapshot_problem(moved_snapshot)
    if problem is not None:
        raise IllegalTransitionError(snapshot.campaign.stage, trigger, detail=problem)
    campaign_changes = _build_campaign_changes(snapshot.campaign, campaign_state, trigger)
    return SnapshotChange(
        snapshot=moved_snapshot,
        changes=(*campaign_changes, *(move.change for move in sorted_moves)),
        trigger=trigger,
    )


def find_snapshot_problem(snapshot: CampaignSnapshot) -> str | None:
    """Return the cross-level rule `snapshot` breaks, or None.

    At most one direction is Won, and Writing, Audit and Awaiting G2 need exactly one.
    """
    won_ids = [state.direction_id for state in snapshot.directions if _is_won(state)]
    if len(won_ids) > 1:
        return f"more than one direction won: {won_ids}"
    if snapshot.campaign.stage in WINNER_STAGES and len(won_ids) != 1:
        return f"{snapshot.campaign.stage} needs exactly one won direction"
    return None


def _build_moves(
    snapshot: CampaignSnapshot, trigger: Trigger, *, verdict: KillVerdict | None
) -> tuple[CampaignState, tuple[_DirectionMove, ...]]:
    match trigger:
        case (
            ContractReady()
            | ShortlistReady()
            | ExploreExhausted()
            | ShortlistDry()
            | BudgetSpent()
            | DraftComplete()
            | GateDecision()
            | ShortlistApproved()
            | AuditFinding()
        ):
            if verdict is not None:
                raise ValueError(f"a verdict comes only with a kill review, not {trigger!r}")
            return _build_campaign_trigger_moves(snapshot, trigger)
        case (
            ResourcesAllocated()
            | AllocatorDecision()
            | LeaderFailed()
            | KillReviewed()
            | SeedsPassed()
            | ConfirmationHeld()
            | ConfirmationFailed()
            | InfrastructureFailed()
        ):
            return _build_direction_trigger_moves(snapshot, trigger, verdict=verdict)
        case _:
            assert_never(trigger)


def _build_campaign_trigger_moves(
    snapshot: CampaignSnapshot, trigger: CampaignTrigger
) -> tuple[CampaignState, tuple[_DirectionMove, ...]]:
    campaign_state = build_campaign_transition(snapshot.campaign, trigger)
    if isinstance(trigger, ShortlistApproved):
        return campaign_state, _build_opening_moves(snapshot, trigger)
    if isinstance(trigger, AuditFinding) and trigger.kind is AuditOutcome.RERUN:
        return campaign_state, (_build_rerun_move(snapshot, trigger),)
    return campaign_state, ()


def _build_opening_moves(
    snapshot: CampaignSnapshot, trigger: ShortlistApproved
) -> tuple[_DirectionMove, ...]:
    opened_ideas = [state.idea for state in snapshot.directions]
    reopened_ideas = [idea for idea in trigger.ideas if idea in opened_ideas]
    if reopened_ideas:
        detail = f"idea {reopened_ideas[0]} already has a direction"
        raise IllegalTransitionError(snapshot.campaign.stage, trigger, detail=detail)
    first_number = _calculate_next_direction_number(snapshot)
    return tuple(
        _build_opening_move(f"d{number:03d}", idea, trigger.reason)
        for number, idea in enumerate(trigger.ideas, start=first_number)
    )


def _calculate_next_direction_number(snapshot: CampaignSnapshot) -> int:
    """One past the highest minted id; raise ValueError on an id the controller did not mint."""
    numbers = [_to_direction_number(state.direction_id) for state in snapshot.directions]
    return max(numbers, default=0) + 1


def _to_direction_number(direction_id: str) -> int:
    id_match = _DIRECTION_ID_PATTERN.fullmatch(direction_id)
    if id_match is None:
        raise ValueError(f"direction id {direction_id!r} was not minted as d<number>")
    return int(id_match.group(1))


def _build_opening_move(direction_id: str, idea: IdeaKey, reason: str) -> _DirectionMove:
    proposed = DirectionStage.PROPOSED
    opened_state = DirectionState(
        direction_id=direction_id, idea=idea, stage=proposed, visits=((proposed, 1),)
    )
    transition = Transition(level=TransitionLevel.DIRECTION, from_state=None, to_state=proposed)
    opening_change = StateChange(
        kind=ChangeKind.OPENED, direction_id=direction_id, transition=transition, reason=reason
    )
    return _DirectionMove(opened_state, opening_change)


def _build_rerun_move(snapshot: CampaignSnapshot, trigger: AuditFinding) -> _DirectionMove:
    winner = next((state for state in snapshot.directions if _is_won(state)), None)
    if winner is None:
        raise IllegalTransitionError(snapshot.campaign.stage, trigger, detail="no won direction")
    return _build_direction_move(winner, DirectionCause.AUDIT_RERUN, trigger, trigger.reason)


def _build_direction_trigger_moves(
    snapshot: CampaignSnapshot, trigger: DirectionTrigger, *, verdict: KillVerdict | None
) -> tuple[CampaignState, tuple[_DirectionMove, ...]]:
    _assert_campaign_accepts(snapshot.campaign.stage, trigger)
    if isinstance(trigger, AllocatorDecision):
        _assert_decision_covers_level(snapshot, trigger)
    reason = _to_trigger_reason(trigger)
    triggered_moves = tuple(
        _build_triggered_move(
            _get_direction(snapshot, direction_id, trigger), trigger, reason, verdict=verdict
        )
        for direction_id in _to_direction_ids(trigger)
    )
    return _build_cross_level_moves(snapshot, trigger, triggered_moves)


def _assert_campaign_accepts(stage: CampaignStage, trigger: DirectionTrigger) -> None:
    """Directions move only in Portfolio; a kill review may also reach the winner after it."""
    accepting_stages = (
        _KILL_REVIEW_STAGES if isinstance(trigger, KillReviewed) else {CampaignStage.PORTFOLIO}
    )
    if stage not in accepting_stages:
        raise IllegalTransitionError(stage, trigger, detail="directions do not move now")


def _assert_decision_covers_level(snapshot: CampaignSnapshot, decision: AllocatorDecision) -> None:
    level_ids = frozenset(
        state.direction_id for state in snapshot.directions if state.stage is decision.level
    )
    if decision.promoted | decision.paused != level_ids:
        detail = f"must decide for exactly {sorted(level_ids)} at {decision.level}"
        raise IllegalTransitionError(snapshot.campaign.stage, decision, detail=detail)


def _get_direction(
    snapshot: CampaignSnapshot, direction_id: str, trigger: DirectionTrigger
) -> DirectionState:
    direction = snapshot.find_direction(direction_id)
    if direction is None:
        detail = f"no direction {direction_id}"
        raise IllegalTransitionError(snapshot.campaign.stage, trigger, detail=detail)
    return direction


def _to_direction_ids(trigger: DirectionTrigger) -> tuple[str, ...]:
    match trigger:
        case AllocatorDecision():
            return tuple(sorted(trigger.promoted | trigger.paused))
        case LeaderFailed():
            return tuple(sorted(trigger.direction_ids))
        case (
            ResourcesAllocated()
            | KillReviewed()
            | SeedsPassed()
            | ConfirmationHeld()
            | ConfirmationFailed()
            | InfrastructureFailed()
        ):
            return (trigger.direction_id,)
        case _:
            assert_never(trigger)


def _build_triggered_move(
    before: DirectionState, trigger: DirectionTrigger, reason: str, *, verdict: KillVerdict | None
) -> _DirectionMove:
    cause = get_direction_cause(before, trigger, verdict=verdict)
    return _build_direction_move(before, cause, trigger, reason)


def _build_cross_level_moves(
    snapshot: CampaignSnapshot, trigger: DirectionTrigger, moves: tuple[_DirectionMove, ...]
) -> tuple[CampaignState, tuple[_DirectionMove, ...]]:
    """A win pauses the others and starts Writing; a killed winner sends the campaign back."""
    winner = next((move.state for move in moves if _is_win(move.change)), None)
    if winner is not None:
        return _build_win_moves(snapshot, trigger, winner, moves)
    if not any(_is_winner_kill(move.change) for move in moves):
        return snapshot.campaign, moves
    killed_campaign = build_caused_campaign_transition(
        snapshot.campaign, CampaignCause.WINNER_KILLED, trigger
    )
    return killed_campaign, moves


def _build_win_moves(
    snapshot: CampaignSnapshot,
    trigger: DirectionTrigger,
    winner: DirectionState,
    moves: tuple[_DirectionMove, ...],
) -> tuple[CampaignState, tuple[_DirectionMove, ...]]:
    reason = f"{winner.direction_id} won: {_to_trigger_reason(trigger)}"
    paused_moves = tuple(
        _build_direction_move(state, DirectionCause.OTHER_WON, trigger, reason)
        for state in snapshot.directions
        if state.direction_id != winner.direction_id and state.stage in PAUSABLE_STAGES
    )
    won_campaign = build_caused_campaign_transition(
        snapshot.campaign, CampaignCause.DIRECTION_WON, trigger
    )
    return won_campaign, (*moves, *paused_moves)


def _build_direction_move(
    before: DirectionState, cause: DirectionCause, trigger: Trigger, reason: str
) -> _DirectionMove:
    after = build_caused_direction_transition(before, cause, trigger)
    transition = _find_direction_transition(before, after)
    change_kind = _to_direction_change_kind(cause, has_moved=transition is not None)
    direction_change = StateChange(
        kind=change_kind,
        direction_id=before.direction_id,
        transition=transition,
        reason=reason,
    )
    return _DirectionMove(after, direction_change)


def _find_direction_transition(before: DirectionState, after: DirectionState) -> Transition | None:
    if after.stage is before.stage:
        return None
    return Transition(
        level=TransitionLevel.DIRECTION,
        from_state=before.stage,
        to_state=after.stage,
        paused_at=after.paused_at,
    )


def _to_direction_change_kind(cause: DirectionCause, *, has_moved: bool) -> ChangeKind:
    """A keep that moves is the Confirm → Paused row; any other keep moves nothing."""
    if cause is DirectionCause.KEPT and has_moved:
        return ChangeKind.PAUSE
    return _DIRECTION_CHANGE_KINDS[cause]


def _build_campaign_changes(
    before: CampaignState, after: CampaignState, trigger: Trigger
) -> tuple[StateChange, ...]:
    if after == before:
        return ()
    is_gate = isinstance(trigger, GateDecision | ShortlistApproved)
    change_kind = ChangeKind.CAMPAIGN_GATE if is_gate else ChangeKind.CAMPAIGN_DECISION
    transition = Transition(
        level=TransitionLevel.CAMPAIGN, from_state=before.stage, to_state=after.stage
    )
    campaign_change = StateChange(
        kind=change_kind,
        direction_id=None,
        transition=transition,
        reason=_to_trigger_reason(trigger),
    )
    return (campaign_change,)


def _build_moved_snapshot(
    snapshot: CampaignSnapshot, campaign_state: CampaignState, moves: Iterable[_DirectionMove]
) -> CampaignSnapshot:
    states_by_id = {state.direction_id: state for state in snapshot.directions}
    moved_states_by_id = states_by_id | {move.state.direction_id: move.state for move in moves}
    return CampaignSnapshot(
        campaign=campaign_state,
        directions=tuple(moved_states_by_id[key] for key in sorted(moved_states_by_id)),
    )


def _to_trigger_reason(trigger: Trigger) -> str:
    """A kill review's own reason lives in its committed result; this names the review."""
    if isinstance(trigger, KillReviewed):
        review = f"kill review {trigger.review_task_id} ({trigger.review_trigger})"
        return f"{review} of {trigger.direction_id}"
    return trigger.reason


def _is_won(state: DirectionState) -> bool:
    return state.stage is DirectionStage.WON


def _is_win(change: StateChange) -> bool:
    return change.transition is not None and change.transition.to_state is DirectionStage.WON


def _is_winner_kill(change: StateChange) -> bool:
    if change.transition is None:
        return False
    is_from_won = change.transition.from_state is DirectionStage.WON
    return is_from_won and change.transition.to_state is DirectionStage.KILLED
