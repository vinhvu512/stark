from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        (
            {"routing": {"harness": "claude_code", "model_tier": "strong", "effort": "high"}},
            "routing.harness",
        ),
        ({"input.search_space.0.low": 0.5}, "below high"),
        ({"input.search_space.0.low": 0.0}, "log scale"),
        ({"input.search_space.1.low": 8.5}, "low"),
        ({"input.search_space.2.choices": []}, "choices"),
        ({"input.search_space.2.choices": ["sgd", "sgd"]}, "choices"),
        ({"input.optimizer": "cma_es"}, "cma_es"),
        ({"input.metric_goal": ...}, "metric_goal"),
        ({"input.metric_goal": "up"}, "metric_goal"),
        ({"input.search_space.2.low": 1}, "low"),
        ({"input.search_space.1.name": "learning_rate"}, "search_space"),
    ],
)
def test_broken_tuning_task_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("hyperparameter_tuning", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.trial_count": 21}, "trial_count"),
        ({"measurements": []}, "best_score"),
        ({"output.best_score": 0.999}, "best_score"),
        ({"measurements.0.metric": "loss"}, "best_score"),
        ({"output.best_params.1.name": "learning_rate"}, "best_params"),
    ],
)
def test_broken_tuning_result_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("hyperparameter_tuning", edits)


def test_params_outside_the_search_space_are_rejected(
    check_result: Callable[..., TaskResult],
) -> None:
    with pytest.raises(SchemaViolation, match="best_params"):
        check_result("hyperparameter_tuning", {"output.best_params.0.name": "evil"})


def test_choices_that_only_look_alike_are_accepted(check_task: Callable[..., Task]) -> None:
    accepted = check_task(
        "hyperparameter_tuning", {"input.search_space.2.choices": [1, 1.0, True, "1"]}
    )
    choices = accepted.model_dump(mode="json")["input"]["search_space"][2]["choices"]
    assert len(choices) == 4


def test_empty_numeric_range_is_rejected(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation, match="below high"):
        check_task("hyperparameter_tuning", {"input.search_space.1.low": 64})


def test_repeated_best_param_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    names = ("learning_rate", "learning_rate", "initial_budget", "optimizer")
    repeated_params = [{"name": name, "setting": 1} for name in names]
    with pytest.raises(SchemaViolation, match="more than once"):
        check_result("hyperparameter_tuning", {"output.best_params": repeated_params})
