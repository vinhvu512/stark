import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.events import SignInMode
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import to_result
from arf.workers.harness.claude_code.container import staging
from arf.workers.harness.claude_code.container.adapter import ContainerAdapter
from arf.workers.harness.claude_code.gateway_sign_in import GatewaySignIn
from arf.workers.harness.claude_code.sign_in import SessionCredential
from arf.workers.harness.container.frozen_commit import FrozenCommitSetupError
from arf.workers.sandbox.roles import CITATION_HOSTS, LITERATURE_HOSTS

from ..conftest import build_assistant_event, build_final_event
from ..gateway_stand_in import ADMIN_KEY, TASK_KEY, StandInGateway
from .conftest import FakeDocker, build_structured_answer
from .test_adapter import build_writing_lines, read_allowed_hosts, save_writing_scenario

AUDIT_OUTPUT = {
    "has_passed": True,
    "completed_checks": ["leakage", "method_vs_code"],
    "findings": [],
}


@pytest.fixture
def gateway_sign_in(gateway: StandInGateway) -> GatewaySignIn:
    return GatewaySignIn(
        gateway_url=gateway.url,
        environment={"ARF_GATEWAY_ADMIN_KEY": ADMIN_KEY},
        request_timeout_seconds=2,
    )


@pytest.fixture
def answer_with(
    build_task: Callable[..., Task],
    writing_repo: Path,
    new_session_folder: Callable[[], Path],
) -> Callable[..., TaskResult]:
    def answer_task(
        adapter: ContainerAdapter, *, repo: Path | None = None, **edits: Any
    ) -> TaskResult:
        task = build_task(**edits)
        task_result = adapter.answer_task(
            task, campaign_repo=repo or writing_repo, session_folder=new_session_folder()
        )
        assert to_result(task_result.model_dump_json(), task=task) == task_result
        return task_result

    return answer_task


def count_deleted_keys(gateway: StandInGateway) -> int:
    return sum(1 for request in gateway.received if request.path == "/key/delete")


def test_gateway_session_gets_a_task_key_through_the_relay(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    gateway: StandInGateway,
    gateway_sign_in: GatewaySignIn,
    tmp_path: Path,
) -> None:
    save_writing_scenario(fake_docker)
    answered = answer_with(build_adapter(sign_in=gateway_sign_in))
    assert answered.status == "success", answered.failure_reason
    worker = fake_docker.read_spec("worker")
    assert set(worker["passed"]) == {
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_MODEL",
        "ANTHROPIC_SMALL_FAST_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS",
    }
    assert "--env=ANTHROPIC_BASE_URL=http://egress:8080" in worker["argv"]
    proxy = fake_docker.read_spec("proxy")["argv"]
    port = gateway.url.rsplit(":", 1)[1]
    assert f"8080=host.docker.internal:{port}" in proxy
    assert "--add-host=host.docker.internal:host-gateway" in proxy
    assert "--allow" not in proxy
    assert count_deleted_keys(gateway) == 1
    calls = json.dumps([call["argv"] for call in fake_docker.read_calls()])
    assert TASK_KEY not in calls and ADMIN_KEY not in calls
    events = (sorted(tmp_path.glob("session-*"))[-1] / "events.jsonl").read_text()
    assert '"sign_in":"gateway"' in events


def test_gateway_session_with_web_fetch_keeps_model_calls_on_the_relay(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    gateway_sign_in: GatewaySignIn,
) -> None:
    save_writing_scenario(fake_docker)
    answered = answer_with(
        build_adapter(sign_in=gateway_sign_in),
        limits={"allowed_tools": ["Read", "Write", "WebFetch"]},
    )
    assert answered.status == "success", answered.failure_reason
    assert read_allowed_hosts(fake_docker) == LITERATURE_HOSTS
    worker = fake_docker.read_spec("worker")
    assert "--env=HTTPS_PROXY=http://egress:3128" in worker["argv"]
    assert "--env=NO_PROXY=egress" in worker["argv"]
    assert not {"HTTPS_PROXY", "NO_PROXY", "ANTHROPIC_BASE_URL"} & set(worker["passed"])
    assert "ARF_GATEWAY_ADMIN_KEY" not in json.dumps(worker)


