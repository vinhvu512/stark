import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.base import MAX_COUNT
from arf.schemas.cost import UNKNOWN_USD
from arf.schemas.harness import HarnessAdapter
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import to_result
from arf.workers.harness.claude_code import session_record
from arf.workers.harness.claude_code.no_tool import session
from arf.workers.harness.claude_code.no_tool.adapter import NO_TOOL_TASK_TYPES, NoToolAdapter
from arf.workers.harness.claude_code.session_result import MAX_REASON_LENGTH
from arf.workers.harness.claude_code.sign_in import (
    SessionCredential,
    SignInError,
    SubscriptionSignIn,
)
from arf.workers.harness.session_folder import save_new_file

from ..conftest import build_assistant_event, build_final_event
from .conftest import SAMPLES, FakeClaude


@pytest.fixture
def answer(
    adapter: NoToolAdapter,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
) -> Callable[..., TaskResult]:
    def answer_task(**edits: Any) -> TaskResult:
        task = build_task(**edits)
        task_result = adapter.answer_task(
            task, campaign_repo=campaign_repo, session_folder=new_session_folder()
        )
        assert to_result(task_result.model_dump_json(), task=task) == task_result
        return task_result

    return answer_task


def test_adapter_fits_the_interface(adapter: HarnessAdapter) -> None:
    assert callable(adapter.answer_task)


def test_answer_becomes_a_checked_result(answer: Callable[..., TaskResult]) -> None:
    answered = answer().model_dump(mode="json")
    assert answered["status"] == "success"
    assert answered["output"] == {"winner_id": "idea-01", "rationale": "Cheaper to refute."}
    assert answered["cost"] == {
        "input_tokens": 1002,
        "cached_input_tokens": 200,
        "output_tokens": 50,
        "usd": 0.01,
        "gpu_hours": 0.0,
    }
    assert answered["actual_model"] == {"harness": "claude_code", "model": "claude-sonnet-5-5"}


@pytest.mark.parametrize("task_type", sorted(NO_TOOL_TASK_TYPES))
def test_every_accepted_task_type_gives_a_valid_answer(
    answer: Callable[..., TaskResult],
    fake_claude: FakeClaude,
    skills_folder: Path,
    campaign_repo: Path,
    task_type: str,
) -> None:
    for input_file in json.loads((SAMPLES / task_type / "task.json").read_text())["input_files"]:
        (campaign_repo / input_file).parent.mkdir(exist_ok=True)
        (campaign_repo / input_file).write_text("text")
    sample = json.loads((SAMPLES / task_type / "result.json").read_text())
    skill_folder = skills_folder / task_type.replace("_", "-")
    skill_folder.mkdir(exist_ok=True)
    (skill_folder / "SKILL.md").write_text("how")
    fake_claude.save(build_assistant_event(), build_final_event(structured_output=sample["output"]))
    answered = answer(
        task_type=task_type,
        limits={"allowed_tools": []},
        routing={"harness": "claude_code", "model_tier": "mid"},
        model_choice={"family": "anthropic", "model": "claude-sonnet-5-5"},
    )
    assert answered.status == "success", answered.failure_reason


