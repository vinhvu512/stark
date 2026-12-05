"""A step: the files, events and Ledger entries of one commit, built before anything is written."""

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from arf.control.repo.contained_files import UnsafeFileError, read_contained_file
from arf.control.repo.layout import TASKS_FOLDER, is_writable_by
from arf.schemas.campaign_events import CampaignEventType, OutputFile
from arf.schemas.campaign_state import Transition
from arf.schemas.cost import Cost
from arf.schemas.harness import RAW_OUTPUT_NAME, WORKSPACE_NAME
from arf.schemas.ledger import LedgerEntry
from arf.schemas.references import EvidenceRef
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.result import ActualModel, ResultStatus
from arf.schemas.tasks.task import Routing
from arf.schemas.violations import to_log_line

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_STEP_BYTES = 256 * 1024 * 1024
MAX_FILES = 1000
MAX_QUARANTINE_BYTES = 1024 * 1024
MISMATCH_REASON = "the result broke its task type's schema"


@dataclass(frozen=True)
class RepoFile:
    path: str
    content: bytes


@dataclass(frozen=True)
class EventDraft:
    """A campaign event before the writer gives it an id, a time, the campaign and the step digest.

    `parent_index` names an earlier draft of the same step, `parent_id` an event saved before.
    The writer sets each Ledger entry's `event_id` to this event's id; the value given is ignored.
    """

    event_type: CampaignEventType
    stage: str | None = None
    step: str | None = None
    direction_id: str | None = None
    task_id: str | None = None
    result_status: ResultStatus | None = None
    requested: Routing | None = None
    actual: ActualModel | None = None
    input_sha256: str | None = None
    outputs: tuple[OutputFile, ...] = ()
    cost: Cost | None = None
    reason: str | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    transition: Transition | None = None
    parent_id: int | None = None
    parent_index: int | None = None
    ledger_entries: tuple[LedgerEntry, ...] = ()
    has_quarantine: bool = False

    def __post_init__(self) -> None:
        if self.parent_id is not None and self.parent_index is not None:
            raise ValueError("parent_id, parent_index: name the parent one way only")


@dataclass(frozen=True)
class Step:
    files: tuple[RepoFile, ...] = ()
    events: tuple[EventDraft, ...] = ()
    quarantine: bytes | None = None


class RefusedFileError(ValueError):
    """A proposed file breaks a rule; the result is rejected, nothing of it is written."""


EVENT_DRAFT_ADAPTER: TypeAdapter[EventDraft] = TypeAdapter(EventDraft)
WRITER_SET_LEDGER_FIELDS = ("event_id",)


def build_result_step(task: Task, task_result: TaskResult, session_folder: Path) -> Step:
    """Return the step that stores `task_result`; a worker's fault gives a rejection, never raises.

    Raise ValueError only for a controller bug: `task_result` answers another task, or the task id
    is not lowercase (`tasks/T1/` and `tasks/t1/` are one folder on macOS).
    """
    if task_result.task_id != task.task_id:
        raise ValueError(f"result of {task_result.task_id!r} given for {task.task_id!r}")
    if task.task_id != task.task_id.lower():
        raise ValueError(f"task_id: the controller mints lowercase ids, not {task.task_id!r}")
    if task_result.status is ResultStatus.SCHEMA_MISMATCH:
        return _build_mismatch_step(task, task_result, session_folder)
    try:
        proposed_files = _read_proposed_files(task, task_result, session_folder / WORKSPACE_NAME)
    except RefusedFileError as refusal:
        return build_rejected_step(task, task_result, reason=to_log_line(f"files: {refusal}"))
    return _build_accepted_step(task, task_result, proposed_files)


def merge_steps(first: Step, second: Step) -> Step:
    """Return one step doing both in order; `second`'s parent indexes move past `first`'s."""
    if first.quarantine is not None and second.quarantine is not None:
        raise ValueError("quarantine: a step keeps at most one raw payload")
    shift = len(first.events)
    moved_events = tuple(
        draft
        if draft.parent_index is None
        else dataclasses.replace(draft, parent_index=draft.parent_index + shift)
        for draft in second.events
    )
    return Step(
        files=first.files + second.files,
        events=first.events + moved_events,
        quarantine=first.quarantine if first.quarantine is not None else second.quarantine,
    )


