import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task
from arf.workers.harness.claude_session import SessionReport, build_environment, to_report
from arf.workers.harness.no_tool_adapter import NoToolAdapter

from .conftest import FakeClaude, build_assistant_event, build_final_event


def read_report(*events: dict[str, Any] | str) -> SessionReport:
    lines = [event if isinstance(event, str) else json.dumps(event) for event in events]
    return to_report(lines, was_timed_out=False, exit_code=0, stderr="")


@pytest.fixture
def record(
    adapter: NoToolAdapter,
    fake_claude: FakeClaude,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.setenv("CLAUDECODE", "1")
    adapter.answer_task(build_task(), campaign_repo=campaign_repo)
    return fake_claude.read_record()


def get_option(record: dict[str, Any], name: str) -> str:
    argv: list[str] = record["argv"]
    return argv[argv.index(name) + 1]


def test_session_has_no_tools_and_no_customizations(record: dict[str, Any]) -> None:
    assert get_option(record, "--tools") == ""
    assert get_option(record, "--setting-sources") == ""
    flags = {
        "--print",
        "--safe-mode",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
    }
    assert flags <= set(record["argv"])


def test_session_never_falls_back_to_another_model(record: dict[str, Any]) -> None:
    assert "--fallback-model" not in record["argv"]


def test_session_gets_the_routing_and_the_limits(record: dict[str, Any]) -> None:
    assert get_option(record, "--model") == "claude-sonnet-5-5"
    assert get_option(record, "--effort") == "medium"
    assert get_option(record, "--max-budget-usd") == "0.5"
    assert get_option(record, "--max-turns") == "1"
    assert json.loads(get_option(record, "--json-schema"))["required"] == ["winner_id", "rationale"]


def test_no_turn_limit_passes_no_turn_option(
    adapter: NoToolAdapter,
    fake_claude: FakeClaude,
    campaign_repo: Path,
    build_task: Callable[..., Task],
) -> None:
    adapter.answer_task(build_task(limits={"max_turns": None}), campaign_repo=campaign_repo)
    assert "--max-turns" not in fake_claude.read_record()["argv"]


def test_session_starts_in_a_folder_with_only_its_prompt(record: dict[str, Any]) -> None:
    assert record["file_names"] == ["system-prompt.md"]
    assert not Path(record["folder"]).exists()


def test_session_reads_the_prompt_from_its_input(record: dict[str, Any]) -> None:
    assert record["system_prompt"].endswith("skill text of tournament")
    assert json.loads(record["stdin"])["files"][0]["path"] == "archive/idea-01.json"


def test_session_sees_only_the_files_and_the_skill_of_its_task(record: dict[str, Any]) -> None:
    seen_text = record["stdin"] + record["system_prompt"]
    assert "not-for-this-task" not in seen_text
    assert "kill-review" not in seen_text


def test_session_inherits_no_key_and_no_parent_session(record: dict[str, Any]) -> None:
    assert "ANTHROPIC_API_KEY" not in record["environment"]
    assert "CLAUDECODE" not in record["environment"]


def test_environment_keeps_what_the_max_login_needs() -> None:
    kept = build_environment({"HOME": "h", "CLAUDE_CODE_OAUTH_TOKEN": "t", "OTHER": "o"})
    assert kept == {
        "HOME": "h",
        "CLAUDE_CODE_OAUTH_TOKEN": "t",
        "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
        "CLAUDE_CODE_DISABLE_ULTRATHINK": "1",
    }


def test_tokens_come_from_the_final_event() -> None:
    report = read_report(build_assistant_event(), build_final_event())
    assert (report.input_tokens, report.output_tokens) == (1202, 50)


def test_tokens_of_a_killed_session_come_from_its_messages() -> None:
    growing_usage = {"input_tokens": 2, "output_tokens": 9}
    report = read_report(
        build_assistant_event(),
        build_assistant_event(usage=growing_usage),
        build_assistant_event(id="message-2"),
    )
    assert (report.input_tokens, report.output_tokens) == (114, 14)


def test_answering_model_is_the_last_one_that_spoke() -> None:
    report = read_report(
        build_assistant_event(),
        build_assistant_event(id="message-2", model="claude-opus-5-5"),
        build_assistant_event(id="message-3", model="<synthetic>"),
    )
    assert report.answering_model == "claude-opus-5-5"


@pytest.mark.parametrize(
    "noise",
    ["", "not json", "[]", '{"type": "system"}', '{"type": "result"}', "[" * 200_000],
    ids=["empty", "text", "list", "unknown", "incomplete", "deep"],
)
def test_unknown_events_are_skipped(noise: str) -> None:
    report = read_report(noise, build_final_event(), noise)
    assert report.final is not None
    assert report.final.total_cost_usd == 0.01


@pytest.mark.parametrize("model", ["", " ", "\ud800"])
def test_unusable_model_name_is_not_an_answering_model(model: str) -> None:
    assert read_report(build_assistant_event(model=model)).answering_model is None


def test_unencodable_error_text_keeps_the_event_and_its_cost() -> None:
    report = read_report(build_final_event(result="\ud800", errors=["\ud800"], subtype="\ud800"))
    assert report.final is not None
    assert report.final.total_cost_usd == 0.01


@pytest.mark.parametrize(
    "edits",
    [
        {"errors": None},
        {"result": 5},
        {"modelUsage": None},
        {"modelUsage": {"claude-sonnet-5-5": {"inputTokens": 1.5}}},
    ],
)
def test_odd_optional_field_keeps_the_event_and_its_cost(edits: dict[str, Any]) -> None:
    report = read_report(build_assistant_event(), build_final_event(**edits))
    assert report.final is not None
    assert report.final.total_cost_usd == 0.01
    assert report.input_tokens in (112, 1202)


@pytest.mark.parametrize("usd", [-1, "lots", float("nan")])
def test_impossible_cost_is_no_cost(usd: object) -> None:
    report = read_report(build_final_event(total_cost_usd=usd))
    assert report.final is not None
    assert report.final.total_cost_usd is None


def test_final_event_without_an_error_flag_is_no_final_event() -> None:
    event = build_final_event()
    del event["is_error"]
    assert read_report(event).final is None


@pytest.mark.parametrize("usage", [None, {"input_tokens": -1}])
def test_odd_usage_keeps_the_answering_model(usage: object) -> None:
    report = read_report(build_assistant_event(usage=usage))
    assert report.answering_model == "claude-sonnet-5-5"
    assert report.input_tokens == 0


def test_uncached_message_counts_its_own_tokens() -> None:
    usage = {"input_tokens": 3, "cache_read_input_tokens": None, "output_tokens": 1}
    assert read_report(build_assistant_event(usage=usage)).input_tokens == 3
