import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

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


def find_cited_paths(node: Any) -> Iterator[str]:
    if isinstance(node, list):
        for child in cast("list[Any]", node):
            yield from find_cited_paths(child)
    if isinstance(node, dict):
        for name, child in cast("dict[str, Any]", node).items():
            if name == "path":
                yield child
            yield from find_cited_paths(child)


@pytest.mark.parametrize("task_type", sorted(set(TaskType) - {"audit"}))
def test_samples_cite_only_files_they_read_or_propose(task_type: TaskType) -> None:
    task = read_json(SAMPLES_FOLDER / task_type / "task.json")
    task_result = read_json(SAMPLES_FOLDER / task_type / "result.json")
    proposed_paths = {file["repo_path"] for file in task_result["files"]}
    cited_paths = set(find_cited_paths([task_result["output"], task_result["evidence"]]))
    assert cited_paths <= proposed_paths | set(task["input_files"])
