import json
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from arf.control.config.layers import ConfigFiles, read_layers
from arf.control.config.merge import build_campaign_config
from arf.control.router.routes import resolve_route
from arf.schemas.config import CampaignConfig
from arf.schemas.levels import FidelityLevel
from arf.schemas.tasks.task import ModelTier, Role, TaskType
from arf.schemas.tasks.validation import to_task
from arf.workers.sandbox.roles import get_role_policy
from arf.workers.sandbox.tools import find_refused_tool

DEFAULTS = Path(__file__).resolve().parents[2] / "configs" / "defaults.toml"


@pytest.fixture(scope="module")
def config() -> CampaignConfig:
    return build_campaign_config(read_layers(ConfigFiles(defaults=DEFAULTS)))


def read_sample_task(task_type: TaskType) -> dict[str, Any]:
    sample = resources.files("arf.schemas.tasks") / "samples" / task_type / "task.json"
    return json.loads(sample.read_text(encoding="utf-8"))


def find_proposing_task_types() -> set[TaskType]:
    return {
        task_type
        for task_type in TaskType
        if get_role_policy(Role(read_sample_task(task_type)["role"])).file_folder is not None
    }


def test_only_intake_frontier_scan_and_writing_propose_files() -> None:
    assert find_proposing_task_types() == {
        TaskType.INTAKE,
        TaskType.FRONTIER_SCAN,
        TaskType.WRITING,
    }


def test_every_task_that_proposes_files_may_write_them(config: CampaignConfig) -> None:
    for task_type in find_proposing_task_types():
        assert "Write" in config.tasks[task_type].limits.allowed_tools, task_type


@pytest.mark.parametrize("task_type", TaskType)
def test_default_tools_of_every_task_fit_its_role(
    config: CampaignConfig, task_type: TaskType
) -> None:
    role = Role(read_sample_task(task_type)["role"])
    bash_roles = frozenset(each for each in Role if get_role_policy(each).can_use_bash)
    tools = config.tasks[task_type].limits.allowed_tools
    assert find_refused_tool(role, tools, bash_roles=bash_roles) is None


@pytest.mark.parametrize("task_type", TaskType)
@pytest.mark.parametrize("fidelity_level", FidelityLevel)
@pytest.mark.parametrize("failed_attempts", [0, 2])
def test_every_route_fits_a_task(
    config: CampaignConfig,
    task_type: TaskType,
    fidelity_level: FidelityLevel,
    failed_attempts: int,
) -> None:
    route = resolve_route(
        config, task_type, fidelity_level=fidelity_level, failed_attempts=failed_attempts
    )
    raw_task = read_sample_task(task_type)
    raw_task["routing"] = route.routing.model_dump(mode="json")
    raw_task["limits"] = route.limits.model_dump(mode="json")
    raw_task["model_choice"] = (
        route.model_choice.model_dump(mode="json") if route.model_choice is not None else None
    )
    task = to_task(json.dumps(raw_task))
    assert (task.routing, task.limits, task.model_choice) == route


# Samples on `alt` or with no LLM have no tier in the defaults to compare with.
DEFAULT_TIER_TASK_TYPES = [
    task_type
    for task_type in TaskType
    if read_sample_task(task_type)["routing"]["model_tier"] in (ModelTier.STRONG, ModelTier.MID)
]


@pytest.mark.parametrize("task_type", DEFAULT_TIER_TASK_TYPES)
def test_sample_names_the_model_of_its_tier(config: CampaignConfig, task_type: TaskType) -> None:
    raw_task = read_sample_task(task_type)
    expected = config.model_tiers[raw_task["routing"]["model_tier"]].to_model_choice()
    assert raw_task["model_choice"] == expected.model_dump(mode="json")
