"""The one way into a campaign repo: each step whole in one commit, or nothing of it."""

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from arf.control.ledger.rules import assert_ledger_rules
from arf.control.repo.consistency import find_pointed_paths
from arf.control.repo.evaluator_lock import (
    build_score_flag_draft,
    find_lock_problems,
    find_locked_evaluator_hash,
)
from arf.control.repo.files import save_readable_file, save_synced_file
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import (
    EVALUATOR_LOCK_FILE,
    EVENT_LOG,
    LEDGER_FILE,
    TASKS_FOLDER,
    is_storable_path,
    to_quarantine_folder,
)
from arf.control.repo.logs import to_events, to_jsonl_line, to_ledger_entries
from arf.control.repo.step import (
    EventDraft,
    Step,
    build_rejected_step,
    build_result_step,
    calculate_step_sha256,
    to_sha256,
)
from arf.schemas.base import find_clashing_paths, find_respelled_paths, to_disk_path
from arf.schemas.campaign_events import RESULT_EVENT_TYPES, CampaignEvent, CampaignEventType
from arf.schemas.jobs import JobScores
from arf.schemas.ledger import LedgerEntry
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.task_types.kill_review import KillReviewResult
from arf.schemas.violations import to_log_line

DRAFT_ONLY_FIELDS = frozenset({"parent_index", "ledger_entries", "has_quarantine"})
MAX_LISTED_PATHS = 5
QUARANTINE_FILE_SUFFIX = ".raw"


class StepRefusedError(ValueError):
    """The step breaks a repo rule; nothing of it was written."""


class ResultConflictError(StepRefusedError):
    """The task already has another result: each attempt is its own task with a new id."""


@dataclass(frozen=True)
class SavedState:
    """What HEAD holds, read fresh for every step and never trusted across a failure."""

    head: str
    events: tuple[CampaignEvent, ...]
    ledger_entries: tuple[LedgerEntry, ...]
    tracked_paths: frozenset[str]
    evaluator_lock: bytes | None


class SavedStep(NamedTuple):
    """`was_saved` is false when HEAD already held an identical step and nothing was written."""

    commit: str
    was_saved: bool


class _EventStamp(NamedTuple):
    first_event_id: int
    timestamp: datetime
    campaign_id: str
    step_sha256: str
    quarantine_sha256: str | None


