from collections.abc import Callable
from typing import get_args

import pytest

from arf.schemas.tasks.catalog import MODELS_BY_TASK_TYPE, Task, TaskResult
from arf.schemas.tasks.task import Role, TaskType
from arf.schemas.tasks.validation import SchemaViolation


def test_every_task_type_has_models() -> None:
    assert set(MODELS_BY_TASK_TYPE) == set(TaskType)


def test_unions_hold_exactly_the_cataloged_models() -> None:
    task_models = {models.task for models in MODELS_BY_TASK_TYPE.values()}
    result_models = {models.task_result for models in MODELS_BY_TASK_TYPE.values()}
    assert set(get_args(get_args(Task)[0])) == task_models
    assert set(get_args(get_args(TaskResult)[0])) == result_models


@pytest.mark.parametrize("task_type", TaskType)
def test_models_are_cataloged_under_their_own_type(task_type: TaskType) -> None:
    for model in MODELS_BY_TASK_TYPE[task_type]:
        assert get_args(model.model_fields["task_type"].annotation) == (task_type,)


def test_input_of_another_task_type_is_rejected(check_task: Callable[..., Task]) -> None:
    idea_input = {"operators": ["merge_lines"], "target_cells": [], "idea_count": 1}
    with pytest.raises(SchemaViolation, match="input.topic"):
        check_task("frontier_scan", {"input": idea_input})


@pytest.mark.parametrize(
    ("task_type", "role"),
    [
        ("intake", "intake"),
        ("frontier_scan", "frontier_scanner"),
        ("idea_generation", "idea_generator"),
        ("refutation_scan", "red_team"),
        ("tournament", "tournament_judge"),
        ("resource_estimation", "resource_estimator"),
        ("search_step", "execution"),
        ("hyperparameter_tuning", "execution"),
        ("kill_review", "kill_reviewer"),
        ("contribution_scoring", "contribution_scorer"),
        ("writing", "writer"),
        ("internal_review", "internal_reviewer"),
        ("holdout_review", "holdout_reviewer"),
        ("audit", "integrity_auditor"),
    ],
)
def test_each_task_type_has_exactly_one_role(task_type: str, role: str) -> None:
    role_annotation = MODELS_BY_TASK_TYPE[TaskType(task_type)].task.model_fields["role"].annotation
    assert get_args(role_annotation) == (Role(role),)
