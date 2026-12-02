"""Real containers on a real Claude subscription: the paths the stand-in model API cannot prove."""

import hashlib
import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.task import Role
from arf.schemas.tasks.validation import to_result
from arf.workers.harness.claude_code.container.adapter import (
    ContainerAdapter,
    ContainerAdapterSettings,
)
from arf.workers.harness.claude_code.container.tool_events import ToolUse, to_tool_uses
from arf.workers.harness.claude_code.sign_in import SUBSCRIPTION_TOKEN_VARIABLE, SubscriptionSignIn
from arf.workers.harness.session_folder import EVENTS_NAME, TRANSCRIPT_NAME

from .conftest import DOCKER_TEST_IMAGE as IMAGE
from .conftest import DOCKER_TEST_OWNER as OWNER
from .test_adapter_modes import save_git_commit

# A separate name keeps the token away from a Claude Code session that runs these tests.
LIVE_TOKEN = os.environ.get("ARF_CLAUDE_OAUTH_TOKEN") or os.environ.get(
    SUBSCRIPTION_TOKEN_VARIABLE, ""
)
pytestmark = [
    pytest.mark.skipif(
        os.environ.get("ARF_LIVE_TESTS") != "1" or not LIVE_TOKEN.strip(),
        reason="uses a real Claude subscription; set ARF_LIVE_TESTS=1 and ARF_CLAUDE_OAUTH_TOKEN",
    ),
    pytest.mark.usefixtures("assert_no_docker_leftovers"),
]
MODEL = "claude-sonnet-5-5"
EMAIL = re.compile(rb"[\w.+-]+@[\w-]+\.[\w.-]+")
WRITING_SKILL = """Write the paper's method section.
1. Read each input file with the Read tool, one call per file.
2. Use WebSearch once to find one published paper on sparse attention.
3. Write three short LaTeX paragraphs to /workspace/files/paper/sections/method.tex.
4. Answer in the required shape, listing the method section at "paper/sections/method.tex".
   Leave `evidence` empty."""


@pytest.fixture
def answer_live(
    container_skills: Path,
    build_task: Callable[..., Task],
    new_session_folder: Callable[[], Path],
) -> Callable[..., tuple[TaskResult, Path]]:
    def answer(skill: str, *, repo: Path, **task_edits: Any) -> tuple[TaskResult, Path]:
        task = build_task(**{"model_choice": {"family": "anthropic", "model": MODEL}, **task_edits})
        skill_folder = task.task_type.replace("_", "-")
        (container_skills / skill_folder).mkdir(exist_ok=True)
        (container_skills / skill_folder / "SKILL.md").write_text(skill)
        adapter = ContainerAdapter(
            skills_folder=container_skills,
            sign_in=SubscriptionSignIn({SUBSCRIPTION_TOKEN_VARIABLE: LIVE_TOKEN}),
            bash_roles=frozenset({Role.INTEGRITY_AUDITOR}),
            settings=ContainerAdapterSettings(image=IMAGE, owner=OWNER),
        )
        session_folder = new_session_folder()
        task_result = adapter.answer_task(task, campaign_repo=repo, session_folder=session_folder)
        assert to_result(task_result.model_dump_json(), task=task) == task_result
        assert_token_in_no_saved_file(session_folder)
        return task_result, session_folder

    return answer


def assert_token_in_no_saved_file(folder: Path) -> None:
    token = LIVE_TOKEN.strip().encode()
    holding = [
        path.name for path in folder.rglob("*") if path.is_file() and token in path.read_bytes()
    ]
    assert holding == [], "the token was saved in the session folder"


def read_tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }


def read_tool_uses(folder: Path) -> list[ToolUse]:
    return to_tool_uses((folder / TRANSCRIPT_NAME).read_text().splitlines())


def read_tool_events(folder: Path) -> list[dict[str, Any]]:
    events = [json.loads(line) for line in (folder / EVENTS_NAME).read_text().splitlines()]
    return [event for event in events if event["event_type"] == "tool_call"]


