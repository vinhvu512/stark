"""Checks that every commit's state files and Ledger verdicts agree with its replayed events."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from arf.control.repo.git import GitRepo
from arf.control.repo.layout import EVENT_LOG, LEDGER_FILE
from arf.control.repo.logs import CorruptRepoError, to_events, to_ledger_entries
from arf.control.state_machine.snapshot import (
    CampaignSnapshot,
    build_snapshot_from_events,
    find_state_file_problems,
    read_state_files,
)
from arf.schemas.campaign_events import CampaignEvent
from arf.schemas.campaign_state import DirectionStage
from arf.schemas.ledger import KillVerdictRecorded, LedgerEntry
from arf.schemas.tasks.task_types.kill_review import KillVerdict


@dataclass(frozen=True)
class _CommitState:
    commit_id: str
    events: tuple[CampaignEvent, ...]
    ledger_content: bytes
    ledger_entries: tuple[LedgerEntry, ...]
    state_files: dict[str, bytes]


def find_state_problems(git: GitRepo) -> tuple[str, ...]:
    """Return every state problem in history, each led by its commit.

    A state file changed without a transition event, a state file unlike the replay, a replay
    that breaks a transition or cross-level rule, a Killed direction without a Ledger kill verdict
    or the reverse. Stops at the first commit whose logs cannot be read. For audits and tests.
    """
    commit_states: list[_CommitState] = []
    for commit_id in git.read_commit_ids():
        try:
            commit_states.append(_read_commit_state(git, commit_id))
        except CorruptRepoError as error:
            return tuple(f"{commit_id}: {problem}" for problem in error.problems)
    parent_states = [None, *commit_states[:-1]]
    return tuple(
        f"{child.commit_id}: {problem}"
        for parent, child in zip(parent_states, commit_states, strict=True)
        for problem in _find_commit_state_problems(parent, child)
    )


def _read_commit_state(git: GitRepo, commit_id: str) -> _CommitState:
    ledger_content = git.read_file_at(commit_id, LEDGER_FILE) or b""
    return _CommitState(
        commit_id=commit_id,
        events=to_events(git.read_file_at(commit_id, EVENT_LOG) or b""),
        ledger_content=ledger_content,
        ledger_entries=to_ledger_entries(ledger_content),
        state_files=read_state_files(git, commit_id),
    )


def _find_commit_state_problems(
    parent: _CommitState | None, child: _CommitState
) -> tuple[str, ...]:
    """Replays only where the state can change: a transition, a state file or the Ledger."""
    parent_files = {} if parent is None else parent.state_files
    parent_ledger = b"" if parent is None else parent.ledger_content
    parent_event_count = 0 if parent is None else len(parent.events)
    changed_paths = sorted(
        path
        for path in child.state_files.keys() | parent_files.keys()
        if child.state_files.get(path) != parent_files.get(path)
    )
    new_events = child.events[parent_event_count:]
    has_transition = any(event.transition is not None for event in new_events)
    has_new_entries = child.ledger_content != parent_ledger
    if not (changed_paths or has_transition or has_new_entries):
        return ()
    untold_changes = (
        (f"{changed_paths} changed without a transition event",)
        if changed_paths and not has_transition
        else ()
    )
    return (*untold_changes, *_find_replay_problems(child))


def _find_replay_problems(commit_state: _CommitState) -> tuple[str, ...]:
    try:
        snapshot = build_snapshot_from_events(commit_state.events, commit_state.ledger_entries)
    except CorruptRepoError as error:
        return error.problems
    return (
        *find_state_file_problems(snapshot, commit_state.state_files),
        *_find_kill_verdict_problems(snapshot, commit_state.ledger_entries),
    )


def _find_kill_verdict_problems(
    snapshot: CampaignSnapshot, ledger_entries: Sequence[LedgerEntry]
) -> Iterator[str]:
    """A direction is Killed exactly when the Ledger holds a kill verdict for it."""
    killed_ids = {
        state.direction_id for state in snapshot.directions if state.stage is DirectionStage.KILLED
    }
    verdict_ids = {
        entry.direction_id
        for entry in ledger_entries
        if isinstance(entry, KillVerdictRecorded) and entry.verdict is KillVerdict.KILL
    }
    yield from (
        f"direction {direction_id}: killed without a Ledger kill verdict"
        for direction_id in sorted(killed_ids - verdict_ids)
    )
    yield from (
        f"direction {direction_id}: the Ledger kills it, the events do not"
        for direction_id in sorted(verdict_ids - killed_ids)
    )
