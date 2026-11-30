import json
from collections.abc import Callable
from importlib import resources
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import to_result, to_task

SAMPLES = resources.files("arf.schemas.tasks") / "samples"


def read_edited_sample(task_type: str, file_name: str, edits: dict[str, Any]) -> str:
    """Apply edits such as {"output.reason": ""}; `...` as the new value removes the field."""
    sample = json.loads((SAMPLES / task_type / file_name).read_text(encoding="utf-8"))
    for dotted_path, new_value in edits.items():
        *parents, last = [int(p) if p.isdigit() else p for p in dotted_path.split(".")]
        target: Any = sample
        for parent in parents:
            target = target[parent]
        if new_value is ...:
            del target[last]
        else:
            target[last] = new_value
    return json.dumps(sample)


@pytest.fixture
def check_task() -> Callable[..., Task]:
    def check(task_type: str, edits: dict[str, Any]) -> Task:
        return to_task(read_edited_sample(task_type, "task.json", edits))

    return check


@pytest.fixture
def check_result(check_task: Callable[..., Task]) -> Callable[..., TaskResult]:
    def check(
        task_type: str, edits: dict[str, Any], *, task_edits: dict[str, Any] | None = None
    ) -> TaskResult:
        task = check_task(task_type, task_edits or {})
        return to_result(read_edited_sample(task_type, "result.json", edits), task=task)

    return check