@pytest.mark.parametrize(
    ("flag", "scenario", "limits"),
    [
        ("fail_create_worker", {}, {}),
        (
            None,
            {"lines": [json.dumps(build_assistant_event())], "sleep": 60},
            {"max_wall_seconds": 2},
        ),
        (None, {"lines": [], "exit_code": 1, "stderr": "crash"}, {}),
    ],
    ids=["not-started", "timeout", "crash"],
)
def test_task_key_is_deleted_however_the_session_ends(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    gateway: StandInGateway,
    gateway_sign_in: GatewaySignIn,
    flag: str | None,
    scenario: dict[str, Any],
    limits: dict[str, Any],
) -> None:
    save_writing_scenario(fake_docker, **scenario)
    if flag is not None:
        fake_docker.save_flag(flag)
    failed = answer_with(build_adapter(sign_in=gateway_sign_in), limits=limits)
    assert failed.status != "success"
    assert count_deleted_keys(gateway) == 1


def test_gateway_that_answers_with_another_model_fails_the_task(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    gateway_sign_in: GatewaySignIn,
) -> None:
    swapped = [
        build_assistant_event(model="cheap-model"),
        build_final_event(structured_output=build_structured_answer({})),
    ]
    lines = [json.dumps(line) for line in [*build_writing_lines()[:-1], *swapped]]
    save_writing_scenario(fake_docker, lines=lines)
    failed = answer_with(build_adapter(sign_in=gateway_sign_in))
    assert failed.failure_kind == "session_failed"
    assert "cheap-model" in (failed.failure_reason or "")


class HostWithoutPortSignIn:
    def get_credential(self, task: Task, *, model: str) -> SessionCredential:
        return SessionCredential(SignInMode.GATEWAY, {}, frozenset({"no-port"}), ())

    def revoke_credential(self, credential: SessionCredential) -> None:
        pass


def test_sign_in_whose_hosts_cannot_become_a_proxy_allow_list_starts_nothing(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
) -> None:
    save_writing_scenario(fake_docker)
    failed = answer_with(build_adapter(sign_in=HostWithoutPortSignIn()))
    assert (failed.failure_kind, failed.cost.usd) == ("not_started", 0)
    assert not fake_docker.find_commands("create")


def test_gateway_that_refuses_the_admin_key_starts_nothing(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    gateway: StandInGateway,
    gateway_sign_in: GatewaySignIn,
) -> None:
    gateway.status = 401
    failed = answer_with(build_adapter(sign_in=gateway_sign_in))
    assert (failed.failure_kind, failed.cost.usd) == ("auth_failed", 0)
    assert not fake_docker.find_commands("create")


def save_git_commit(repo: Path, files: dict[str, str]) -> str:
    environment = {
        "PATH": os.environ["PATH"],
        "HOME": str(repo.parent),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    for arguments in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "freeze"]):
        subprocess.run(["git", "-C", str(repo), *arguments], env=environment, check=True)
    revision = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        env=environment,
        check=True,
        capture_output=True,
    )
    return revision.stdout.decode().strip()


@pytest.fixture
def audit_repo(tmp_path: Path) -> tuple[Path, str]:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = tmp_path / "audit-repo"
    repo.mkdir()
    commit = save_git_commit(
        repo,
        {
            "paper/main.tex": "\\cite{x}",
            "code/train.py": "print(1)",
            ".gitattributes": "code/train.py export-ignore\n",
        },
    )
    (repo / "code" / "train.py").write_text("changed after the freeze")
    return repo, commit


def test_audit_reads_its_whole_frozen_commit_with_bash(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    audit_repo: tuple[Path, str],
    tmp_path: Path,
) -> None:
    repo, commit = audit_repo
    answer = build_structured_answer(AUDIT_OUTPUT)
    lines = [build_assistant_event(), build_final_event(structured_output=answer)]
    fake_docker.save_scenario(lines=lines, files={"files/paper/main.tex": "rewritten"})
    answered = answer_with(
        build_adapter(),
        repo=repo,
        task_type="audit",
        input={"frozen_commit": commit, "checks": ["leakage", "method_vs_code"]},
    )
    assert answered.status == "success", answered.failure_reason
    assert answered.files == ()
    campaign = sorted(tmp_path.glob("session-*"))[-1] / "staged" / "campaign"
    assert (campaign / "code" / "train.py").read_text() == "print(1)"
    assert not (campaign / ".git").exists()
    argv = fake_docker.read_spec("worker")["argv"]
    assert argv[argv.index("--tools") + 1] == "Read,Bash"


