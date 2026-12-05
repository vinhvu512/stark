import hashlib
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from arf.control.config.merged_file import read_merged_config
from arf.control.repo.campaign import CampaignRepo, create_campaign_repo, open_campaign_repo
from arf.schemas.config import CampaignConfig
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import to_result, to_task

MERGED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "merged_config_v1.json"
CREATED_AT = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
SAVED_AT = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)


def fixed_now() -> datetime:
    return SAVED_AT


@pytest.fixture
def config() -> CampaignConfig:
    return read_merged_config(MERGED_CONFIG)


@pytest.fixture
def clock() -> Callable[[], datetime]:
    return lambda: CREATED_AT


@pytest.fixture
def campaign_path(tmp_path: Path, config: CampaignConfig, clock: Callable[[], datetime]) -> Path:
    path = tmp_path / "camp-1"
    create_campaign_repo(path, campaign_id="camp-1", config=config, now=clock)
    return path


SAMPLES = resources.files("arf.schemas.tasks") / "samples"


def read_sample(task_type: str, **result_edits: Any) -> tuple[Task, TaskResult]:
    """The sample task and result of `task_type`, the result with `result_edits` applied."""
    task = to_task((SAMPLES / task_type / "task.json").read_bytes())
    result_fields = json.loads((SAMPLES / task_type / "result.json").read_bytes())
    task_result = to_result(json.dumps({**result_fields, **result_edits}), task=task)
    return task, task_result


def build_session_folder(folder: Path, files_by_path: dict[str, bytes]) -> Path:
    """A session folder as an adapter leaves it; paths are relative to the folder itself."""
    for relative_path, content in files_by_path.items():
        file_path = folder / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(content)
    folder.mkdir(exist_ok=True)
    return folder


def build_proposed_file(repo_path: str, content: bytes) -> dict[str, str]:
    return {
        "repo_path": repo_path,
        "workspace_path": f"files/{repo_path}",
        "sha256": hashlib.sha256(content).hexdigest(),
    }


@pytest.fixture
def repo(campaign_path: Path) -> Iterator[CampaignRepo]:
    with open_campaign_repo(campaign_path, now=fixed_now) as opened:
        yield opened
