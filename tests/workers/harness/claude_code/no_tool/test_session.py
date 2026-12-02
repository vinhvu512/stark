import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task
from arf.workers.harness.claude_code.no_tool.adapter import NoToolAdapter
from arf.workers.harness.claude_code.no_tool.session import build_environment

from .conftest import FakeClaude


@pytest.fixture
def record(
    adapter: NoToolAdapter,
    fake_claude: FakeClaude,
    campaign_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.setenv("CLAUDECODE", "1")
    adapter.answer_task(
        build_task(), campaign_repo=campaign_repo, session_folder=new_session_folder()
    )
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
    new_session_folder: Callable[[], Path],
) -> None:
    task = build_task(limits={"max_turns": None})
    adapter.answer_task(task, campaign_repo=campaign_repo, session_folder=new_session_folder())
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
    kept = build_environment({"HOME": "h", "CLAUDE_CODE_OAUTH_TOKEN": "t", "OTHER": "o"}, None)
    assert kept == {
        "HOME": "h",
        "CLAUDE_CODE_OAUTH_TOKEN": "t",
        "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
        "CLAUDE_CODE_DISABLE_ULTRATHINK": "1",
    }
