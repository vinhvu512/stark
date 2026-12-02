import json
from collections.abc import Callable
from pathlib import Path

import pytest

from arf.schemas.tasks.validation import to_task
from arf.workers.harness.claude_code.gateway_sign_in import GatewaySignIn
from arf.workers.harness.claude_code.no_tool.adapter import NoToolAdapter

from ..conftest import build_assistant_event, build_final_event
from ..gateway_stand_in import ADMIN_KEY, TASK_KEY, StandInGateway
from .conftest import SAMPLES, FakeClaude


@pytest.fixture
def gateway_sign_in(gateway: StandInGateway) -> GatewaySignIn:
    return GatewaySignIn(
        gateway_url=gateway.url,
        environment={"ARF_GATEWAY_ADMIN_KEY": ADMIN_KEY},
        request_timeout_seconds=2,
    )


def test_no_tool_adapter_uses_the_gateway_key_and_deletes_it(
    fake_claude: FakeClaude,
    skills_folder: Path,
    campaign_repo: Path,
    gateway: StandInGateway,
    gateway_sign_in: GatewaySignIn,
    new_session_folder: Callable[[], Path],
) -> None:

    adapter = NoToolAdapter(
        skills_folder=skills_folder,
        executable=str(fake_claude.executable),
        sign_in=gateway_sign_in,
    )
    task = to_task((SAMPLES / "tournament" / "task.json").read_text())
    answered = adapter.answer_task(
        task, campaign_repo=campaign_repo, session_folder=new_session_folder()
    )
    assert answered.status == "success", answered.failure_reason
    environment = fake_claude.read_record()["environment"]
    assert environment["ANTHROPIC_AUTH_TOKEN"] == TASK_KEY
    assert environment["ANTHROPIC_BASE_URL"] == gateway.url
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in environment
    assert ADMIN_KEY not in json.dumps(environment)
    assert sum(request.path == "/key/delete" for request in gateway.received) == 1


def test_no_tool_gateway_session_answered_by_another_model_fails(
    fake_claude: FakeClaude,
    skills_folder: Path,
    campaign_repo: Path,
    gateway_sign_in: GatewaySignIn,
    new_session_folder: Callable[[], Path],
) -> None:
    fake_claude.save(build_assistant_event(model="cheap-model"), build_final_event())
    adapter = NoToolAdapter(
        skills_folder=skills_folder,
        executable=str(fake_claude.executable),
        sign_in=gateway_sign_in,
    )
    task = to_task((SAMPLES / "tournament" / "task.json").read_text())
    failed = adapter.answer_task(
        task, campaign_repo=campaign_repo, session_folder=new_session_folder()
    )
    assert failed.failure_kind == "session_failed"
    assert "cheap-model" in (failed.failure_reason or "")