def calculate_step_sha256(step: Step) -> str:
    """Canonical digest of what the step writes; ids, times and the campaign are left out."""
    canonical = {
        "files": [[repo_file.path, to_sha256(repo_file.content)] for repo_file in step.files],
        "events": [_to_digest_fields(draft) for draft in step.events],
        "quarantine": None if step.quarantine is None else to_sha256(step.quarantine),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return to_sha256(encoded.encode("ascii"))


def to_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _to_digest_fields(draft: EventDraft) -> dict[str, Any]:
    fields: dict[str, Any] = EVENT_DRAFT_ADAPTER.dump_python(draft, mode="json")
    for entry in fields["ledger_entries"]:
        for field_name in WRITER_SET_LEDGER_FIELDS:
            entry.pop(field_name)
    # Leaving out an absent transition keeps the digests of steps saved before the field existed.
    if fields["transition"] is None:
        fields.pop("transition")
    return fields


def _build_mismatch_step(task: Task, task_result: TaskResult, session_folder: Path) -> Step:
    """Decision: the raw answer goes to the quarantine, never into the repo or an event."""
    try:
        raw_output = read_contained_file(
            session_folder, RAW_OUTPUT_NAME, max_bytes=MAX_QUARANTINE_BYTES
        )
    except UnsafeFileError:
        return build_rejected_step(task, task_result, reason=f"{MISMATCH_REASON}; no raw output")
    reason = MISMATCH_REASON
    if len(raw_output) > MAX_QUARANTINE_BYTES:
        raw_output = raw_output[:MAX_QUARANTINE_BYTES]
        reason = f"{MISMATCH_REASON}; raw output cut at {MAX_QUARANTINE_BYTES} bytes"
    return build_rejected_step(task, task_result, reason=reason, quarantine=raw_output)


def build_rejected_step(
    task: Task, task_result: TaskResult, *, reason: str, quarantine: bytes | None = None
) -> Step:
    """The step of a result kept out of the repo: one `result_rejected` event, no files."""
    rejected = EventDraft(
        event_type=CampaignEventType.RESULT_REJECTED,
        **_build_result_fields(task, task_result),
        reason=reason,
        has_quarantine=quarantine is not None,
    )
    return Step(events=(rejected,), quarantine=quarantine)


def _build_accepted_step(
    task: Task, task_result: TaskResult, proposed_files: tuple[RepoFile, ...]
) -> Step:
    task_folder = f"{TASKS_FOLDER}/{task.task_id}"
    record_files = (
        RepoFile(f"{task_folder}/task.json", _to_task_content(task)),
        RepoFile(f"{task_folder}/result.json", task_result.model_dump_json().encode("utf-8")),
    )
    repo_files = record_files + proposed_files
    accepted = EventDraft(
        event_type=CampaignEventType.RESULT_ACCEPTED,
        **_build_result_fields(task, task_result),
        outputs=tuple(
            OutputFile(path=repo_file.path, sha256=to_sha256(repo_file.content))
            for repo_file in repo_files
        ),
    )
    return Step(files=repo_files, events=(accepted,))


def _build_result_fields(task: Task, task_result: TaskResult) -> dict[str, Any]:
    return {
        "direction_id": task.direction_id,
        "task_id": task.task_id,
        "result_status": task_result.status,
        "requested": task.routing,
        "actual": task_result.actual_model,
        "input_sha256": to_sha256(_to_task_content(task)),
        "cost": task_result.cost,
    }


def _to_task_content(task: Task) -> bytes:
    return task.model_dump_json().encode("utf-8")


def _read_proposed_files(
    task: Task, task_result: TaskResult, workspace: Path
) -> tuple[RepoFile, ...]:
    if task_result.files and task_result.status is not ResultStatus.SUCCESS:
        raise RefusedFileError("a failed result proposes no files")
    if len(task_result.files) > MAX_FILES:
        raise RefusedFileError(f"{len(task_result.files)} files, at most {MAX_FILES}")
    repo_files: list[RepoFile] = []
    step_bytes = 0
    for proposed in task_result.files:
        if not is_writable_by(task.task_type, proposed.repo_path):
            raise RefusedFileError(f"{proposed.repo_path}: not writable by {task.task_type}")
        content = _read_proposed_file(workspace, proposed.workspace_path)
        if to_sha256(content) != proposed.sha256:
            raise RefusedFileError(f"{proposed.repo_path}: content does not match its sha256")
        step_bytes += len(content)
        if step_bytes > MAX_STEP_BYTES:
            raise RefusedFileError(f"the files pass {MAX_STEP_BYTES} bytes in all")
        repo_files.append(RepoFile(proposed.repo_path, content))
    return tuple(repo_files)


def _read_proposed_file(workspace: Path, workspace_path: str) -> bytes:
    try:
        content = read_contained_file(workspace, workspace_path, max_bytes=MAX_FILE_BYTES)
    except UnsafeFileError as error:
        raise RefusedFileError(str(error)) from error
    if len(content) > MAX_FILE_BYTES:
        raise RefusedFileError(f"{workspace_path}: larger than {MAX_FILE_BYTES} bytes")
    return content
