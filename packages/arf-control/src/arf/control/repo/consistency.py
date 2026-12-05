"""Checks that committed content keeps the campaign repo's invariants."""

import hashlib
import itertools
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from arf.control.repo.git import GitRepo
from arf.control.repo.layout import EVENT_LOG, LEDGER_FILE
from arf.control.repo.logs import CorruptRepoError, to_events, to_ledger_entries
from arf.schemas.campaign_events import CampaignEvent, OutputFile
from arf.schemas.ledger import LedgerEntry
from arf.schemas.references import EvidenceRef, FileEvidence


def find_commit_problems(git: GitRepo, commit: str, *, campaign_id: str) -> tuple[str, ...]:
    """Return what is wrong at `commit`: bad log lines, id gaps, foreign events, missing files."""
    try:
        commit_logs = _read_commit_logs(git, commit)
    except CorruptRepoError as error:
        return error.problems
    return _find_invariant_problems(git, commit_logs, campaign_id=campaign_id)


def find_repo_problems(git: GitRepo, *, campaign_id: str) -> tuple[str, ...]:
    """Return what is wrong anywhere in history, each problem led by its commit.

    Each commit's own problems, plus: a log that does not start with its parent's bytes, a
    commit adding no step or two, a step saved twice, an output whose bytes differ from its hash.
    Stops at the first commit whose logs cannot be read. For audits and tests: open checks HEAD.
    """
    history: list[_CommitLogs] = []
    for commit_id in git.read_commit_ids():
        try:
            history.append(_read_commit_logs(git, commit_id))
        except CorruptRepoError as error:
            return tuple(f"{commit_id}: {problem}" for problem in error.problems)
    new_events_by_commit = _to_new_events(history)
    invariant_problems = [
        f"{commit_logs.commit_id}: {problem}"
        for commit_logs in history
        for problem in _find_invariant_problems(git, commit_logs, campaign_id=campaign_id)
    ]
    return (
        *invariant_problems,
        *_find_rewritten_logs(history),
        *_find_step_problems(new_events_by_commit),
        *_find_changed_outputs(git, new_events_by_commit),
    )


def find_pointed_paths(
    outputs: Iterable[OutputFile], evidence: Iterable[EvidenceRef]
) -> Iterator[str]:
    """Return every repo path an event names: its outputs and the files it cites."""
    yield from (output.path for output in outputs)
    yield from (cited.path for cited in evidence if isinstance(cited, FileEvidence))


@dataclass(frozen=True)
class _CommitLogs:
    commit_id: str
    event_content: bytes
    ledger_content: bytes
    events: tuple[CampaignEvent, ...]
    ledger_entries: tuple[LedgerEntry, ...]


def _read_commit_logs(git: GitRepo, commit_id: str) -> _CommitLogs:
    """Raise CorruptRepoError when a log is missing or has a bad line or an id gap."""
    event_content = git.read_file_at(commit_id, EVENT_LOG)
    ledger_content = git.read_file_at(commit_id, LEDGER_FILE)
    if event_content is None or ledger_content is None:
        raise CorruptRepoError((f"{EVENT_LOG} and {LEDGER_FILE}: both must exist",))
    return _CommitLogs(
        commit_id=commit_id,
        event_content=event_content,
        ledger_content=ledger_content,
        events=to_events(event_content),
        ledger_entries=to_ledger_entries(ledger_content),
    )


def _find_invariant_problems(
    git: GitRepo, commit_logs: _CommitLogs, *, campaign_id: str
) -> tuple[str, ...]:
    tracked_paths = git.read_tracked_paths(commit_logs.commit_id)
    event_ids = {event.event_id for event in commit_logs.events}
    foreign_events = [
        f"events: event {event.event_id} belongs to campaign {event.campaign_id!r}"
        for event in commit_logs.events
        if event.campaign_id != campaign_id
    ]
    missing_files = [
        f"events: event {event.event_id} points to a missing file {path!r}"
        for event in commit_logs.events
        for path in find_pointed_paths(event.outputs, event.evidence)
        if path not in tracked_paths
    ]
    unknown_events = [
        f"ledger: line {number} names event {entry.event_id}, which does not exist"
        for number, entry in enumerate(commit_logs.ledger_entries, start=1)
        if entry.event_id not in event_ids
    ]
    return (*foreign_events, *missing_files, *unknown_events)


def _to_new_events(
    history: Sequence[_CommitLogs],
) -> list[tuple[str, tuple[CampaignEvent, ...]]]:
    """Pair each commit with the events it appended."""
    previous_counts = [0, *(len(commit_logs.events) for commit_logs in history[:-1])]
    return [
        (commit_logs.commit_id, commit_logs.events[previous_count:])
        for commit_logs, previous_count in zip(history, previous_counts, strict=True)
    ]


def _find_rewritten_logs(history: Sequence[_CommitLogs]) -> list[str]:
    return [
        f"{child.commit_id}: {log_name} rewrites what its parent holds"
        for parent, child in itertools.pairwise(history)
        for log_name, parent_content, child_content in (
            (EVENT_LOG, parent.event_content, child.event_content),
            (LEDGER_FILE, parent.ledger_content, child.ledger_content),
        )
        if not child_content.startswith(parent_content)
    ]


def _find_step_problems(
    new_events_by_commit: Sequence[tuple[str, tuple[CampaignEvent, ...]]],
) -> Iterator[str]:
    commit_step_sha256s = [
        (commit_id, {event.step_sha256 for event in new_events})
        for commit_id, new_events in new_events_by_commit
    ]
    commit_counts = Counter(
        step_sha256 for _, step_sha256s in commit_step_sha256s for step_sha256 in step_sha256s
    )
    for commit_id, step_sha256s in commit_step_sha256s:
        if len(step_sha256s) != 1:
            yield f"{commit_id}: appends {len(step_sha256s)} steps, not one"
        repeated_sha256s = sorted(sha256 for sha256 in step_sha256s if commit_counts[sha256] > 1)
        if repeated_sha256s:
            yield f"{commit_id}: step {repeated_sha256s[0]} was saved by another commit too"


def _find_changed_outputs(
    git: GitRepo, new_events_by_commit: Sequence[tuple[str, tuple[CampaignEvent, ...]]]
) -> Iterator[str]:
    """Checked at the commit that adds the event: a later step may write a file again."""
    commit_outputs = [
        (commit_id, event.event_id, output)
        for commit_id, new_events in new_events_by_commit
        for event in new_events
        for output in event.outputs
    ]
    for commit_id, event_id, output in commit_outputs:
        content = git.read_file_at(commit_id, output.path) or b""
        if hashlib.sha256(content).hexdigest() != output.sha256:
            yield f"{commit_id}: event {event_id} output {output.path!r} differs from its hash"
