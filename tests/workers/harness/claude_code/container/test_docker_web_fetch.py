"""WebFetch in a real worker container, through the egress proxy, against a stand-in model API."""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task
from arf.workers.harness.claude_code.container import adapter as adapter_module
from arf.workers.harness.claude_code.container.adapter import (
    ContainerAdapter,
    ContainerAdapterSettings,
)
from arf.workers.sandbox.network import PROXY_ALIAS, PROXY_PORT, EgressPlan, build_egress_plan

from .conftest import DOCKER_TEST_IMAGE as IMAGE
from .conftest import DOCKER_TEST_OWNER as OWNER
from .model_api_stand_in import serve_model_api
from .test_adapter import METHOD_TEXT, WRITING_OUTPUT
from .test_docker_session import StandInSubscription

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("ARF_DOCKER_TESTS") != "1",
        reason="starts real containers and fetches a public API; set ARF_DOCKER_TESTS=1",
    ),
    pytest.mark.usefixtures("assert_no_docker_leftovers"),
]
ALLOWED_URL = "https://api.openalex.org/works?search=attention&per-page=1"
REFUSED_URL = "https://example.com/"


def build_scholarly_plan(
    allowed_hosts: frozenset[str], credential_variables: dict[str, str]
) -> EgressPlan:
    plan = build_egress_plan(allowed_hosts | {"api.openalex.org:443"}, credential_variables)
    # Claude Code sends even its plain-http model calls through HTTPS_PROXY,
    # unless NO_PROXY names the relay.
    proxy_variables = {"HTTPS_PROXY": f"http://{PROXY_ALIAS}:{PROXY_PORT}", "NO_PROXY": PROXY_ALIAS}
    return plan._replace(worker_variables={**plan.worker_variables, **proxy_variables})


def allow_every_tool(*args: object, **kwargs: object) -> None:
    return None


def build_fetch_turns() -> list[dict[str, Any]]:
    fetches: list[dict[str, Any]] = [
        {"tool": "WebFetch", "input": {"url": url, "prompt": "Give the first title."}}
        for url in (ALLOWED_URL, REFUSED_URL)
    ]
    write = {
        "tool": "Write",
        "input": {
            "file_path": "/workspace/files/paper/sections/method.tex",
            "content": METHOD_TEXT,
        },
    }
    answer: dict[str, Any] = {
        "tool": "StructuredOutput",
        "input": {"output": WRITING_OUTPUT, "evidence": []},
    }
    return [*fetches, write, answer]


def test_web_fetch_reaches_an_allowed_host_and_is_refused_elsewhere(
    monkeypatch: pytest.MonkeyPatch,
    container_skills: Path,
    writing_repo: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
) -> None:
    monkeypatch.setattr(adapter_module, "find_refused_tool", allow_every_tool)
    monkeypatch.setattr(adapter_module, "build_egress_plan", build_scholarly_plan)
    task = build_task(limits={"allowed_tools": ["Read", "Write", "WebFetch"]})
    folder = new_session_folder()
    with serve_model_api(build_fetch_turns()) as model_api:
        adapter = ContainerAdapter(
            skills_folder=container_skills,
            sign_in=StandInSubscription(model_api.url),
            settings=ContainerAdapterSettings(image=IMAGE, owner=OWNER),
        )
        answered = adapter.answer_task(task, campaign_repo=writing_repo, session_folder=folder)
    assert answered.status == "success", answered.failure_reason
    egress = [json.loads(line) for line in (folder / "egress.jsonl").read_text().splitlines()]
    connects = {(line["host"], line["allowed"]) for line in egress if line["event"] == "connect"}
    assert connects == {("api.openalex.org", True), ("example.com", False)}
    page_models = {
        request["body"]["model"]
        for request in model_api.requests
        if not request["body"].get("tools")
    }
    assert page_models == {task.model_choice.model if task.model_choice else ""}
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    fetches = [event for event in events if event.get("tool_name") == "WebFetch"]
    assert len(fetches) == 2
    assert all(event["is_recorded"] for event in fetches)
