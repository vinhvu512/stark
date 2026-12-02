"""The permission table of SD §7.1, row by row, on the request the container adapter builds."""

import json
from collections.abc import Callable
from importlib import resources
from pathlib import Path

import pytest

from arf.schemas.events import SignInMode
from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.task import Role, TaskType
from arf.workers.harness.claude_code.container.adapter import ContainerAdapter
from arf.workers.harness.claude_code.container.staging import StagedFolders
from arf.workers.harness.claude_code.prompt import Prompt
from arf.workers.harness.claude_code.sign_in import SessionCredential
from arf.workers.harness.container.session import ContainerRequest
from arf.workers.sandbox.container import build_create_command
from arf.workers.sandbox.roles import NETWORK_HOSTS, WEB_NETWORKS, get_role_policy

from .conftest import TOKEN, FakeDocker, StubSignIn

GATEWAY_KEY = "gateway-task-key-for-tests-0123456789"
SUBSCRIPTION = SessionCredential(
    SignInMode.SUBSCRIPTION,
    {"CLAUDE_CODE_OAUTH_TOKEN": TOKEN, "ANTHROPIC_SMALL_FAST_MODEL": "model-x"},
    frozenset({"api.anthropic.com:443"}),
    (TOKEN,),
)
GATEWAY = SessionCredential(
    SignInMode.GATEWAY,
    {"ANTHROPIC_AUTH_TOKEN": GATEWAY_KEY, "ANTHROPIC_BASE_URL": "http://localhost:4000"},
    frozenset({"localhost:4000"}),
    (GATEWAY_KEY,),
)
CREDENTIALS = {"subscription": SUBSCRIPTION, "relay": GATEWAY}
MODEL_HOSTS: dict[str, frozenset[str]] = {
    "subscription": frozenset({"api.anthropic.com:443"}),
    "relay": frozenset(),
}
# Execution runs in the job runner and the holdout reviewer in the evaluator trust zone.
CONTAINER_ROLES = sorted(set(Role) - {Role.EXECUTION, Role.HOLDOUT_REVIEWER})
FIXED_MOUNTS = {
    ("/campaign", True),
    ("/kit", True),
    ("/etc/claude-code", True),
    ("/workspace", False),
    ("/records", False),
}


def find_task_type(role: Role) -> TaskType:
    samples = resources.files("arf.schemas.tasks") / "samples"
    return next(
        task_type
        for task_type in TaskType
        if json.loads((samples / task_type / "task.json").read_text(encoding="utf-8"))["role"]
        == role
    )


def build_tools(role: Role) -> list[str]:
    has_web = get_role_policy(role).network in WEB_NETWORKS
    return ["Read", "Write", "WebFetch"] if has_web else ["Read", "Write"]


def read_allowed_hosts(request: ContainerRequest) -> frozenset[str]:
    command = request.proxy.command
    return frozenset(
        command[index + 1] for index, argument in enumerate(command) if argument == "--allow"
    )


@pytest.fixture
def build_role_task(build_task: Callable[..., Task]) -> Callable[..., Task]:
    def build(role: Role, tools: list[str]) -> Task:
        return build_task(
            find_task_type(role),
            routing={"harness": "claude_code", "effort": "high"},
            model_choice={"family": "anthropic", "model": "model-x"},
            limits={"allowed_tools": tools},
        )

    return build


@pytest.fixture
def build_request(tmp_path: Path, container_skills: Path) -> Callable[..., ContainerRequest]:
    folders = StagedFolders(
        *(tmp_path / name for name in ("campaign", "kit", "managed", "workspace", "records"))
    )

    def build(task: Task, credential: SessionCredential) -> ContainerRequest:
        adapter = ContainerAdapter(
            skills_folder=container_skills,
            sign_in=StubSignIn(credential),
            bash_roles=frozenset({Role.INTEGRITY_AUDITOR}),
        )
        return adapter._build_request(  # pyright: ignore[reportPrivateUsage]
            task,
            "model-x",
            prompt=Prompt(system="", user=""),
            system_prompt_path="/kit/system.md",
            folders=folders,
            credential=credential,
        )

    return build


@pytest.mark.parametrize("role", CONTAINER_ROLES)
def test_campaign_is_read_only_and_no_evaluator_or_holdout_folder_is_mounted(
    role: Role,
    build_role_task: Callable[..., Task],
    build_request: Callable[..., ContainerRequest],
) -> None:
    request = build_request(build_role_task(role, build_tools(role)), SUBSCRIPTION)
    mounts = {(mount.target, mount.is_read_only) for mount in request.worker.mounts}
    assert mounts == FIXED_MOUNTS
    assert request.proxy.mounts == ()


