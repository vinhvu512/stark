import ast
import importlib.util
import io
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

HOOK_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "claude-code"
    / "hooks"
    / "record_tool_call.py"
)
MAX_INPUT_BYTES = 1_000_000
RECORD_NAME = re.compile(r"record-[^/]+\.json")


def read_hook_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("record_tool_call", HOOK_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def hook() -> ModuleType:
    return read_hook_module()


@pytest.fixture
def records(tmp_path: Path, hook: ModuleType, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "records"
    folder.mkdir()
    monkeypatch.setattr(hook, "RECORDS_FOLDER", str(folder))
    return folder


def save_stdin(monkeypatch: pytest.MonkeyPatch, content: bytes) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(content)))


def build_hook_input(**edits: object) -> bytes:
    hook_input = {"hook_event_name": "PostToolUse", "tool_use_id": "t-1", "tool_name": "Bash"}
    return json.dumps({**hook_input, **edits}).encode("utf-8")


def test_build_record_keeps_only_the_listed_fields(hook: ModuleType):
    hook_input = {
        "hook_event_name": "PostToolUse",
        "tool_use_id": "t-1",
        "tool_name": "Bash",
        "tool_input": {"command": "ls"},
        "tool_response": {"stdout": "a"},
        "error": None,
        "duration_ms": 12,
        "session_id": "s-1",
        "transcript_path": "/secret/transcript.jsonl",
        "cwd": "/workspace",
    }
    assert hook.build_record(hook_input) == {
        "hook_event_name": "PostToolUse",
        "tool_use_id": "t-1",
        "tool_name": "Bash",
        "tool_input": {"command": "ls"},
        "tool_response": {"stdout": "a"},
        "error": None,
        "duration_ms": 12,
    }


def test_build_record_omits_listed_fields_that_are_absent(hook: ModuleType):
    assert hook.build_record({"tool_use_id": "t-1"}) == {"tool_use_id": "t-1"}


def test_save_record_writes_one_json_file_under_a_final_name(hook: ModuleType, records: Path):
    hook.save_record({"tool_use_id": "t-1", "tool_name": "Read"}, str(records))
    names = [path.name for path in records.iterdir()]
    assert len(names) == 1
    assert RECORD_NAME.fullmatch(names[0])
    assert json.loads((records / names[0]).read_text(encoding="utf-8")) == {
        "tool_use_id": "t-1",
        "tool_name": "Read",
    }


def test_save_record_keeps_non_ascii_text_unescaped(hook: ModuleType, records: Path):
    hook.save_record({"tool_use_id": "t-1", "tool_input": {"text": "é名"}}, str(records))
    (path,) = records.iterdir()
    assert "é名" in path.read_text(encoding="utf-8")


def test_main_saves_a_valid_hook_input_and_returns_zero(
    hook: ModuleType, records: Path, monkeypatch: pytest.MonkeyPatch
):
    save_stdin(monkeypatch, build_hook_input(tool_input={"command": "ls"}))
    assert hook.main() == 0
    (path,) = records.iterdir()
    assert json.loads(path.read_text(encoding="utf-8"))["tool_input"] == {"command": "ls"}


@pytest.mark.parametrize("content", [b"{broken", b"[1, 2]", b"\xff\xfe"])
def test_main_saves_nothing_for_input_that_is_not_a_json_object(
    hook: ModuleType, records: Path, monkeypatch: pytest.MonkeyPatch, content: bytes
):
    save_stdin(monkeypatch, content)
    assert hook.main() == 0
    assert list(records.iterdir()) == []


def test_main_saves_input_exactly_at_the_size_limit(
    hook: ModuleType, records: Path, monkeypatch: pytest.MonkeyPatch
):
    prefix = b'{"tool_use_id": "t-1", "pad": "'
    suffix = b'"}'
    content = prefix + b"x" * (MAX_INPUT_BYTES - len(prefix) - len(suffix)) + suffix
    save_stdin(monkeypatch, content)
    assert hook.main() == 0
    assert len(list(records.iterdir())) == 1


def test_main_saves_nothing_for_input_over_the_size_limit(
    hook: ModuleType, records: Path, monkeypatch: pytest.MonkeyPatch
):
    save_stdin(monkeypatch, build_hook_input(pad="x" * MAX_INPUT_BYTES))
    assert hook.main() == 0
    assert list(records.iterdir()) == []


def test_main_returns_zero_when_the_records_folder_is_missing(
    hook: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(hook, "RECORDS_FOLDER", str(tmp_path / "absent"))
    save_stdin(monkeypatch, build_hook_input())
    assert hook.main() == 0
    assert not (tmp_path / "absent").exists()


@pytest.mark.parametrize(
    "stdin_content",
    [
        pytest.param(b"{broken", id="broken-json"),
        pytest.param(b"x" * (MAX_INPUT_BYTES + 1), id="oversized"),
    ],
)
def test_hook_process_exits_zero_and_prints_nothing_on_bad_input(stdin_content: bytes):
    completed = subprocess.run(
        [sys.executable, "-I", str(HOOK_PATH)],
        input=stdin_content,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert (completed.returncode, completed.stdout) == (0, b"")


@pytest.mark.skipif(
    Path("/records").exists(), reason="/records exists, so the hook would write to it"
)
def test_hook_process_exits_zero_and_prints_nothing_when_records_folder_is_missing():
    completed = subprocess.run(
        [sys.executable, "-I", str(HOOK_PATH)],
        input=build_hook_input(),
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert (completed.returncode, completed.stdout) == (0, b"")


def test_hook_source_imports_nothing_from_arf():
    tree = ast.parse(HOOK_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    assert not {name for name in imported if name.split(".")[0] == "arf"}
