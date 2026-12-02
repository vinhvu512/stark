import hashlib
import json
import os
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.events import SignInMode, ToolCallEvent, ToolOutcome
from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.validation import to_task
from arf.workers.harness.claude_code.container import tool_events
from arf.workers.harness.claude_code.container.tool_events import (
    build_tool_call_events,
    to_content_sha256,
)
from arf.workers.harness.session_folder import TRANSCRIPT_NAME

SAMPLE_TASK = resources.files("arf.schemas.tasks") / "samples" / "writing" / "task.json"


def build_tool_use(use_id: str, name: str = "Read", tool_input: Any = None) -> dict[str, Any]:
    return {
        "type": "tool_use",
        "id": use_id,
        "name": name,
        "input": {"file_path": "a.txt"} if tool_input is None else tool_input,
    }


def build_tool_result(
    use_id: str, *, content: Any = "ok", is_error: bool | None = None
) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": use_id, "content": content}
    if is_error is not None:
        block["is_error"] = is_error
    return block


def build_assistant_line(*blocks: dict[str, Any]) -> str:
    return json.dumps({"type": "assistant", "message": {"id": "message", "content": list(blocks)}})


def build_user_line(*blocks: dict[str, Any]) -> str:
    return json.dumps({"type": "user", "message": {"content": list(blocks)}})


def read_events(
    task: Task, transcript_lines: list[str], records_folder: Path
) -> tuple[list[ToolCallEvent], int]:
    return build_tool_call_events(
        task, transcript_lines, records_folder, sign_in=SignInMode.SUBSCRIPTION
    )


def find_outcomes(events: list[ToolCallEvent]) -> list[ToolOutcome]:
    return [event.outcome for event in events]


@pytest.fixture
def writing_task() -> Task:
    return to_task(SAMPLE_TASK.read_text(encoding="utf-8"))


@pytest.fixture
def records(tmp_path: Path) -> Path:
    folder = tmp_path / "records"
    folder.mkdir()
    return folder


def save_record(folder: Path, name: str, record: Any) -> None:
    content = record if isinstance(record, str) else json.dumps(record)
    (folder / name).write_text(content, encoding="utf-8")


def test_events_follow_transcript_order_with_one_based_line_numbers(
    writing_task: Task, records: Path
):
    lines = [
        build_assistant_line(build_tool_use("t-2", "Write")),
        build_user_line(build_tool_result("t-2")),
        build_assistant_line(build_tool_use("t-1", "Read")),
    ]
    events, skipped = read_events(writing_task, lines, records)
    assert [event.tool_use_id for event in events] == ["t-2", "t-1"]
    assert [event.transcript.line if event.transcript else None for event in events] == [1, 3]
    assert {event.transcript.path for event in events if event.transcript} == {TRANSCRIPT_NAME}
    assert {event.task_id for event in events} == {writing_task.task_id}
    assert skipped == 0


def test_parallel_tool_uses_in_one_message_each_get_an_event(writing_task: Task, records: Path):
    lines = [build_assistant_line(build_tool_use("t-1"), build_tool_use("t-2", "Glob"))]
    events, _ = read_events(writing_task, lines, records)
    assert [(event.tool_use_id, event.tool_name) for event in events] == [
        ("t-1", "Read"),
        ("t-2", "Glob"),
    ]


def test_one_tool_use_split_over_two_assistant_events_gives_one_event_at_first_line(
    writing_task: Task, records: Path
):
    lines = [
        build_assistant_line(build_tool_use("t-1")),
        build_assistant_line(build_tool_use("t-1")),
    ]
    events, _ = read_events(writing_task, lines, records)
    assert len(events) == 1
    assert events[0].transcript is not None
    assert events[0].transcript.line == 1


@pytest.mark.parametrize(
    ("output_block", "expected"),
    [
        (None, ToolOutcome.UNFINISHED),
        (build_tool_result("t-1"), ToolOutcome.SUCCEEDED),
        (build_tool_result("t-1", is_error=False), ToolOutcome.SUCCEEDED),
        (build_tool_result("t-1", is_error=True), ToolOutcome.FAILED),
    ],
)
def test_outcome_comes_from_the_matching_tool_result(
    writing_task: Task, records: Path, output_block: dict[str, Any] | None, expected: ToolOutcome
):
    lines = [build_assistant_line(build_tool_use("t-1"))]
    if output_block is not None:
        lines.append(build_user_line(output_block))
    events, _ = read_events(writing_task, lines, records)
    assert find_outcomes(events) == [expected]


def test_record_only_call_is_marked_recorded_and_not_in_transcript(
    writing_task: Task, records: Path
):
    save_record(records, "record-1.json", {"tool_use_id": "r-1", "tool_name": "Bash"})
    events, skipped = read_events(writing_task, [], records)
    assert len(events) == 1
    event = events[0]
    assert (event.is_recorded, event.is_in_transcript, event.transcript) == (True, False, None)
    assert (event.tool_name, event.outcome, skipped) == ("Bash", ToolOutcome.UNFINISHED, 0)


