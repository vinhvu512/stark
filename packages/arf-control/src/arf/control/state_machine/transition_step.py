"""A snapshot change as one repo step: the changed state files and one event per change."""

import dataclasses
from dataclasses import dataclass
from typing import assert_never

from arf.control.repo.git import GitRepo
from arf.control.repo.layout import CAMPAIGN_STATE_FILE, TASKS_FOLDER, to_direction_state_path
from arf.control.repo.step import EventDraft, RepoFile, Step
from arf.control.repo.writer import SavedState
from arf.control.state_machine.campaign_rules import (
    ChangeKind,
    SnapshotChange,
    StateChange,
    build_snapshot_transition,
)
from arf.control.state_machine.snapshot import CampaignSnapshot, to_state_file_content
from arf.control.state_machine.triggers import KillReviewed, Trigger
from arf.schemas.campaign_events import RESULT_EVENT_TYPES, CampaignEvent, CampaignEventType
from arf.schemas.campaign_state import DirectionState
from arf.schemas.ledger import DirectionOpened, KillVerdictRecorded, LedgerEntry
from arf.schemas.tasks.result import ResultStatus
from arf.schemas.tasks.task_types.kill_review import KillReviewOutput, KillReviewResult, KillVerdict
from arf.schemas.violations import SchemaViolation, to_validated_model

# The writer replaces a Ledger entry's event id with its event's id.
UNSET_EVENT_ID = 1


class KillReviewRefusedError(ValueError):
    """The cited review is no accepted kill_review success for that direction; nothing moves."""


@dataclass(frozen=True, kw_only=True)
class CommittedKillReview:
    """A kill review read back from its committed result, and the event that accepted it."""

    trigger: KillReviewed
    accepted_event_id: int
    review: KillReviewOutput


@dataclass(frozen=True, kw_only=True)
class TransitionStep:
    """The change a trigger makes, and the step that saves it."""

    change: SnapshotChange
    step: Step


def read_transition_step(
    git: GitRepo, saved: SavedState, snapshot: CampaignSnapshot, trigger: Trigger
) -> TransitionStep:
    """Return the change `trigger` makes to `snapshot` and the step that saves it.

    A kill review's verdict is read from its result committed at `saved.head`. Raises
    IllegalTransitionError when the machines refuse, KillReviewRefusedError on an unusable review.
    """
    kill_review = (
        read_kill_review(git, saved, trigger) if isinstance(trigger, KillReviewed) else None
    )
    verdict = None if kill_review is None else kill_review.review.verdict
    change = build_snapshot_transition(snapshot, trigger, verdict=verdict)
    return TransitionStep(
        change=change, step=build_transition_step(change, kill_review=kill_review)
    )


def read_kill_review(git: GitRepo, saved: SavedState, trigger: KillReviewed) -> CommittedKillReview:
    """Return the review `trigger` cites, read from `tasks/<id>/result.json` at `saved.head`.

    Raises KillReviewRefusedError when the result is missing, not an accepted success, not a
    kill review, or for another direction.
    """
    accepted_event = _get_accepted_review_event(saved.events, trigger)
    result_path = f"{TASKS_FOLDER}/{trigger.review_task_id}/result.json"
    review = _to_kill_review_output(git.read_file_at(saved.head, result_path), result_path)
    return CommittedKillReview(
        trigger=trigger, accepted_event_id=accepted_event.event_id, review=review
    )


def build_transition_step(
    change: SnapshotChange, *, kill_review: CommittedKillReview | None = None
) -> Step:
    """Return the step saving `change`: each moved state file, then one event per change.

    `kill_review` is required exactly when the change answers the review it cites; its verdict
    becomes a `kill_verdict` Ledger entry. Raises ValueError on a review that does not fit.
    """
    cited_trigger = change.trigger if isinstance(change.trigger, KillReviewed) else None
    given_trigger = None if kill_review is None else kill_review.trigger
    if given_trigger != cited_trigger:
        raise ValueError("kill_review: give exactly the review the trigger cites")
    return Step(
        files=tuple(
            _to_state_file(change.snapshot, state_change)
            for state_change in change.changes
            if state_change.transition is not None
        ),
        events=tuple(
            _build_event_draft(change.snapshot, state_change, kill_review)
            for state_change in change.changes
        ),
    )