def test_bash_audit_that_includes_citations_is_refused(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    audit_repo: tuple[Path, str],
) -> None:
    repo, commit = audit_repo
    refused = answer_with(
        build_adapter(),
        repo=repo,
        task_type="audit",
        input={"frozen_commit": commit, "checks": ["citations", "leakage"]},
    )
    assert (refused.failure_kind, refused.cost.usd) == ("refused", 0)
    assert "citations" in (refused.failure_reason or "")
    assert not fake_docker.find_commands("create")


def test_citation_audit_with_web_fetch_reaches_only_the_citation_hosts(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    audit_repo: tuple[Path, str],
) -> None:
    repo, commit = audit_repo
    output = {"has_passed": True, "completed_checks": ["citations"], "findings": []}
    answer = build_structured_answer(output)
    fake_docker.save_scenario(
        lines=[build_assistant_event(), build_final_event(structured_output=answer)]
    )
    answered = answer_with(
        build_adapter(),
        repo=repo,
        task_type="audit",
        input={"frozen_commit": commit, "checks": ["citations"]},
        limits={"allowed_tools": ["Read", "WebFetch"]},
    )
    assert answered.status == "success", answered.failure_reason
    assert read_allowed_hosts(fake_docker) == {*CITATION_HOSTS, "api.anthropic.com:443"}


def test_audit_without_a_bash_role_is_refused(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    audit_repo: tuple[Path, str],
) -> None:
    repo, commit = audit_repo
    refused = answer_with(
        build_adapter(bash_roles=frozenset()),
        repo=repo,
        task_type="audit",
        input={"frozen_commit": commit, "checks": ["leakage"]},
    )
    assert refused.failure_kind == "refused"
    assert "Bash" in (refused.failure_reason or "")
    assert not fake_docker.find_commands("create")


def test_audit_of_a_commit_that_is_not_there_is_refused(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    audit_repo: tuple[Path, str],
) -> None:
    repo, _ = audit_repo
    refused = answer_with(
        build_adapter(),
        repo=repo,
        task_type="audit",
        input={"frozen_commit": "0" * 40, "checks": ["leakage"]},
    )
    assert (refused.failure_kind, refused.cost.usd) == ("refused", 0)
    assert not fake_docker.find_commands("create")


def test_audit_whose_git_fails_to_run_is_not_started_rather_than_refused(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    audit_repo: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_to_run_git(*arguments: Any) -> list[str]:
        raise FrozenCommitSetupError("git ls-tree did not run: TimeoutExpired")

    monkeypatch.setattr(staging, "save_frozen_tree", fail_to_run_git)
    repo, commit = audit_repo
    failed = answer_with(
        build_adapter(),
        repo=repo,
        task_type="audit",
        input={"frozen_commit": commit, "checks": ["leakage"]},
    )
    assert (failed.failure_kind, failed.cost.usd) == ("not_started", 0)
    assert not fake_docker.find_commands("create")


def test_bash_cannot_be_enabled_for_another_role(
    container_skills: Path, fake_docker: FakeDocker
) -> None:
    from arf.schemas.tasks.task import Role
    from arf.workers.harness.claude_code.sign_in import SubscriptionSignIn

    from .conftest import TOKEN

    with pytest.raises(ValueError, match="writer may never be given Bash"):
        ContainerAdapter(
            skills_folder=container_skills,
            sign_in=SubscriptionSignIn({"CLAUDE_CODE_OAUTH_TOKEN": TOKEN}),
            bash_roles=frozenset({Role.WRITER}),
        )


def test_audit_that_completes_other_checks_is_a_wrong_shape(
    build_adapter: Callable[..., ContainerAdapter],
    answer_with: Callable[..., TaskResult],
    fake_docker: FakeDocker,
    audit_repo: tuple[Path, str],
) -> None:
    repo, commit = audit_repo
    answer = build_structured_answer(AUDIT_OUTPUT)
    lines = [build_assistant_event(), build_final_event(structured_output=answer)]
    fake_docker.save_scenario(lines=lines)
    failed = answer_with(
        build_adapter(),
        repo=repo,
        task_type="audit",
        input={"frozen_commit": commit, "checks": ["leakage"]},
    )
    assert (failed.status, failed.failure_kind) == ("schema_mismatch", "wrong_shape")