class RepoWriter:
    """Writes steps into one campaign repo; only `open_campaign_repo` builds one, lock held."""

    def __init__(self, git: GitRepo, *, campaign_id: str, now: Callable[[], datetime]) -> None:
        self._git = git
        self._campaign_id = campaign_id
        self._now = now
        self._quarantine_folder = to_quarantine_folder(git.work_tree)

    def read_saved_state(self) -> SavedState:
        head = self._git.read_head()
        return SavedState(
            head=head,
            events=to_events(self._git.read_file_at(head, EVENT_LOG) or b""),
            ledger_entries=to_ledger_entries(self._git.read_file_at(head, LEDGER_FILE) or b""),
            tracked_paths=self._git.read_tracked_paths(head),
            evaluator_lock=self._git.read_file_at(head, EVALUATOR_LOCK_FILE),
        )

    def save_step(self, step: Step) -> SavedStep:
        """Commit `step`; one identical to a saved step (ids and time aside) writes nothing.

        A step repeated on purpose must differ, for example by naming its trigger in `parent_id`.
        Raise StepRefusedError, ResultConflictError, LedgerRuleError or ValueError before any
        write. A failure while writing restores HEAD and the work tree, or keeps a commit that
        landed, and is raised again; a restore that fails too is added to it as a note.
        """
        return self._save_step(step, self.read_saved_state())

    def save_result(
        self,
        task: Task,
        task_result: TaskResult,
        session_folder: Path,
        *,
        stored_scores: Mapping[str, Sequence[JobScores]],
    ) -> SavedStep:
        """Save the step of an adapter's result; it is rejected when its files clash with tracked
        ones, or when a kill review cites a file that neither HEAD nor the result holds.

        Scores of an accepted result are checked against the evaluator lock and `stored_scores`,
        the job runner's scores by run id; a score failing either is flagged. A result HEAD
        already holds writes nothing. Only HEAD tells which files exist, so those checks are here.
        """
        saved = self.read_saved_state()
        if self._is_result_saved(saved, task, task_result):
            return SavedStep(saved.head, was_saved=False)
        result_step = build_result_step(task, task_result, session_folder)
        problems = [
            *_find_tracked_path_problems(result_step, saved.tracked_paths),
            *_find_review_evidence_problems(task_result, result_step, saved.tracked_paths),
        ]
        if problems:
            reason = to_log_line("; ".join(problems))
            return self._save_step(build_rejected_step(task, task_result, reason=reason), saved)
        score_flag = build_score_flag_draft(
            task.task_id,
            task_result.measurements,
            campaign_id=self._campaign_id,
            locked_hash=find_locked_evaluator_hash(saved.evaluator_lock),
            stored_scores=stored_scores,
        )
        return self._save_step(_add_score_flag(result_step, score_flag), saved)

    def _is_result_saved(self, saved: SavedState, task: Task, task_result: TaskResult) -> bool:
        """Whether HEAD accepted this very result for this very task: a retry after a crash.
        Equal `result.json` bytes mean equal proposed files: each one is listed with its sha256."""
        is_answered = any(
            event.event_type is CampaignEventType.RESULT_ACCEPTED and event.task_id == task.task_id
            for event in saved.events
        )
        if not is_answered:
            return False
        task_folder = f"{TASKS_FOLDER}/{task.task_id}"
        saved_task = self._git.read_file_at(saved.head, f"{task_folder}/task.json")
        saved_result = self._git.read_file_at(saved.head, f"{task_folder}/result.json")
        return saved_task == _to_json_bytes(task) and saved_result == _to_json_bytes(task_result)

    def _save_step(self, step: Step, saved: SavedState) -> SavedStep:
        step_sha256 = calculate_step_sha256(step)
        if _has_step(saved.events, step_sha256):
            return SavedStep(saved.head, was_saved=False)
        _assert_step_allowed(step, saved, dirty_paths=self._git.read_dirty_paths())
        events = _build_events(step, self._build_stamp(saved, step, step_sha256))
        ledger_entries = _build_ledger_entries(step, events)
        assert_ledger_rules(saved.ledger_entries, ledger_entries)
        try:
            return SavedStep(self._save_commit(step, events, ledger_entries), was_saved=True)
        except BaseException as error:
            self._restore_after_failure(saved.head, step_sha256, error)
            raise

    def _build_stamp(self, saved: SavedState, step: Step, step_sha256: str) -> _EventStamp:
        timestamp = self._now()
        if timestamp.utcoffset() != timedelta(0):
            raise ValueError(f"now: the clock must give UTC times, not {timestamp.isoformat()}")
        return _EventStamp(
            first_event_id=len(saved.events) + 1,
            timestamp=timestamp,
            campaign_id=self._campaign_id,
            step_sha256=step_sha256,
            quarantine_sha256=None if step.quarantine is None else to_sha256(step.quarantine),
        )

    def _save_commit(
        self,
        step: Step,
        events: Sequence[CampaignEvent],
        ledger_entries: Sequence[LedgerEntry],
    ) -> str:
        """Order: quarantine, files, Ledger, events, then one commit; HEAD is the only truth."""
        if step.quarantine is not None:
            self._save_quarantine(step.quarantine)
        work_tree = self._git.work_tree
        for repo_file in step.files:
            save_readable_file(work_tree / repo_file.path, repo_file.content)
        staged_paths = [repo_file.path for repo_file in step.files]
        if ledger_entries:
            _append_lines(work_tree / LEDGER_FILE, ledger_entries)
            staged_paths.append(LEDGER_FILE)
        _append_lines(work_tree / EVENT_LOG, events)
        staged_paths.append(EVENT_LOG)
        self._git.stage_paths(tuple(staged_paths))
        unstaged_paths = self._git.find_unstaged_paths(staged_paths)
        if unstaged_paths:
            # A spelling the file system folded passes `git add` silently;
            # committing it would break HEAD's invariants.
            raise StepRefusedError(f"files: git did not stage {unstaged_paths[:MAX_LISTED_PATHS]}")
        return self._git.save_commit(_build_commit_message(events))

    def _save_quarantine(self, raw_payload: bytes) -> None:
        """Named by its hash, so a retry after a crash finds it there and writes nothing."""
        quarantine_path = (
            self._quarantine_folder / f"{to_sha256(raw_payload)}{QUARANTINE_FILE_SUFFIX}"
        )
        if not quarantine_path.exists():
            save_synced_file(quarantine_path, raw_payload)

    def _restore_after_failure(
        self, previous_head: str, step_sha256: str, error: BaseException
    ) -> None:
        """Git can move the ref and still fail; a commit holding this step is kept."""
        try:
            self._git.remove_stale_locks()
            head = self._git.read_head()
            if head != previous_head and _has_step(self.read_saved_state().events, step_sha256):
                return
            self._git.reset_to_head()
        except Exception as restore_error:
            error.add_note(f"restoring HEAD also failed, reopen the campaign: {restore_error}")


