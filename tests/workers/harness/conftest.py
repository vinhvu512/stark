import itertools
from collections.abc import Callable
from pathlib import Path

import pytest

from .container.fake_docker import FakeDocker


@pytest.fixture
def campaign_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "archive").mkdir(parents=True)
    (repo / "archive" / "idea-01.json").write_text('{"delta": "learned budget"}')
    (repo / "archive" / "idea-02.json").write_text('{"delta": "token pruning"}')
    (repo / "archive" / "secret.json").write_text("not-for-this-task")
    return repo


@pytest.fixture
def skills_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "skills"
    for name in ("tournament", "kill-review", "refutation-scan"):
        (folder / name).mkdir(parents=True)
        (folder / name / "SKILL.md").write_text(f"skill text of {name}")
    return folder


@pytest.fixture
def new_session_folder(tmp_path: Path) -> Callable[[], Path]:
    """Each call names a session folder that does not exist yet."""
    numbers = itertools.count()
    return lambda: tmp_path / f"session-{next(numbers)}"


@pytest.fixture
def fake_docker(tmp_path: Path) -> FakeDocker:
    return FakeDocker(tmp_path / "docker")
