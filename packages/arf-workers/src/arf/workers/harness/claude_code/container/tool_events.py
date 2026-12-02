"""Tool calls of one session, read from its transcript and its hook records, as ARF events.

The transcript is written by Claude Code alone, so it decides order and outcome. Hook records
are written inside the container, where the worker could forge them, so they only confirm.
"""

import hashlib
import json
import os
import stat
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, TypeGuard, cast

from arf.schemas.events import SignInMode, ToolCallEvent, ToolOutcome, TranscriptLine
from arf.schemas.tasks.catalog import Task
from arf.workers.harness.session_folder import TRANSCRIPT_NAME

MAX_RECORD_BYTES = 1_000_000
MAX_RECORDS = 10_000
MAX_NAME_LENGTH = 200


class ToolUse(NamedTuple):
    tool_use_id: str
    tool_name: str
    tool_input: Any
    line: int | None


class ToolOutput(NamedTuple):
    content: Any
    is_error: bool


class RecordScan(NamedTuple):
    """`skipped` counts record files that were links, too big, broken or over the count limit."""

    uses_by_id: dict[str, ToolUse]
    skipped: int


def build_tool_call_events(
    task: Task, transcript_lines: Sequence[str], records_folder: Path, *, sign_in: SignInMode
) -> tuple[list[ToolCallEvent], int]:
    """Return one event per tool call in transcript order, then record-only calls; and skips."""
    uses = find_tool_uses(transcript_lines)
    outputs = find_tool_outputs(transcript_lines)
    scanned_records = read_records(records_folder)
    transcript_ids = {use.tool_use_id for use in uses}
    record_only = [
        use for use_id, use in scanned_records.uses_by_id.items() if use_id not in transcript_ids
    ]
    events = [
        _build_event(
            task,
            use,
            outputs.get(use.tool_use_id),
            sign_in=sign_in,
            is_recorded=use.tool_use_id in scanned_records.uses_by_id,
            is_in_transcript=True,
        )
        for use in uses
    ]
    events += [
        _build_event(task, use, None, sign_in=sign_in, is_recorded=True, is_in_transcript=False)
        for use in record_only
    ]
    return events, scanned_records.skipped


def find_tool_uses(transcript_lines: Sequence[str]) -> list[ToolUse]:
    """Return each `tool_use` block once, in order; parts of one message add blocks."""
    uses_by_id: dict[str, ToolUse] = {}
    for index, block in _find_blocks(transcript_lines, "assistant", "tool_use"):
        use_id, name = block.get("id"), block.get("name")
        if _is_name(use_id) and _is_name(name):
            uses_by_id.setdefault(use_id, ToolUse(use_id, name, block.get("input"), index + 1))
    return list(uses_by_id.values())


def find_tool_outputs(transcript_lines: Sequence[str]) -> dict[str, ToolOutput]:
    outputs: dict[str, ToolOutput] = {}
    for _, block in _find_blocks(transcript_lines, "user", "tool_result"):
        use_id = block.get("tool_use_id")
        if isinstance(use_id, str) and use_id not in outputs:
            outputs[use_id] = ToolOutput(block.get("content"), block.get("is_error") is True)
    return outputs


def read_records(records_folder: Path) -> RecordScan:
    uses_by_id: dict[str, ToolUse] = {}
    skipped = 0
    try:
        names = sorted(os.listdir(records_folder))
    except OSError:
        return RecordScan({}, 0)
    for position, name in enumerate(names):
        recorded_use = _read_record(records_folder / name) if position < MAX_RECORDS else None
        if recorded_use is None:
            skipped += 1
            continue
        uses_by_id.setdefault(recorded_use.tool_use_id, recorded_use)
    return RecordScan(uses_by_id, skipped)


def to_content_sha256(content: Any) -> str:
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8", errors="replace")).hexdigest()


def _find_blocks(
    transcript_lines: Sequence[str], event_type: str, block_type: str
) -> list[tuple[int, dict[str, Any]]]:
    blocks: list[tuple[int, dict[str, Any]]] = []
    for index, line in enumerate(transcript_lines):
        content = _find_message_content(line, event_type)
        blocks += [
            (index, cast(dict[str, Any], block))
            for block in content
            if isinstance(block, dict) and cast(dict[str, Any], block).get("type") == block_type
        ]
    return blocks


def _find_message_content(line: str, event_type: str) -> list[Any]:
    try:
        event = json.loads(line)
    except (ValueError, RecursionError):
        return []
    if not isinstance(event, dict) or cast(dict[str, Any], event).get("type") != event_type:
        return []
    message = cast(dict[str, Any], event).get("message")
    content = cast(dict[str, Any], message).get("content") if isinstance(message, dict) else None
    return cast(list[Any], content) if isinstance(content, list) else []


def _read_record(path: Path) -> ToolUse | None:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(descriptor, "rb") as record_file:
        details = os.fstat(record_file.fileno())
        if not stat.S_ISREG(details.st_mode) or details.st_size > MAX_RECORD_BYTES:
            return None
        return _to_record_use(record_file.read(MAX_RECORD_BYTES + 1))


def _to_record_use(raw: bytes) -> ToolUse | None:
    try:
        decoded_json = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(decoded_json, dict):
        return None
    fields = cast(dict[str, Any], decoded_json)
    use_id, name = fields.get("tool_use_id"), fields.get("tool_name")
    if not (_is_name(use_id) and _is_name(name)):
        return None
    return ToolUse(use_id, name, fields.get("tool_input"), None)


def _is_name(text: object) -> TypeGuard[str]:
    """Event ids and names need a visible character; a record is the worker's to forge."""
    return isinstance(text, str) and bool(text[:MAX_NAME_LENGTH].strip())


def _build_event(
    task: Task,
    use: ToolUse,
    output: ToolOutput | None,
    *,
    sign_in: SignInMode,
    is_recorded: bool,
    is_in_transcript: bool,
) -> ToolCallEvent:
    transcript = None if use.line is None else TranscriptLine(path=TRANSCRIPT_NAME, line=use.line)
    return ToolCallEvent(
        event_type="tool_call",
        event_id=uuid.uuid4().hex,
        time=datetime.now(UTC),
        task_id=task.task_id,
        campaign_id=task.campaign_id,
        direction_id=task.direction_id,
        sign_in=sign_in,
        transcript=transcript,
        tool_name=use.tool_name[:MAX_NAME_LENGTH],
        tool_use_id=use.tool_use_id[:MAX_NAME_LENGTH],
        outcome=_to_outcome(output),
        is_recorded=is_recorded,
        is_in_transcript=is_in_transcript,
        input_sha256=to_content_sha256(use.tool_input),
        output_sha256=None if output is None else to_content_sha256(output.content),
    )


def _to_outcome(output: ToolOutput | None) -> ToolOutcome:
    if output is None:
        return ToolOutcome.UNFINISHED
    return ToolOutcome.FAILED if output.is_error else ToolOutcome.SUCCEEDED