def _add_score_flag(result_step: Step, score_flag: EventDraft | None) -> Step:
    """The flag joins only an accepted result: a rejected one stores no scores."""
    if (
        score_flag is None
        or result_step.events[0].event_type is not CampaignEventType.RESULT_ACCEPTED
    ):
        return result_step
    return dataclasses.replace(result_step, events=(*result_step.events, score_flag))


def _to_json_bytes(record: Task | TaskResult) -> bytes:
    return record.model_dump_json().encode("utf-8")


def _has_step(events: Sequence[CampaignEvent], step_sha256: str) -> bool:
    return any(event.step_sha256 == step_sha256 for event in events)


def _assert_step_allowed(step: Step, saved: SavedState, *, dirty_paths: Sequence[str]) -> None:
    conflicts = _find_result_conflicts(step, saved.events)
    if conflicts:
        raise ResultConflictError(f"tasks already answered or answered twice: {conflicts}")
    problems = [
        *_find_shape_problems(step, dirty_paths),
        *_find_path_problems(step, saved.tracked_paths),
        *_find_pointer_problems(step, saved.tracked_paths),
        *_find_lock_problems(step, saved.evaluator_lock),
    ]
    if problems:
        raise StepRefusedError("; ".join(problems))


def _find_result_conflicts(step: Step, saved_events: Sequence[CampaignEvent]) -> list[str]:
    answered_task_ids = {
        event.task_id for event in saved_events if event.event_type in RESULT_EVENT_TYPES
    }
    new_task_ids = [
        draft.task_id
        for draft in step.events
        if draft.event_type in RESULT_EVENT_TYPES and draft.task_id is not None
    ]
    return sorted(
        {
            task_id
            for task_id in new_task_ids
            if task_id in answered_task_ids or new_task_ids.count(task_id) > 1
        }
    )


def _find_lock_problems(step: Step, evaluator_lock: bytes | None) -> list[str]:
    """A lock is written once, by the G0 step: anything else would fail the next open."""
    lock_contents = [
        repo_file.content for repo_file in step.files if repo_file.path == EVALUATOR_LOCK_FILE
    ]
    if not lock_contents:
        return []
    if evaluator_lock is not None and lock_contents[-1] != evaluator_lock:
        return ["the evaluator lock is written once"]
    return list(find_lock_problems(step.events, lock_contents[-1]))


def _find_shape_problems(step: Step, dirty_paths: Sequence[str]) -> list[str]:
    problems: list[str] = []
    if dirty_paths:
        problems.append(f"the work tree differs from HEAD: {list(dirty_paths[:MAX_LISTED_PATHS])}")
    if not step.events:
        problems.append("a step records at least one event")
    quarantine_pointers = sum(draft.has_quarantine for draft in step.events)
    if quarantine_pointers != (step.quarantine is not None):
        problems.append("quarantine: exactly one event points at the raw payload, if any")
    return problems


