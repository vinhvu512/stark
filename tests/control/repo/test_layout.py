from pathlib import Path

import pytest

from arf.control.repo.layout import is_writable_by, to_quarantine_folder
from arf.schemas.tasks.task import TaskType


@pytest.mark.parametrize(
    "repo_path",
    ["paper/sections/method.tex", "directions/dir-01/versions/v001/train.py", "frontier/a.md"],
)
def test_workers_may_write_outside_controller_areas(repo_path: str) -> None:
    assert is_writable_by(TaskType.WRITING, repo_path)


@pytest.mark.parametrize(
    "repo_path",
    [
        ".gitignore",
        "paper/.GitAttributes",
        ".gitmodules",
        "paper/.g‌it/config",
        "GIT~1/config",
        "paper/git~1/x.md",
        "paper/git~1./x.md",
        "paper/GIT~1 /y.md",
        "paper/git~1. ",
        "café.md",
        "Events.JSONL",
        "campaign.json",
        "config.json/x",
        "ledger/novelty.jsonl",
        "tasks/t-1/result.json",
        "ARCHIVE/x",
        "state/campaign.json",
        "gates/g0.md",
        "directions/dir-01/protocol.json",
        "directions/dir-01/State.json",
        "directions",
        "Directions/dir-01",
        "Directions/dir-01/notes.md",
        "directions/Dir-01/notes.md",
        "Contract/contract.toml",
        "contract/contract.toml",
    ],
)
def test_workers_may_not_write_controller_areas_or_git_files(repo_path: str) -> None:
    assert not is_writable_by(TaskType.WRITING, repo_path)


@pytest.mark.parametrize(
    "repo_path",
    [
        "",
        "./campaign.json",
        "../campaign.json",
        "directions/d1//protocol.json",
        "a/./b.md",
        "/abs.md",
        f"paper/{'a' * 256}.tex",
        "/".join(["paper", *["d" * 100] * 5, "x.tex"]),
    ],
)
def test_paths_that_are_not_plain_relative_paths_are_refused(repo_path: str) -> None:
    assert not is_writable_by(TaskType.WRITING, repo_path)


def test_only_intake_writes_the_contract() -> None:
    assert is_writable_by(TaskType.INTAKE, "contract/contract.toml")
    assert not is_writable_by(TaskType.INTAKE, "Contract/contract.toml")
    assert not is_writable_by(TaskType.INTAKE, "ledger/x")


def test_quarantine_sits_beside_the_repo() -> None:
    assert to_quarantine_folder(Path("/c/camp-1")) == Path("/c/camp-1.quarantine")