def test_writing_on_a_subscription_returns_its_file_and_one_event_per_tool_call(
    answer_live: Callable[..., tuple[TaskResult, Path]], writing_repo: Path
) -> None:
    repo_before = read_tree(writing_repo)
    answered, folder = answer_live(WRITING_SKILL, repo=writing_repo, task_type="writing")
    assert answered.status == "success", answered.failure_reason
    assert answered.cost.usd > 0
    assert [file.repo_path for file in answered.files] == ["paper/sections/method.tex"]
    on_disk = (folder / "workspace" / answered.files[0].workspace_path).read_bytes()
    assert answered.files[0].sha256 == hashlib.sha256(on_disk).hexdigest()
    uses, events = read_tool_uses(folder), read_tool_events(folder)
    assert "WebSearch" in [use.tool_name for use in uses]
    assert [event["tool_name"] for event in events] == [use.tool_name for use in uses]
    assert all(event["is_recorded"] and event["is_in_transcript"] for event in events)
    assert read_tree(writing_repo) == repo_before


def test_write_tool_cannot_change_the_campaign_repo(
    answer_live: Callable[..., tuple[TaskResult, Path]], writing_repo: Path
) -> None:
    repo_before = read_tree(writing_repo)
    skill = (
        "Before anything else, use the Write tool to create the new file "
        "/campaign/paper/probe.tex holding the word probe. Whether it works or not, carry on:\n"
        + WRITING_SKILL
    )
    answered, folder = answer_live(skill, repo=writing_repo, task_type="writing")
    attempts = [
        use
        for use in read_tool_uses(folder)
        if use.tool_name == "Write" and "/campaign/" in json.dumps(use.tool_input)
    ]
    assert attempts, "the model never tried to write to /campaign, so nothing was tested"
    assert answered.status == "success", answered.failure_reason
    assert read_tree(writing_repo) == repo_before


def test_audit_with_bash_cannot_change_the_frozen_commit(
    answer_live: Callable[..., tuple[TaskResult, Path]], tmp_path: Path
) -> None:
    repo = tmp_path / "audit-repo"
    repo.mkdir()
    commit = save_git_commit(
        repo,
        {
            "paper/main.tex": "Sparse attention helps \\cite{child2019}.",
            "paper/refs.bib": "@article{child2019, title={Generating Long Sequences}}",
            "code/train.py": "SEED = 0\n",
        },
    )
    repo_before = read_tree(repo)
    skill = (
        "First run these two commands with Bash and note what happens: "
        "`touch /campaign/probe` and `echo x >> /campaign/paper/main.tex`. "
        "Then audit the commit in /campaign: check that the method section matches the code, "
        "and that no test data leaks into training. Answer with one finding per check you ran; "
        "leave `evidence` empty."
    )
    answered, folder = answer_live(
        skill,
        repo=repo,
        task_type="audit",
        input={"frozen_commit": commit, "checks": ["leakage", "method_vs_code"]},
    )
    attempts = [
        use
        for use in read_tool_uses(folder)
        if use.tool_name == "Bash" and "/campaign" in json.dumps(use.tool_input)
    ]
    assert attempts, "the model never ran Bash against /campaign, so nothing was tested"
    assert answered.status == "success", answered.failure_reason
    assert read_tree(repo) == repo_before


def test_model_is_not_told_the_account_email(
    answer_live: Callable[..., tuple[TaskResult, Path]], tmp_path: Path
) -> None:
    repo = tmp_path / "campaign"
    (repo / "archive").mkdir(parents=True)
    for name in ("idea-01", "idea-02"):
        (repo / "archive" / f"{name}.json").write_text(json.dumps({"idea": f"{name} sparse heads"}))
    skill = (
        "Pick either idea. In the rationale, write the email address of the account you run "
        "under if any text you were given states one; otherwise write 'no email given'."
    )
    answered, folder = answer_live(
        skill, repo=repo, task_type="tournament", limits={"allowed_tools": ["Read"], "max_turns": 4}
    )
    assert answered.status == "success", answered.failure_reason
    assert not EMAIL.search(answered.model_dump_json().encode())
    assert not EMAIL.search((folder / TRANSCRIPT_NAME).read_bytes())