def _find_path_problems(step: Step, tracked_paths: frozenset[str]) -> list[str]:
    step_paths = [repo_file.path for repo_file in step.files]
    disk_paths = [to_disk_path(repo_path) for repo_path in step_paths]
    unstorable = [repo_path for repo_path in step_paths if not is_storable_path(repo_path)]
    repeated = sorted({disk_path for disk_path in disk_paths if disk_paths.count(disk_path) > 1})
    labelled_paths = (("files: not storable", unstorable), ("files: given twice", repeated))
    return [
        *(f"{label}: {paths[:MAX_LISTED_PATHS]}" for label, paths in labelled_paths if paths),
        *_find_tracked_path_problems(step, tracked_paths),
    ]


def _find_tracked_path_problems(step: Step, tracked_paths: frozenset[str]) -> list[str]:
    step_paths = [repo_file.path for repo_file in step.files]
    disk_paths = [to_disk_path(repo_path) for repo_path in step_paths]
    respelled_paths = find_respelled_paths(step_paths, tracked_paths)
    tracked_disk_paths = {to_disk_path(tracked) for tracked in tracked_paths}
    clashing_paths = find_clashing_paths({*disk_paths, *tracked_disk_paths})
    labelled_paths = (
        ("files: a name or folder spelled unlike the tracked one", respelled_paths),
        ("files: both a file and a folder", clashing_paths),
    )
    return [f"{label}: {paths[:MAX_LISTED_PATHS]}" for label, paths in labelled_paths if paths]


def _find_review_evidence_problems(
    task_result: TaskResult, result_step: Step, tracked_paths: frozenset[str]
) -> list[str]:
    """A kill review's evidence becomes its verdict's evidence, which must point to real files."""
    is_accepted = result_step.events[0].event_type is CampaignEventType.RESULT_ACCEPTED
    review = task_result.output if isinstance(task_result, KillReviewResult) else None
    if not is_accepted or review is None:
        return []
    available_paths = tracked_paths | {repo_file.path for repo_file in result_step.files}
    return [
        f"evidence: the kill review cites a missing file {repo_path!r}"
        for repo_path in find_pointed_paths((), review.evidence)
        if repo_path not in available_paths
    ]


def _find_pointer_problems(step: Step, tracked_paths: frozenset[str]) -> list[str]:
    available_paths = tracked_paths | {repo_file.path for repo_file in step.files}
    return [
        f"event {index}: points to a missing file {repo_path!r}"
        for index, draft in enumerate(step.events)
        for repo_path in find_pointed_paths(draft.outputs, draft.evidence)
        if repo_path not in available_paths
    ]


def _build_events(step: Step, stamp: _EventStamp) -> tuple[CampaignEvent, ...]:
    return tuple(_to_event(draft, index, stamp) for index, draft in enumerate(step.events))


def _to_event(draft: EventDraft, index: int, stamp: _EventStamp) -> CampaignEvent:
    draft_fields = {
        field.name: getattr(draft, field.name)
        for field in dataclasses.fields(draft)
        if field.name not in DRAFT_ONLY_FIELDS
    }
    if draft.parent_index is not None:
        draft_fields["parent_id"] = stamp.first_event_id + draft.parent_index
    return CampaignEvent.model_validate(
        {
            **draft_fields,
            "event_id": stamp.first_event_id + index,
            "timestamp": stamp.timestamp,
            "campaign_id": stamp.campaign_id,
            "step_sha256": stamp.step_sha256,
            "quarantine_sha256": stamp.quarantine_sha256 if draft.has_quarantine else None,
        }
    )


def _build_ledger_entries(step: Step, events: Sequence[CampaignEvent]) -> tuple[LedgerEntry, ...]:
    return tuple(
        entry.model_copy(update={"event_id": event.event_id})
        for draft, event in zip(step.events, events, strict=True)
        for entry in draft.ledger_entries
    )


def _append_lines(log_path: Path, lines: Sequence[CampaignEvent | LedgerEntry]) -> None:
    with log_path.open("ab") as log_file:
        log_file.write(b"".join(to_jsonl_line(line) for line in lines))


def _build_commit_message(events: Sequence[CampaignEvent]) -> str:
    first = events[0]
    task_label = "" if first.task_id is None else f" {first.task_id}"
    return f"events {first.event_id}-{events[-1].event_id}: {first.event_type}{task_label}"