@pytest.mark.parametrize("mode", list(CREDENTIALS))
@pytest.mark.parametrize("role", CONTAINER_ROLES)
def test_task_with_its_role_tools_reaches_the_role_hosts_and_the_model_only(
    role: Role,
    mode: str,
    build_role_task: Callable[..., Task],
    build_request: Callable[..., ContainerRequest],
) -> None:
    tools = build_tools(role)
    request = build_request(build_role_task(role, tools), CREDENTIALS[mode])
    network = get_role_policy(role).network
    role_hosts = NETWORK_HOSTS[network] if "WebFetch" in tools else frozenset[str]()
    assert read_allowed_hosts(request) == MODEL_HOSTS[mode] | role_hosts


@pytest.mark.parametrize("role", CONTAINER_ROLES)
def test_task_without_web_fetch_reaches_only_the_model(
    role: Role,
    build_role_task: Callable[..., Task],
    build_request: Callable[..., ContainerRequest],
) -> None:
    request = build_request(build_role_task(role, ["Read", "Write"]), SUBSCRIPTION)
    assert read_allowed_hosts(request) == MODEL_HOSTS["subscription"]


@pytest.mark.parametrize("mode", list(CREDENTIALS))
def test_bash_audit_reaches_only_the_model(
    mode: str,
    build_role_task: Callable[..., Task],
    build_request: Callable[..., ContainerRequest],
) -> None:
    task = build_role_task(Role.INTEGRITY_AUDITOR, ["Read", "Bash"])
    request = build_request(task, CREDENTIALS[mode])
    assert read_allowed_hosts(request) == MODEL_HOSTS[mode]


def test_request_holding_bash_opens_no_role_host_even_beside_web_fetch(
    build_role_task: Callable[..., Task],
    build_request: Callable[..., ContainerRequest],
) -> None:
    task = build_role_task(Role.INTEGRITY_AUDITOR, ["Read", "Bash", "WebFetch"])
    request = build_request(task, SUBSCRIPTION)
    assert read_allowed_hosts(request) == MODEL_HOSTS["subscription"]


@pytest.mark.parametrize("role", CONTAINER_ROLES)
def test_worker_gets_no_gpu(
    role: Role,
    build_role_task: Callable[..., Task],
    build_request: Callable[..., ContainerRequest],
) -> None:
    request = build_request(build_role_task(role, build_tools(role)), SUBSCRIPTION)
    command = build_create_command(request.worker, docker="docker")
    assert not [option for option in command if option.startswith(("--gpus", "--device"))]


@pytest.mark.parametrize("mode", list(CREDENTIALS))
@pytest.mark.parametrize("role", CONTAINER_ROLES)
def test_worker_gets_only_its_own_credential_and_only_by_name(
    role: Role,
    mode: str,
    build_role_task: Callable[..., Task],
    build_request: Callable[..., ContainerRequest],
) -> None:
    credential = CREDENTIALS[mode]
    request = build_request(build_role_task(role, build_tools(role)), credential)
    worker = request.worker
    assert set(worker.passed_variables) == set(credential.variables) - set(worker.variables)
    visible_texts = [
        *build_create_command(worker, docker="docker"),
        *build_create_command(request.proxy, docker="docker"),
        *worker.variables.values(),
    ]
    leaks = [text for text in visible_texts for secret in credential.secrets if secret in text]
    assert leaks == []
    assert not [text for text in visible_texts if "ARF_GATEWAY_ADMIN_KEY" in text]
    assert request.proxy.passed_variables == ()


@pytest.mark.parametrize(
    ("task_type", "reason"),
    [
        ("search_step", "not answered by this adapter"),
        ("holdout_review", "evaluator trust zone"),
    ],
)
def test_execution_and_holdout_review_are_refused_before_docker(
    task_type: str,
    reason: str,
    build_task: Callable[..., Task],
    build_adapter: Callable[..., ContainerAdapter],
    fake_docker: FakeDocker,
    writing_repo: Path,
    tmp_path: Path,
) -> None:
    task = build_task(
        task_type,
        routing={"harness": "claude_code", "effort": "high"},
        model_choice={"family": "anthropic", "model": "model-x"},
        limits={"allowed_tools": ["Read"]},
    )
    refused = build_adapter().answer_task(
        task, campaign_repo=writing_repo, session_folder=tmp_path / "sessions"
    )
    assert (refused.failure_kind, refused.cost.usd) == ("refused", 0)
    assert reason in (refused.failure_reason or "")
    assert not fake_docker.find_commands("create")