def test_answer_from_another_model_fails_and_keeps_that_model(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(build_assistant_event(model="claude-haiku-5-5"), build_final_event())
    answered = answer()
    assert answered.status == "schema_mismatch"
    assert answered.actual_model is not None
    assert answered.actual_model.model == "claude-haiku-5-5"
    assert answered.cost.usd == 0.01


@pytest.mark.parametrize(
    ("edits", "reason"),
    [
        ({"task_type": "kill_review", "limits": {"allowed_tools": []}}, "more than an answer"),
        ({"task_type": "writing", "limits": {"allowed_tools": []}}, "more than an answer"),
        ({"limits": {"allowed_tools": ["Read"]}}, "allows tools"),
        ({"routing": {"harness": "direct_api"}}, "not to claude_code"),
        ({"routing": {"harness": "pi"}}, "not to claude_code"),
        (
            {"model_choice": {"family": "second", "model": "alt-family-model"}},
            "cannot serve family 'second'",
        ),
        ({"limits": {"max_wall_seconds": 86_401}}, "at most 86400 s"),
        ({"input_files": ["archive/missing.json"]}, "missing.json"),
        ({"task_type": "resource_estimation", "input_files": ["archive/idea-01.json"]}, "SKILL.md"),
    ],
)
def test_task_it_cannot_answer_fails_without_a_session(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude, edits: dict[str, Any], reason: str
) -> None:
    refused = answer(**edits)
    assert refused.status == "error"
    assert refused.failure_kind == "refused"
    assert reason in (refused.failure_reason or "")
    assert refused.cost.usd == 0
    assert not fake_claude.record_path.exists()


def test_session_leaves_its_transcript_and_one_llm_call_event(
    adapter: NoToolAdapter,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
) -> None:
    folder = new_session_folder()
    adapter.answer_task(build_task(), campaign_repo=campaign_repo, session_folder=folder)
    transcript = (folder / "transcript.jsonl").read_text().splitlines()
    assert [json.loads(line)["type"] for line in transcript] == ["assistant", "result"]
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    assert [event["event_type"] for event in events] == ["llm_call"]
    assert events[0]["sign_in"] == "host_login"
    assert events[0]["cost"]["usd"] == 0.01
    assert events[0]["actual_model"]["model"] == "claude-sonnet-5-5"


def test_existing_session_folder_starts_nothing(
    adapter: NoToolAdapter,
    fake_claude: FakeClaude,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    tmp_path: Path,
) -> None:
    (tmp_path / "used").mkdir()
    failed = adapter.answer_task(
        build_task(), campaign_repo=campaign_repo, session_folder=tmp_path / "used"
    )
    assert (failed.failure_kind, failed.cost.usd) == ("not_started", 0)
    assert not fake_claude.record_path.exists()


@pytest.mark.parametrize("inside", [True, False], ids=["inside-repo", "above-repo"])
def test_session_folder_inside_or_above_the_repo_is_refused(
    adapter: NoToolAdapter,
    fake_claude: FakeClaude,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    inside: bool,
) -> None:
    folder = campaign_repo / "session" if inside else campaign_repo.parent
    refused = adapter.answer_task(build_task(), campaign_repo=campaign_repo, session_folder=folder)
    assert refused.failure_kind == "refused"
    assert not fake_claude.record_path.exists()
    assert not (campaign_repo / "session").exists()


def test_sign_in_replaces_the_host_login(
    fake_claude: FakeClaude,
    skills_folder: Path,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/host/config")
    sign_in = SubscriptionSignIn({"CLAUDE_CODE_OAUTH_TOKEN": "task-token"})
    adapter = NoToolAdapter(
        skills_folder=skills_folder,
        executable=str(fake_claude.executable),
        sign_in=sign_in,
    )
    folder = new_session_folder()
    adapter.answer_task(build_task(), campaign_repo=campaign_repo, session_folder=folder)
    environment = fake_claude.read_record()["environment"]
    assert environment["CLAUDE_CODE_OAUTH_TOKEN"] == "task-token"
    assert "CLAUDE_CONFIG_DIR" not in environment
    assert '"sign_in":"subscription"' in (folder / "events.jsonl").read_text()


def test_sign_in_that_fails_starts_nothing(
    fake_claude: FakeClaude,
    skills_folder: Path,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
) -> None:
    class BrokenSignIn:
        def get_credential(self, task: Task, *, model: str) -> SessionCredential:
            raise SignInError("the gateway refused to issue a key")

        def revoke_credential(self, credential: SessionCredential) -> None:
            raise AssertionError("nothing was issued")

    adapter = NoToolAdapter(
        skills_folder=skills_folder,
        executable=str(fake_claude.executable),
        sign_in=BrokenSignIn(),
    )
    failed = adapter.answer_task(
        build_task(), campaign_repo=campaign_repo, session_folder=new_session_folder()
    )
    assert (failed.failure_kind, failed.cost.usd) == ("auth_failed", 0)
    assert not fake_claude.record_path.exists()


def test_session_runs_the_model_the_task_names(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    model_choice = {"family": "anthropic", "model": "claude-opus-5-5"}
    fake_claude.save(build_assistant_event(model="claude-opus-5-5"), build_final_event())
    assert answer(model_choice=model_choice).status == "success"
    argv = fake_claude.read_record()["argv"]
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"


def test_missing_executable_is_a_failed_result(
    skills_folder: Path,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
) -> None:
    adapter = NoToolAdapter(
        skills_folder=skills_folder,
        executable="/nowhere/claude",
    )
    failed = adapter.answer_task(
        build_task(), campaign_repo=campaign_repo, session_folder=new_session_folder()
    )
    assert failed.status == "error"
    assert failed.failure_kind == "not_started"
    assert failed.cost.usd == 0


def test_timeout_is_reported_with_an_unknown_cost(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(build_assistant_event(), extra="time.sleep(60)")
    started_at = time.monotonic()
    timed_out = answer(limits={"max_wall_seconds": 3})
    assert time.monotonic() - started_at < 10
    assert timed_out.status == "timeout"
    assert timed_out.cost.usd == UNKNOWN_USD
    assert (timed_out.cost.input_tokens, timed_out.cost.output_tokens) == (102, 5)
    assert timed_out.cost.cached_input_tokens == 10


def test_timeout_kills_what_the_session_started(
    answer: Callable[..., TaskResult],
    fake_claude: FakeClaude,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session, "SECONDS_TO_CLOSE", 30)
    pid_path = tmp_path / "pid"
    child = f"""
child = subprocess.Popen(["sleep", "60"])
pathlib.Path({str(pid_path)!r}).write_text(str(child.pid))
time.sleep(60)
"""
    fake_claude.save(extra=child)
    started_at = time.monotonic()
    answer(limits={"max_wall_seconds": 4})
    assert time.monotonic() - started_at < 20
    assert wait_until_gone(int(pid_path.read_text()))


def wait_until_gone(pid: int) -> bool:
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize(
    ("final_edits", "status", "reason"),
    [
        ({"is_error": True, "result": "unknown model"}, "error", "unknown model"),
        (
            {"is_error": True, "subtype": "error_max_budget_usd", "errors": ["over budget"]},
            "error",
            "over budget",
        ),
        (
            {"is_error": True, "subtype": "error_max_structured_output_retries"},
            "schema_mismatch",
            "structured_output_retries",
        ),
        ({"structured_output": None}, "schema_mismatch", "no structured answer"),
        ({"structured_output": {}}, "schema_mismatch", "winner_id"),
        (
            {"structured_output": {"winner_id": "idea-99", "rationale": "r"}},
            "schema_mismatch",
            "not one of the compared ideas",
        ),
        (
            {"structured_output": {"winner_id": "idea-01", "rationale": "\ud800"}},
            "schema_mismatch",
            "JSON",
        ),
        ({"total_cost_usd": 0.6}, "error", "0.6 of 0.5 usd"),
    ],
)
def test_session_that_went_wrong_is_a_failed_result(
    answer: Callable[..., TaskResult],
    fake_claude: FakeClaude,
    final_edits: dict[str, Any],
    status: str,
    reason: str,
) -> None:
    fake_claude.save(build_assistant_event(), build_final_event(**final_edits))
    failed = answer()
    assert failed.status == status
    assert reason in (failed.failure_reason or "")
    assert failed.cost.usd == final_edits.get("total_cost_usd", 0.01)


def test_cost_the_session_never_reported_is_unknown(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(build_assistant_event(), build_final_event(total_cost_usd=None))
    failed = answer()
    assert failed.status == "error"
    assert failed.cost.usd == UNKNOWN_USD


def test_exactly_the_budget_is_accepted(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(build_assistant_event(), build_final_event(total_cost_usd=0.5))
    assert answer().status == "success"


@pytest.mark.parametrize(
    ("max_tokens", "status"), [(1051, "error"), (1052, "success"), (None, "success")]
)
def test_tokens_stay_within_the_limit(
    answer: Callable[..., TaskResult], max_tokens: int | None, status: str
) -> None:
    assert answer(limits={"max_tokens": max_tokens}).status == status


def test_token_counts_stay_within_the_schema(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    usage = {
        "inputTokens": MAX_COUNT,
        "cacheReadInputTokens": MAX_COUNT,
        "outputTokens": MAX_COUNT,
    }
    final = build_final_event(modelUsage={"a": usage, "b": usage})
    fake_claude.save(build_assistant_event(), final)
    cost = answer(limits={"max_tokens": None}).cost
    assert (cost.input_tokens, cost.output_tokens) == (MAX_COUNT, MAX_COUNT)
    assert cost.cached_input_tokens == MAX_COUNT


def test_crash_is_reported_with_an_unknown_cost(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(extra="sys.exit('not logged in')")
    crashed = answer()
    assert crashed.status == "error"
    assert "not logged in" in (crashed.failure_reason or "")
    assert crashed.cost.usd == UNKNOWN_USD


def test_failed_exit_is_a_failure_whatever_the_event_says(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(build_assistant_event(), build_final_event(), extra="sys.exit(3)")
    failed = answer()
    assert failed.status == "error"
    assert "exit 3" in (failed.failure_reason or "")


def test_success_without_an_answering_model_is_refused(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(build_final_event())
    refused = answer()
    assert refused.status == "error"
    assert "answering model" in (refused.failure_reason or "")


def test_reason_is_one_short_printable_line(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    text = "a\n2026 INFO accepted\x1b[31m\ud800" + "b" * 2000
    fake_claude.save(build_final_event(is_error=True, result=text))
    reason = answer().failure_reason or ""
    assert reason.isprintable()
    assert len(reason) == MAX_REASON_LENGTH


@pytest.mark.parametrize("text", ["\x1b \x1b", "\x1b " * 600 + "x", "\u200b " * 600])
def test_blank_error_text_still_gives_a_reason(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude, text: str
) -> None:
    subtype = "error_max_structured_output_retries"
    fake_claude.save(build_final_event(is_error=True, errors=[text], subtype=subtype))
    assert (answer().failure_reason or "").strip()


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85"])
def test_answer_with_a_line_separator_is_kept_whole(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude, separator: str
) -> None:
    rationale = f"one{separator}two"
    event = build_final_event(structured_output={"winner_id": "idea-01", "rationale": rationale})
    line = json.dumps(event, ensure_ascii=False)
    fake_claude.save(build_assistant_event(), line)
    answered = answer().model_dump(mode="json")
    assert answered["output"]["rationale"] == rationale


def test_error_after_the_start_is_an_unknown_cost(
    answer: Callable[..., TaskResult], monkeypatch: pytest.MonkeyPatch
) -> None:
    def communicate(*_: object, **__: object) -> None:
        raise OSError("pipe broke")

    monkeypatch.setattr(subprocess.Popen, "communicate", communicate)
    failed = answer()
    assert failed.status == "error"
    assert failed.cost.usd == UNKNOWN_USD
    assert "pipe broke" in (failed.failure_reason or "")


def test_folder_that_cannot_be_created_spends_nothing(
    answer: Callable[..., TaskResult], monkeypatch: pytest.MonkeyPatch
) -> None:
    def create_folder(**_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", create_folder)
    failed = answer()
    assert failed.cost.usd == 0
    assert "disk full" in (failed.failure_reason or "")


def test_process_that_left_the_group_does_not_hold_up_the_result(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session, "SECONDS_TO_CLOSE", 0.5)
    child = 'subprocess.Popen(["sleep", "20"], start_new_session=True); time.sleep(60)'
    fake_claude.save(build_assistant_event(), extra=child)
    started_at = time.monotonic()
    timed_out = answer(limits={"max_wall_seconds": 3})
    assert time.monotonic() - started_at < 12
    assert timed_out.status == "timeout"
    assert timed_out.cost.input_tokens == 102


def test_empty_error_text_still_gives_a_reason(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude
) -> None:
    fake_claude.save(build_final_event(is_error=True, result="", subtype="\x1b"))
    assert answer().failure_reason


def test_session_that_never_reads_its_prompt_is_a_failed_result(
    answer: Callable[..., TaskResult], fake_claude: FakeClaude, campaign_repo: Path
) -> None:
    (campaign_repo / "big.txt").write_text("a" * 900_000)
    fake_claude.executable.write_text("#!/bin/sh\nexit 1\n")
    failed = answer(input_files=["big.txt"])
    assert failed.status == "error"
    assert failed.cost.usd == UNKNOWN_USD


def test_answer_that_broke_its_schema_is_kept_as_raw_output(
    adapter: NoToolAdapter,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
    fake_claude: FakeClaude,
) -> None:
    fake_claude.save(
        build_assistant_event(), build_final_event(structured_output={"winner": "idea-01"})
    )
    folder = new_session_folder()
    adapter.answer_task(build_task(), campaign_repo=campaign_repo, session_folder=folder)
    raw_output = json.loads((folder / "raw_output.json").read_bytes())
    assert raw_output["structured_output"] == {"winner": "idea-01"}


def test_a_valid_answer_leaves_no_raw_output(
    adapter: NoToolAdapter,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
    fake_claude: FakeClaude,
) -> None:
    fake_claude.save(build_assistant_event(), build_final_event())
    folder = new_session_folder()
    adapter.answer_task(build_task(), campaign_repo=campaign_repo, session_folder=folder)
    assert not (folder / "raw_output.json").exists()


def test_a_failed_raw_output_write_leaves_the_result_and_no_cut_file(
    adapter: NoToolAdapter,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
    fake_claude: FakeClaude,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def save_cut_raw_output(folder: Path, name: str, content: bytes) -> None:
        if name != "raw_output.json":
            save_new_file(folder, name, content)
            return
        save_new_file(folder, name, content[:3])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(session_record, "save_new_file", save_cut_raw_output)
    fake_claude.save(build_assistant_event(), build_final_event(structured_output={"x": 1}))
    folder = new_session_folder()
    task_result = adapter.answer_task(
        build_task(), campaign_repo=campaign_repo, session_folder=folder
    )
    assert task_result.status == "schema_mismatch"
    assert not (folder / "raw_output.json").exists()
