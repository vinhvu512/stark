"""The whole state at one commit: the campaign and every direction, replayed from the events."""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import assert_never

from arf.control.repo.git import GitRepo
from arf.control.repo.layout import (
    CAMPAIGN_STATE_FILE,
    EVENT_LOG,
    LEDGER_FILE,
    is_state_path,
    to_direction_state_path,
)
from arf.control.repo.logs import CorruptRepoError, to_events, to_ledger_entries
from arf.control.state_machine.campaign import CAMPAIGN_MOVES, build_visits_with_entry
from arf.control.state_machine.direction import DIRECTION_MOVES
from arf.schemas.campaign_events import CampaignEvent
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
    Transition,
    TransitionLevel,
)
from arf.schemas.ledger import DirectionOpened, IdeaKey, LedgerEntry

WINNER_STAGES = frozenset({CampaignStage.WRITING, CampaignStage.AUDIT, CampaignStage.AWAITING_G2})


@dataclass(frozen=True)
class CampaignSnapshot:
    """The campaign state and the directions, sorted by id; raises ValueError on an unsorted or
    repeated id. The winner is the direction whose stage is Won.
    """

    campaign: CampaignState
    directions: tuple[DirectionState, ...] = ()

    def __post_init__(self) -> None:
        direction_ids = [direction.direction_id for direction in self.directions]
        if direction_ids != sorted(set(direction_ids)):
            raise ValueError("directions: must be sorted by id, each id once")

    def find_direction(self, direction_id: str) -> DirectionState | None:
        """Return the direction with this id, or None."""
        return next(
            (state for state in self.directions if state.direction_id == direction_id), None
        )


def build_starting_snapshot() -> CampaignSnapshot:
    """Return the one starting state: Intake at visit 1, no directions."""
    starting_campaign = CampaignState(
        stage=CampaignStage.INTAKE, visits=((CampaignStage.INTAKE, 1),)
    )
    return CampaignSnapshot(campaign=starting_campaign)


def build_snapshot_from_events(
    events: Iterable[CampaignEvent], ledger_entries: Sequence[LedgerEntry]
) -> CampaignSnapshot:
    """Return the state the events' transitions lead to from the starting state.

    Each opened direction takes its idea from the `direction_opened` entry of its event. Raises
    CorruptRepoError naming the first transition that does not start where the replay stands or
    that no table row allows, or the cross-level rule the replayed state breaks.
    """
    opened_ideas = {
        (entry.event_id, entry.direction_id): entry.idea
        for entry in ledger_entries
        if isinstance(entry, DirectionOpened)
    }
    snapshot = build_starting_snapshot()
    for event in events:
        snapshot = _build_replayed_snapshot(snapshot, event, opened_ideas)
    problem = find_snapshot_problem(snapshot)
    if problem is not None:
        raise CorruptRepoError((f"events: the replayed state breaks a rule: {problem}",))
    return snapshot


def find_snapshot_problem(snapshot: CampaignSnapshot) -> str | None:
    """Return the cross-level rule `snapshot` breaks, or None.

    At most one direction is Won, and Writing, Audit and Awaiting G2 need exactly one.
    """
    won_ids = [
        state.direction_id for state in snapshot.directions if state.stage is DirectionStage.WON
    ]
    if len(won_ids) > 1:
        return f"more than one direction won: {won_ids}"
    if snapshot.campaign.stage in WINNER_STAGES and len(won_ids) != 1:
        return f"{snapshot.campaign.stage} needs exactly one won direction"
    return None


def to_state_file_content(state: CampaignState | DirectionState) -> bytes:
    """Return a state file's canonical bytes: one state always gives the same bytes."""
    state_json = json.dumps(state.model_dump(mode="json"), sort_keys=True, indent=2)
    return f"{state_json}\n".encode("ascii")


def build_state_files(snapshot: CampaignSnapshot) -> dict[str, bytes]:
    """Return every state file `snapshot` stands for, by path; the starting state has none."""
    if snapshot == build_starting_snapshot():
        return {}
    direction_files = {
        to_direction_state_path(state.direction_id): to_state_file_content(state)
        for state in snapshot.directions
    }
    return {CAMPAIGN_STATE_FILE: to_state_file_content(snapshot.campaign), **direction_files}


def read_state_files(git: GitRepo, commit: str) -> dict[str, bytes]:
    """Return the campaign's and the directions' state files at `commit`, by path."""
    state_paths = sorted(path for path in git.read_tracked_paths(commit) if is_state_path(path))
    return {path: git.read_file_at(commit, path) or b"" for path in state_paths}


def find_state_file_problems(
    snapshot: CampaignSnapshot, state_files: Mapping[str, bytes]
) -> tuple[str, ...]:
    """Return one problem per state file that is not the canonical file of `snapshot`."""
    expected_files = build_state_files(snapshot)
    return tuple(
        f"{path}: does not match the replayed transitions"
        for path in sorted(expected_files.keys() | state_files.keys())
        if expected_files.get(path) != state_files.get(path)
    )


