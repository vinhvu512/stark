import json
import os
import subprocess
from collections.abc import Callable, Iterator
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.task import Role
from arf.schemas.tasks.validation import to_task
from arf.workers.harness.claude_code.container.adapter import (
    ContainerAdapter,
    ContainerAdapterSettings,
)
from arf.workers.harness.claude_code.sign_in import SessionCredential, SubscriptionSignIn

from ...container.fake_docker import FakeDocker

SAMPLES = resources.files("arf.schemas.tasks") / "samples"
TOKEN = "subscription-token-for-tests-0123456789"
DOCKER_TEST_IMAGE = os.environ.get("ARF_DOCKER_IMAGE", "arf-claude-code:dev")
DOCKER_TEST_OWNER = f"arf-docker-tests-{os.getuid()}"


class StubSignIn:
    """Hands out one fixed credential and revokes nothing."""

    def __init__(self, credential: SessionCredential) -> None:
        self.credential = credential

    def get_credential(self, task: Task, *, model: str) -> SessionCredential:
        return self.credential

    def revoke_credential(self, credential: SessionCredential) -> None:
        return None


def build_structured_answer(
    output: dict[str, Any], evidence: list[Any] | None = None
) -> dict[str, Any]:
    return {"output": output, "evidence": evidence or []}


@pytest.fixture
def build_task() -> Callable[..., Task]:
    def build(task_type: str = "writing", **edits: Any) -> Task:
        sample = json.loads((SAMPLES / task_type / "task.json").read_text())
        for section in ("limits", "routing", "input"):
            if section in edits:
                sample[section] = {**sample[section], **edits.pop(section)}
        return to_task(json.dumps({**sample, **edits}))

    return build


@pytest.fixture
def container_skills(tmp_path: Path) -> Path:
    folder = tmp_path / "container-skills"
    for name in ("writing", "intake", "frontier-scan", "kill-review", "idea-generation", "audit"):
        (folder / name).mkdir(parents=True)
        (folder / name / "SKILL.md").write_text(f"How to do {name}.")
    return folder


@pytest.fixture
def writing_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "campaign"
    for path, text in {
        "directions/dir-01/claims.json": '{"claims": ["c1"]}',
        "paper/main.tex": "\\section{Method}",
        "paper/tables/ablation.tex": "a & b",
        "secret/notes.txt": "not an input",
    }.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    return repo


@pytest.fixture
def build_adapter(
    fake_docker: FakeDocker, container_skills: Path
) -> Callable[..., ContainerAdapter]:
    def build(**edits: Any) -> ContainerAdapter:
        options: dict[str, Any] = {
            "skills_folder": container_skills,
            "sign_in": SubscriptionSignIn({"CLAUDE_CODE_OAUTH_TOKEN": TOKEN}),
            "settings": ContainerAdapterSettings(docker_executable=str(fake_docker.executable)),
            "environment": {
                "PATH": "/usr/bin:/bin",
                "HOME": "/tmp",
                "ANTHROPIC_API_KEY": "host-key",
            },
            "bash_roles": frozenset({Role.INTEGRITY_AUDITOR}),
        }
        return ContainerAdapter(**{**options, **edits})

    return build


@pytest.fixture
def assert_no_docker_leftovers() -> Iterator[None]:
    yield
    for kind in (["ps", "--all"], ["network", "ls"]):
        listing = subprocess.run(
            ["docker", *kind, "--quiet", "--filter", f"label=arf.owner={DOCKER_TEST_OWNER}"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert listing.stdout.strip() == "", f"docker {kind[0]} left objects behind"
