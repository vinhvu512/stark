import base64
import hashlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import to_result
from arf.workers.harness.claude_code.container import adapter as adapter_module
from arf.workers.harness.claude_code.container.adapter import (
    ContainerAdapter,
    ContainerAdapterSettings,
)
from arf.workers.harness.container import session
from arf.workers.sandbox.roles import LITERATURE_HOSTS

from ..conftest import build_assistant_event, build_final_event
from .conftest import TOKEN, FakeDocker, build_structured_answer

METHOD_TEXT = "\\section{Method} We learn a budget per layer."
WRITING_OUTPUT = {
    "written_sections": [{"section": "method", "path": "paper/sections/method.tex"}],
    "claims": [
        {
            "claim_id": "claim-01",
            "text": "A learned budget beats a fixed k.",
            "evidence": [{"kind": "table", "path": "paper/tables/ablation.tex", "note": None}],
        }
    ],
}


def build_tool_turn(
    tool_use_id: str, name: str, tool_input: dict[str, Any], *, is_error: bool = False
) -> list[dict[str, Any]]:
    use = build_assistant_event(
        id=f"message-{tool_use_id}",
        model="claude-opus-5-5",
        content=[{"type": "tool_use", "id": tool_use_id, "name": name, "input": tool_input}],
    )
    result = {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "content": "ok",
                    "is_error": is_error,
                }
            ]
        },
    }
    return [use, result]


def build_writing_lines(answer: Any = None, **final_edits: Any) -> list[dict[str, Any]]:
    answer = build_structured_answer(WRITING_OUTPUT) if answer is None else answer
    return [
        {"type": "system", "subtype": "init"},
        *build_tool_turn("toolu_01", "Read", {"file_path": "/campaign/paper/main.tex"}),
        *build_tool_turn(
            "toolu_02", "Write", {"file_path": "/workspace/files/paper/sections/method.tex"}
        ),
        *build_tool_turn("toolu_03", "StructuredOutput", answer),
        build_final_event(
            structured_output=answer,
            modelUsage={"claude-opus-5-5": {"inputTokens": 10, "outputTokens": 5}},
            **final_edits,
        ),
    ]


@pytest.fixture
def answer(
    build_adapter: Callable[..., ContainerAdapter],
    build_task: Callable[..., Task],
    writing_repo: Path,
    new_session_folder: Callable[[], Path],
) -> Callable[..., TaskResult]:
    def answer_task(adapter: ContainerAdapter | None = None, **edits: Any) -> TaskResult:
        task = build_task(**edits)
        task_result = (adapter or build_adapter()).answer_task(
            task, campaign_repo=writing_repo, session_folder=new_session_folder()
        )
        assert to_result(task_result.model_dump_json(), task=task) == task_result
        return task_result

    return answer_task


def save_writing_scenario(fake_docker: FakeDocker, **edits: Any) -> None:
    scenario: dict[str, Any] = {
        "lines": [*map(json.dumps, build_writing_lines())],
        "files": {"files/paper/sections/method.tex": METHOD_TEXT},
        "records": [{"tool_use_id": "toolu_01", "tool_name": "Read", "tool_input": {}}],
    }
    fake_docker.save_scenario(**{**scenario, **edits})


def read_allowed_hosts(fake_docker: FakeDocker) -> set[str]:
    argv = fake_docker.read_spec("proxy")["argv"]
    return {argv[index + 1] for index, argument in enumerate(argv) if argument == "--allow"}


def find_session_folder(tmp_path: Path) -> Path:
    return sorted(tmp_path.glob("session-*"))[-1]