def _get_accepted_review_event(
    events: tuple[CampaignEvent, ...], trigger: KillReviewed
) -> CampaignEvent:
    task_id = trigger.review_task_id
    result_event = next(
        (
            event
            for event in events
            if event.event_type in RESULT_EVENT_TYPES and event.task_id == task_id
        ),
        None,
    )
    if result_event is None:
        raise KillReviewRefusedError(f"kill review {task_id}: no committed result")
    is_accepted = result_event.event_type is CampaignEventType.RESULT_ACCEPTED
    if not is_accepted or result_event.result_status is not ResultStatus.SUCCESS:
        detail = f"{result_event.event_type} with status {result_event.result_status}"
        raise KillReviewRefusedError(f"kill review {task_id}: {detail}, not an accepted success")
    if result_event.direction_id != trigger.direction_id:
        detail = f"reviews {result_event.direction_id}, not {trigger.direction_id}"
        raise KillReviewRefusedError(f"kill review {task_id}: {detail}")
    return result_event


def _to_kill_review_output(raw_result: bytes | None, result_path: str) -> KillReviewOutput:
    if raw_result is None:
        raise KillReviewRefusedError(f"{result_path}: not committed")
    try:
        review_result = to_validated_model(KillReviewResult, raw_result)
    except SchemaViolation as violation:
        detail = "; ".join(violation.errors)
        raise KillReviewRefusedError(f"{result_path}: not a kill review: {detail}") from None
    if review_result.output is None:
        raise KillReviewRefusedError(f"{result_path}: holds no verdict")
    return review_result.output


def _to_state_file(snapshot: CampaignSnapshot, state_change: StateChange) -> RepoFile:
    if state_change.direction_id is None:
        return RepoFile(CAMPAIGN_STATE_FILE, to_state_file_content(snapshot.campaign))
    direction = _get_changed_direction(snapshot, state_change)
    return RepoFile(
        to_direction_state_path(direction.direction_id), to_state_file_content(direction)
    )


def _build_event_draft(
    snapshot: CampaignSnapshot,
    state_change: StateChange,
    kill_review: CommittedKillReview | None,
) -> EventDraft:
    draft = EventDraft(
        event_type=_to_event_type(state_change.kind),
        direction_id=state_change.direction_id,
        reason=state_change.reason,
        transition=state_change.transition,
        ledger_entries=_build_opened_entries(snapshot, state_change),
    )
    if kill_review is None or state_change.direction_id != kill_review.trigger.direction_id:
        return draft
    return _build_reviewed_draft(draft, state_change, kill_review)


def _build_opened_entries(
    snapshot: CampaignSnapshot, state_change: StateChange
) -> tuple[LedgerEntry, ...]:
    if state_change.kind is not ChangeKind.OPENED:
        return ()
    direction = _get_changed_direction(snapshot, state_change)
    opened = DirectionOpened(
        kind="direction_opened",
        event_id=UNSET_EVENT_ID,
        direction_id=direction.direction_id,
        idea=direction.idea,
    )
    return (opened,)


def _build_reviewed_draft(
    draft: EventDraft, state_change: StateChange, kill_review: CommittedKillReview
) -> EventDraft:
    """The reviewed direction's event cites the accepted result and records its verdict."""
    review = kill_review.review
    if (state_change.kind is ChangeKind.KILL) != (review.verdict is KillVerdict.KILL):
        raise ValueError(f"a {state_change.kind} change does not follow a {review.verdict} verdict")
    verdict_entry = KillVerdictRecorded(
        kind="kill_verdict",
        event_id=UNSET_EVENT_ID,
        direction_id=kill_review.trigger.direction_id,
        trigger=kill_review.trigger.review_trigger,
        verdict=review.verdict,
        reason=review.reason,
        evidence=review.evidence,
    )
    return dataclasses.replace(
        draft,
        reason=f"{state_change.reason}: {review.reason}",
        evidence=review.evidence,
        parent_id=kill_review.accepted_event_id,
        ledger_entries=(*draft.ledger_entries, verdict_entry),
    )


def _get_changed_direction(snapshot: CampaignSnapshot, state_change: StateChange) -> DirectionState:
    direction_id = state_change.direction_id
    direction = None if direction_id is None else snapshot.find_direction(direction_id)
    if direction is None:
        raise ValueError(f"the changed direction {direction_id} is not in the snapshot")
    return direction


def _to_event_type(kind: ChangeKind) -> CampaignEventType:
    match kind:
        case (
            ChangeKind.OPENED
            | ChangeKind.CAMPAIGN_DECISION
            | ChangeKind.RERUN
            | ChangeKind.VERDICT_KEPT
            | ChangeKind.CONFIRMATION_FAILED
        ):
            return CampaignEventType.DECISION
        case ChangeKind.CAMPAIGN_GATE:
            return CampaignEventType.GATE
        case ChangeKind.PROMOTION:
            return CampaignEventType.PROMOTION
        case ChangeKind.PAUSE:
            return CampaignEventType.PAUSE
        case ChangeKind.RESUME:
            return CampaignEventType.RESUME
        case ChangeKind.KILL:
            return CampaignEventType.KILL
        case _:
            assert_never(kind)
