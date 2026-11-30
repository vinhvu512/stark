import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError, validate

from arf.schemas.tasks.json_schema import GENERATED_FOLDER
from arf.schemas.tasks.task import TaskType
from arf.schemas.tasks.validation import to_result, to_task

SAMPLES_FOLDER = GENERATED_FOLDER.parent / "samples"


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_sample_folders_match_the_task_types() -> None:
    sample_paths = {
        path.relative_to(SAMPLES_FOLDER).as_posix() for path in SAMPLES_FOLDER.rglob("*.json")
    }
    expected_names = ("task.json", "result.json")
    assert sample_paths == {f"{kind}/{name}" for kind in TaskType for name in expected_names}


@pytest.mark.parametrize("task_type", TaskType)
def test_samples_pass_the_check(task_type: TaskType) -> None:
    folder = SAMPLES_FOLDER / task_type
    task = to_task((folder / "task.json").read_bytes())
    task_result = to_result((folder / "result.json").read_bytes(), task=task)
    assert task.task_type == task_result.task_type == task_type


@pytest.mark.parametrize("task_type", TaskType)
@pytest.mark.parametrize("payload_name", ["task", "result"])
def test_schema_files_alone_accept_the_samples(task_type: TaskType, payload_name: str) -> None:
    sample = read_json(SAMPLES_FOLDER / task_type / f"{payload_name}.json")
    schema = read_json(GENERATED_FOLDER / task_type / f"{payload_name}.schema.json")
    validate(sample, schema, cls=Draft202012Validator)
    with pytest.raises(ValidationError, match="surprise"):
        validate({**sample, "surprise": 1}, schema, cls=Draft202012Validator)
