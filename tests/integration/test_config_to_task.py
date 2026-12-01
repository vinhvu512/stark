import json
from importlib import resources
from pathlib import Path

import pytest

from arf.control.config.layers import ConfigFiles, read_layers
from arf.control.config.merge import build_campaign_config
from arf.schemas.tasks.task import TaskType
from arf.schemas.tasks.validation import to_task

DEFAULTS = Path(__file__).resolve().parents[2] / "configs" / "defaults.toml"


@pytest.mark.parametrize("task_type", TaskType)
def test_default_settings_fit_a_task(task_type: TaskType) -> None:
    config = build_campaign_config(read_layers(ConfigFiles(defaults=DEFAULTS)))
    settings = config.tasks[task_type]
    sample = resources.files("arf.schemas.tasks") / "samples" / task_type / "task.json"
    raw_task = json.loads(sample.read_text(encoding="utf-8"))
    for routing in settings.build_routings():
        raw_task["routing"] = routing.model_dump(mode="json")
        raw_task["limits"] = settings.limits.model_dump(mode="json")
        task = to_task(json.dumps(raw_task))
        assert (task.routing, task.limits) == (routing, settings.limits)