def read_snapshot(git: GitRepo, commit: str) -> CampaignSnapshot:
    """Return the replay of the transitions at `commit`.

    Raises CorruptRepoError when a log cannot be read, a transition does not apply, or a state
    file disagrees with the replay.
    """
    events = to_events(git.read_file_at(commit, EVENT_LOG) or b"")
    ledger_entries = to_ledger_entries(git.read_file_at(commit, LEDGER_FILE) or b"")
    snapshot = build_snapshot_from_events(events, ledger_entries)
    problems = find_state_file_problems(snapshot, read_state_files(git, commit))
    if problems:
        raise CorruptRepoError(problems)
    return snapshot


def _build_replayed_snapshot(
    snapshot: CampaignSnapshot,
    event: CampaignEvent,
    opened_ideas: Mapping[tuple[int, str], IdeaKey],
) -> CampaignSnapshot:
    transition = event.transition
    if transition is None:
        return snapshot
    match transition.level:
        case TransitionLevel.CAMPAIGN:
            moved_campaign = _build_replayed_campaign(snapshot.campaign, event.event_id, transition)
            return CampaignSnapshot(campaign=moved_campaign, directions=snapshot.directions)
        case TransitionLevel.DIRECTION:
            moved_direction = _build_replayed_direction(snapshot, event, transition, opened_ideas)
            return _build_snapshot_with_direction(snapshot, moved_direction)
        case _:
            assert_never(transition.level)


def _build_replayed_campaign(
    state: CampaignState, event_id: int, transition: Transition
) -> CampaignState:
    to_stage = transition.to_state
    if transition.from_state is not state.stage or not isinstance(to_stage, CampaignStage):
        detail = f"moves the campaign from {transition.from_state}, but it is in {state.stage}"
        raise _to_replay_error(event_id, detail)
    if (state.stage, to_stage) not in CAMPAIGN_MOVES:
        detail = f"moves the campaign from {state.stage} to {to_stage}, which no row allows"
        raise _to_replay_error(event_id, detail)
    return CampaignState(stage=to_stage, visits=build_visits_with_entry(state.visits, to_stage))


def _build_replayed_direction(
    snapshot: CampaignSnapshot,
    event: CampaignEvent,
    transition: Transition,
    opened_ideas: Mapping[tuple[int, str], IdeaKey],
) -> DirectionState:
    if event.direction_id is None:
        raise _to_replay_error(event.event_id, "moves a direction without naming it")
    before = snapshot.find_direction(event.direction_id)
    if transition.from_state is not None:
        return _build_moved_direction(before, event.event_id, transition)
    idea = opened_ideas.get((event.event_id, event.direction_id))
    if before is not None or idea is None:
        detail = f"opens {event.direction_id}, which is open already or has no direction_opened"
        raise _to_replay_error(event.event_id, detail)
    proposed = DirectionStage.PROPOSED
    return DirectionState(
        direction_id=event.direction_id,
        idea=idea,
        stage=proposed,
        visits=build_visits_with_entry((), proposed),
    )


def _build_moved_direction(
    before: DirectionState | None, event_id: int, transition: Transition
) -> DirectionState:
    to_stage = transition.to_state
    if before is None or transition.from_state is not before.stage:
        detail = f"moves a direction from {transition.from_state}, but it is not there"
        raise _to_replay_error(event_id, detail)
    if not isinstance(to_stage, DirectionStage):
        raise _to_replay_error(event_id, f"moves {before.direction_id} to {to_stage}")
    problem = _find_direction_move_problem(before, to_stage, transition.paused_at)
    if problem is not None:
        raise _to_replay_error(event_id, problem)
    return DirectionState(
        direction_id=before.direction_id,
        idea=before.idea,
        stage=to_stage,
        paused_at=transition.paused_at,
        visits=build_visits_with_entry(before.visits, to_stage),
    )


def _find_direction_move_problem(
    before: DirectionState, to_stage: DirectionStage, paused_at: DirectionStage | None
) -> str | None:
    """A move must be a table row or the resume to `paused_at`; a pause stops where it was."""
    is_resume = before.stage is DirectionStage.PAUSED and to_stage is before.paused_at
    if not is_resume and (before.stage, to_stage) not in DIRECTION_MOVES:
        return f"moves {before.direction_id} from {before.stage} to {to_stage}, which no row allows"
    if paused_at is not None and paused_at is not before.stage:
        return f"pauses {before.direction_id} at {paused_at}, but it was in {before.stage}"
    return None


def _build_snapshot_with_direction(
    snapshot: CampaignSnapshot, moved: DirectionState
) -> CampaignSnapshot:
    states_by_id = {state.direction_id: state for state in snapshot.directions}
    moved_states_by_id = states_by_id | {moved.direction_id: moved}
    return CampaignSnapshot(
        campaign=snapshot.campaign,
        directions=tuple(moved_states_by_id[key] for key in sorted(moved_states_by_id)),
    )


def _to_replay_error(event_id: int, detail: str) -> CorruptRepoError:
    return CorruptRepoError((f"events: event {event_id} {detail}",))