def test_call_is_recorded_only_when_a_hook_record_has_its_id(writing_task: Task, records: Path):
    save_record(records, "record-1.json", {"tool_use_id": "t-1", "tool_name": "Read"})
    lines = [build_assistant_line(build_tool_use("t-1"), build_tool_use("t-2"))]
    events, _ = read_events(writing_task, lines, records)
    recorded = {event.tool_use_id: (event.is_recorded, event.is_in_transcript) for event in events}
    assert recorded == {"t-1": (True, True), "t-2": (False, True)}


@pytest.mark.parametrize(
    "record",
    [
        "{broken",
        "[1, 2]",
        {"tool_name": "Read"},
        {"tool_use_id": "", "tool_name": "Read"},
        {"tool_use_id": "t-1"},
    ],
)
def test_unusable_record_is_skipped_and_counted(writing_task: Task, records: Path, record: Any):
    save_record(records, "record-1.json", record)
    events, skipped = read_events(writing_task, [], records)
    assert (events, skipped) == ([], 1)


def test_symlinked_record_is_skipped_without_reading_its_target(
    writing_task: Task, records: Path, tmp_path: Path
):
    target = tmp_path / "outside.json"
    save_record(tmp_path, "outside.json", {"tool_use_id": "r-1", "tool_name": "Bash"})
    os.symlink(target, records / "record-1.json")
    events, skipped = read_events(writing_task, [], records)
    assert (events, skipped) == ([], 1)


def test_record_over_the_size_limit_is_skipped(
    writing_task: Task, records: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(tool_events, "MAX_RECORD_BYTES", 20)
    save_record(records, "record-1.json", {"tool_use_id": "r-1", "tool_name": "Bash", "x": "y" * 9})
    events, skipped = read_events(writing_task, [], records)
    assert (events, skipped) == ([], 1)


def test_record_exactly_at_the_size_limit_is_read(
    writing_task: Task, records: Path, monkeypatch: pytest.MonkeyPatch
):
    content = json.dumps({"tool_use_id": "r-1", "tool_name": "Bash"})
    monkeypatch.setattr(tool_events, "MAX_RECORD_BYTES", len(content.encode("utf-8")))
    save_record(records, "record-1.json", content)
    events, skipped = read_events(writing_task, [], records)
    assert [event.tool_use_id for event in events] == ["r-1"]
    assert skipped == 0


def test_records_beyond_the_count_limit_are_skipped_and_counted(
    writing_task: Task, records: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(tool_events, "MAX_RECORDS", 2)
    for index in (1, 2, 3):
        save_record(
            records, f"record-{index}.json", {"tool_use_id": f"r-{index}", "tool_name": "Bash"}
        )
    events, skipped = read_events(writing_task, [], records)
    assert [event.tool_use_id for event in events] == ["r-1", "r-2"]
    assert skipped == 1


def test_missing_records_folder_gives_transcript_events_and_no_skips(
    writing_task: Task, tmp_path: Path
):
    lines = [build_assistant_line(build_tool_use("t-1"))]
    events, skipped = read_events(writing_task, lines, tmp_path / "absent")
    assert [event.tool_use_id for event in events] == ["t-1"]
    assert skipped == 0


def test_broken_transcript_lines_are_ignored_but_keep_their_line_numbers(
    writing_task: Task, records: Path
):
    lines = [
        "not json",
        "",
        "[]",
        json.dumps({"type": "assistant", "message": "no content"}),
        build_assistant_line(build_tool_use("t-1")),
    ]
    events, _ = read_events(writing_task, lines, records)
    assert [event.transcript.line for event in events if event.transcript] == [5]


def test_content_hash_ignores_key_order_and_is_calculate_sha256_compact_canonical_json():
    assert to_content_sha256({"a": 1, "b": [2]}) == to_content_sha256({"b": [2], "a": 1})
    assert to_content_sha256({"a": 1, "b": [2]}) == hashlib.sha256(b'{"a":1,"b":[2]}').hexdigest()
    assert to_content_sha256({"a": 1}) != to_content_sha256({"a": 2})


def test_event_hashes_cover_the_tool_input_and_the_tool_output(writing_task: Task, records: Path):
    output = [{"type": "text", "text": "hi"}]
    lines = [
        build_assistant_line(build_tool_use("t-1", "Read", {"file_path": "a.txt"})),
        build_user_line(build_tool_result("t-1", content=output)),
    ]
    events, _ = read_events(writing_task, lines, records)
    assert events[0].input_sha256 == to_content_sha256({"file_path": "a.txt"})
    assert events[0].output_sha256 == to_content_sha256(output)


def test_unfinished_call_has_no_output_hash(writing_task: Task, records: Path):
    lines = [build_assistant_line(build_tool_use("t-1"))]
    events, _ = read_events(writing_task, lines, records)
    assert events[0].output_sha256 is None