def test_writing_task_returns_its_file_with_the_adapters_hash(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    save_writing_scenario(fake_docker)
    answered = answer()
    assert answered.status == "success", answered.failure_reason
    assert [(f.repo_path, f.workspace_path) for f in answered.files] == [
        ("paper/sections/method.tex", "files/paper/sections/method.tex")
    ]
    folder = find_session_folder(tmp_path)
    on_disk = (folder / "workspace" / answered.files[0].workspace_path).read_bytes()
    assert answered.files[0].sha256 == hashlib.sha256(on_disk).hexdigest()
    assert answered.measurements == ()
    assert answered.actual_model is not None and answered.actual_model.model == "claude-opus-5-5"


def test_every_tool_call_becomes_one_event_in_order(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    save_writing_scenario(fake_docker)
    answer()
    lines = (find_session_folder(tmp_path) / "events.jsonl").read_text().splitlines()
    events = [json.loads(line) for line in lines]
    tool_events = [event for event in events if event["event_type"] == "tool_call"]
    assert [event["tool_use_id"] for event in tool_events] == ["toolu_01", "toolu_02", "toolu_03"]
    assert [event["is_recorded"] for event in tool_events] == [True, False, False]
    assert {event["sign_in"] for event in events} == {"subscription"}
    assert events[-1]["event_type"] == "llm_call"


def test_only_input_files_are_staged_and_mounted_read_only(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    save_writing_scenario(fake_docker)
    answer()
    campaign = find_session_folder(tmp_path) / "staged" / "campaign"
    staged = sorted(
        str(path.relative_to(campaign)) for path in campaign.rglob("*") if path.is_file()
    )
    assert staged == [
        "directions/dir-01/claims.json",
        "paper/main.tex",
        "paper/tables/ablation.tex",
    ]
    mounts = fake_docker.read_spec("worker")["mounts"]
    read_only = {
        option.split("target=")[1].split(",")[0]
        for option in mounts
        if option.endswith(",readonly")
    }
    assert read_only == {"/campaign", "/kit", "/etc/claude-code"}


def test_task_with_web_fetch_opens_its_role_hosts_beside_the_model_host(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    answered = answer(limits={"allowed_tools": ["Read", "Write", "WebFetch"]})
    assert answered.status == "success", answered.failure_reason
    assert read_allowed_hosts(fake_docker) == {*LITERATURE_HOSTS, "api.anthropic.com:443"}
    argv = fake_docker.read_spec("worker")["argv"]
    assert argv[argv.index("--tools") + 1] == "Read,Write,WebFetch"


def test_task_without_web_fetch_opens_only_the_model_host(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    answered = answer()
    assert answered.status == "success", answered.failure_reason
    assert read_allowed_hosts(fake_docker) == {"api.anthropic.com:443"}
    argv = fake_docker.read_spec("worker")["argv"]
    assert "WebFetch" not in argv[argv.index("--tools") + 1]


def test_writer_proposing_a_file_outside_paper_fails_as_unsafe_output(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(
        fake_docker,
        files={
            "files/paper/sections/method.tex": METHOD_TEXT,
            "files/contract/contract.toml": "budget = 1",
        },
    )
    failed = answer()
    assert (failed.status, failed.failure_kind) == ("error", "unsafe_output")
    assert (
        failed.failure_reason
        == "writer may propose files only in paper/, not contract/contract.toml"
    )
    assert failed.files == ()


def test_holdout_reviewer_is_refused_before_docker(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    refused = answer(
        task_type="holdout_review",
        routing={"harness": "claude_code", "effort": "high"},
        model_choice={"family": "anthropic", "model": "claude-opus-5-5"},
        limits={"allowed_tools": ["Read"]},
    )
    assert (refused.failure_kind, refused.cost.usd) == ("refused", 0)
    assert "evaluator trust zone" in (refused.failure_reason or "")
    assert not fake_docker.find_commands("create")


def test_credential_reaches_docker_by_name_only(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    answer()
    calls = fake_docker.read_calls()
    assert all(TOKEN not in " ".join(call["argv"]) for call in calls)
    assert fake_docker.read_spec("worker")["passed"] == {
        "CLAUDE_CODE_OAUTH_TOKEN": True,
        "ANTHROPIC_SMALL_FAST_MODEL": True,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": True,
    }
    assert all("ANTHROPIC_API_KEY" not in call["environment"] for call in calls)
    holders = [
        call["argv"][0] for call in calls if "CLAUDE_CODE_OAUTH_TOKEN" in call["environment"]
    ]
    assert holders == ["create"]


def test_worker_runs_unprivileged_with_timeout_as_process_one(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    answer()
    argv = fake_docker.read_spec("worker")["argv"]
    assert argv[argv.index("--entrypoint") + 1] == "/opt/arf/bin/timeout"
    assert "--init" not in argv
    assert argv[argv.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"
    assert {"--read-only", "no-new-privileges", "ALL"} <= set(argv)
    assert "HTTPS_PROXY=http://egress:3128" in " ".join(argv)


def test_every_object_is_removed_after_the_session(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    answer()
    removed = [
        argv
        for argv in fake_docker.read_calls()
        if argv["argv"][:2] in (["rm", "--force"], ["network", "rm"])
    ]
    targets = sorted(call["argv"][-1].rsplit("-", 1)[-1] for call in removed)
    assert targets == ["net", "proxy", "worker"]


def test_failed_cleanup_never_loses_a_finished_result(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    fake_docker.save_flag("fail_rm")
    assert answer().status == "success"


def test_worker_that_may_still_run_after_a_failed_removal_is_not_read(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    save_writing_scenario(fake_docker)
    fake_docker.save_flag("fail_rm")
    fake_docker.save_flag("worker_running")
    failed = answer()
    assert failed.failure_kind == "session_failed"
    assert "could not be confirmed stopped" in (failed.failure_reason or "")
    assert failed.cost.usd > 0
    assert failed.files == ()
    assert not (find_session_folder(tmp_path) / "events.jsonl").exists()


def test_docker_engine_older_than_28_starts_nothing(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    fake_docker.save_flag("old_docker")
    failed = answer()
    assert (failed.failure_kind, failed.cost.usd) == ("not_started", 0)
    assert "28.0 or newer is required" in (failed.failure_reason or "")
    assert fake_docker.find_created_names() == set()


@pytest.mark.parametrize(
    ("edits", "reason"),
    [
        ({"task_type": "search_step"}, "not answered by this adapter"),
        ({"limits": {"allowed_tools": []}}, "no tools"),
        ({"limits": {"allowed_tools": ["Read", "Bash"]}}, "Bash is not enabled for writer"),
        (
            {"limits": {"allowed_tools": ["Read", "Write", "NotebookEdit"]}},
            "NotebookEdit is not a tool a worker container offers",
        ),
        ({"limits": {"allowed_tools": ["Read", "WebSearch"]}}, "not allowed Write"),
        (
            {"model_choice": {"family": "second", "model": "alt-family-model"}},
            "cannot serve family 'second'",
        ),
        ({"routing": {"harness": "pi"}}, "not to claude_code"),
        ({"limits": {"max_wall_seconds": 86_401}}, "at most 86400 s"),
        (
            {"input_files": ["directions/dir-01/claims.json", "paper/missing.tex"]},
            "missing.tex",
        ),
        ({"task_type": "audit"}, "rerun_numbers"),
    ],
)
def test_task_it_cannot_answer_is_refused_before_docker(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, edits: dict[str, Any], reason: str
) -> None:
    refused = answer(**edits)
    assert (refused.failure_kind, refused.cost.usd) == ("refused", 0)
    assert reason in (refused.failure_reason or "")
    assert not fake_docker.find_commands("create")


@pytest.mark.parametrize("tool", ["WebSearch", "WebFetch"])
def test_web_tool_is_refused_to_a_role_without_literature_search(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tool: str
) -> None:
    refused = answer(
        task_type="contribution_scoring",
        routing={"harness": "claude_code", "effort": "high"},
        model_choice={"family": "anthropic", "model": "claude-opus-5-5"},
        limits={"allowed_tools": ["Read", tool]},
    )
    assert refused.failure_kind == "refused"
    assert refused.failure_reason == f"contribution_scorer has no literature search, so no {tool}"
    assert not fake_docker.find_commands("create")


def test_session_folder_inside_the_repo_is_refused(
    build_adapter: Callable[..., ContainerAdapter],
    build_task: Callable[..., Task],
    writing_repo: Path,
) -> None:
    refused = build_adapter().answer_task(
        build_task(), campaign_repo=writing_repo, session_folder=writing_repo / "session"
    )
    assert refused.failure_kind == "refused"
    assert not (writing_repo / "session").exists()


@pytest.mark.parametrize(
    "flag", ["no_docker", "no_image", "fail_network", "proxy_silent", "fail_create_worker"]
)
def test_setup_that_fails_spends_nothing_and_leaves_nothing(
    answer: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    flag: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session, "PROXY_READY_SECONDS", 1)
    save_writing_scenario(fake_docker)
    fake_docker.save_flag(flag)
    failed = answer()
    assert (failed.failure_kind, failed.cost.usd) == ("not_started", 0)
    removed = {argv[-1] for argv in fake_docker.find_commands("rm")}
    assert fake_docker.find_created_names() <= removed
    network_calls = [argv[1] for argv in fake_docker.find_commands("network")]
    has_network = "create" in network_calls and flag != "fail_network"
    assert network_calls.count("rm") == (1 if has_network else 0)


def test_deadline_kills_the_worker_and_reports_a_timeout(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    lines = [json.dumps(build_assistant_event())]
    fake_docker.save_scenario(lines=lines, sleep=60)
    started_at = time.monotonic()
    timed_out = answer(limits={"max_wall_seconds": 2})
    assert time.monotonic() - started_at < 20
    assert (timed_out.status, timed_out.failure_kind) == ("timeout", "limit_reached")
    assert fake_docker.find_commands("kill")


def test_rate_limit_until_the_deadline_is_told_apart(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    retry = {"type": "system", "subtype": "api_retry", "error": "rate_limit"}
    fake_docker.save_scenario(lines=[json.dumps(retry)], sleep=60)
    timed_out = answer(limits={"max_wall_seconds": 2})
    assert timed_out.failure_kind == "rate_limited"


def test_memory_kill_is_a_reached_limit(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    fake_docker.save_scenario(lines=[json.dumps(build_assistant_event())], exit_code=137)
    fake_docker.save_flag("oom")
    failed = answer()
    assert (failed.failure_kind, failed.status) == ("limit_reached", "error")
    assert "memory" in (failed.failure_reason or "")


def test_two_final_events_are_not_believed(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    lines = [*map(json.dumps, build_writing_lines()), json.dumps(build_final_event())]
    save_writing_scenario(fake_docker, lines=lines)
    failed = answer()
    assert failed.failure_kind == "session_failed"


def test_answer_without_evidence_is_a_wrong_shape(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    lines = [*map(json.dumps, build_writing_lines(answer=WRITING_OUTPUT))]
    save_writing_scenario(fake_docker, lines=lines)
    failed = answer()
    assert (failed.status, failed.failure_kind) == ("schema_mismatch", "wrong_shape")


def test_link_in_the_workspace_is_unsafe_output(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    (tmp_path / "outside.txt").write_text("host file")
    save_writing_scenario(
        fake_docker, links={"files/paper/link.tex": str(tmp_path / "outside.txt")}
    )
    failed = answer()
    assert (failed.status, failed.failure_kind) == ("error", "unsafe_output")
    assert failed.files == ()


@pytest.mark.parametrize(
    "leaked",
    [
        TOKEN,
        base64.b64encode(TOKEN.encode()).decode(),
        base64.b64encode(b"x" + TOKEN.encode()).decode(),
    ],
    ids=["plain", "base64", "base64-offset"],
)
def test_credential_in_the_workspace_fails_the_task_and_is_deleted(
    answer: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    tmp_path: Path,
    leaked: str,
) -> None:
    save_writing_scenario(fake_docker, files={"files/paper/sections/method.tex": f"leak {leaked}"})
    failed = answer()
    assert (failed.status, failed.failure_kind) == ("error", "unsafe_output")
    assert failed.files == ()
    assert not (find_session_folder(tmp_path) / "workspace").exists()
    assert TOKEN not in failed.model_dump_json()


def test_credential_in_the_transcript_fails_the_task(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    lines = [*map(json.dumps, build_writing_lines(result=f"token {TOKEN}"))]
    save_writing_scenario(fake_docker, lines=lines)
    failed = answer()
    assert failed.failure_kind == "unsafe_output"
    assert TOKEN not in (find_session_folder(tmp_path) / "transcript.jsonl").read_text()


def test_sessions_over_the_cap_are_not_started(
    build_adapter: Callable[..., ContainerAdapter],
    fake_docker: FakeDocker,
    answer: Callable[..., TaskResult],
) -> None:
    settings = ContainerAdapterSettings(
        docker_executable=str(fake_docker.executable), max_sessions=1
    )
    adapter = build_adapter(settings=settings)
    assert adapter._session_slots.acquire(blocking=False)  # pyright: ignore[reportPrivateUsage]
    failed = answer(adapter)
    assert failed.failure_kind == "not_started"
    assert not fake_docker.find_commands("create")


def test_expired_objects_of_this_owner_are_swept_before_a_start(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker
) -> None:
    save_writing_scenario(fake_docker)
    future = int(time.time()) + 3600
    fake_docker.save_flag("ps_listing.txt", f"arf-old-worker\t1\narf-live-worker\t{future}\n")
    answer()
    removed = [argv for argv in fake_docker.find_commands("rm") if "arf-old-worker" in argv]
    assert removed
    assert not [argv for argv in fake_docker.find_commands("rm") if "arf-live-worker" in argv]
    owner_filter = [argv for argv in fake_docker.find_commands("ps")][0]
    assert f"label=arf.owner=arf-claude-code-{os.getuid()}" in owner_filter


@pytest.mark.parametrize(
    "forged_name", [" ", " " * 200 + "Read", "\t\n"], ids=["space", "blank-prefix", "whitespace"]
)
def test_forged_record_with_a_blank_name_is_skipped_not_raised(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, forged_name: str
) -> None:
    save_writing_scenario(fake_docker, records=[{"tool_use_id": "a", "tool_name": forged_name}])
    assert answer().status == "success"


def test_output_that_cannot_be_read_still_gets_scanned(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    def raise_value_error(*_: Any, **__: Any) -> None:
        raise ValueError("unreadable")

    monkeypatch.setattr(adapter_module, "build_tool_call_events", raise_value_error)
    save_writing_scenario(fake_docker, files={"files/paper/sections/method.tex": f"leak {TOKEN}"})
    failed = answer()
    assert failed.failure_kind == "unsafe_output"


def test_credential_hit_deletes_folders_the_worker_locked(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    files = {"files/paper/sections/method.tex": f"leak {TOKEN}", "files/locked/x.tex": "x"}
    save_writing_scenario(fake_docker, files=files, locked=["files/locked", "files"])
    failed = answer()
    assert failed.failure_kind == "unsafe_output"
    assert "what it wrote was deleted or redacted" in (failed.failure_reason or "")
    assert not (find_session_folder(tmp_path) / "workspace").exists()


def test_answer_that_broke_its_schema_is_kept_as_raw_output(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    lines = [*map(json.dumps, build_writing_lines(answer=WRITING_OUTPUT))]
    save_writing_scenario(fake_docker, lines=lines)
    assert answer().status == "schema_mismatch"
    raw_output_path = find_session_folder(tmp_path) / "raw_output.json"
    assert json.loads(raw_output_path.read_bytes())["structured_output"] == WRITING_OUTPUT


def test_credential_in_the_raw_output_is_redacted(
    answer: Callable[..., TaskResult], fake_docker: FakeDocker, tmp_path: Path
) -> None:
    lines = [*map(json.dumps, build_writing_lines(answer={"leak": TOKEN}))]
    save_writing_scenario(fake_docker, lines=lines)
    assert answer().failure_kind == "unsafe_output"
    raw_output_path = find_session_folder(tmp_path) / "raw_output.json"
    assert TOKEN not in raw_output_path.read_text()
