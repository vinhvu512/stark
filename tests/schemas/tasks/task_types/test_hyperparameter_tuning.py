import time
from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        (
            {
                "routing": {"harness": "claude_code", "model_tier": "strong", "effort": "high"},
                "model_choice": {"family": "anthropic", "model": "claude-opus-5-5"},
            },
            "routing.harness",
        ),
        ({"input.search_space.0.low": 0.5}, "below high"),
        ({"input.search_space.0.low": 0.0}, "log scale"),
        ({"input.search_space.1.low": 8.5}, "low"),
        ({"input.search_space.2.choices": []}, "choices"),
        ({"input.search_space.2.choices": ["sgd", "sgd"]}, "choices"),
        ({"input.optimizer": "cma_es"}, "cma_es"),
        ({"input.search_space": []}, "search_space"),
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
        ({"output.best_params": []}, "best_params: .* at least 1"),
        ({"measurements": []}, "best_score"),
        ({"output.best_run_id": "run-999"}, "best_run_id"),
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


def build_measurements(**scores_by_run: float) -> list[dict[str, Any]]:
    return [
        {
            "run_id": run_id,
            "metric": "accuracy",
            "score": score,
            "fidelity_level": "probe",
            "evaluator_hash": "0" * 64,
        }
        for run_id, score in scores_by_run.items()
    ]


@pytest.mark.parametrize(("goal", "best_run_id"), [("maximize", "high"), ("minimize", "low")])
def test_best_run_must_meet_the_goal(
    check_result: Callable[..., TaskResult], goal: str, best_run_id: str
) -> None:
    scores = {"low": 0.1, "high": 0.9}
    for run_id, score in scores.items():
        edits = {
            "measurements": build_measurements(**scores),
            "output.best_run_id": run_id,
            "output.best_score": score,
        }
        task_edits = {"input.metric_goal": goal}
        if run_id == best_run_id:
            assert check_result("hyperparameter_tuning", edits, task_edits=task_edits)
            continue
        with pytest.raises(SchemaViolation, match="another run is better"):
            check_result("hyperparameter_tuning", edits, task_edits=task_edits)


def test_scores_of_another_evaluator_are_not_compared(
    check_result: Callable[..., TaskResult],
) -> None:
    measurements = build_measurements(low=0.1, high=0.9)
    measurements[1]["evaluator_hash"] = "a" * 64
    edits = {
        "measurements": measurements,
        "output.best_run_id": "low",
        "output.best_score": 0.1,
    }
    assert check_result("hyperparameter_tuning", edits).status == "success"


def test_another_metric_is_not_compared(check_result: Callable[..., TaskResult]) -> None:
    measurements = build_measurements(low=0.1, high=0.9)
    measurements[1]["metric"] = "loss"
    edits = {
        "measurements": measurements,
        "output.best_run_id": "low",
        "output.best_score": 0.1,
    }
    assert check_result("hyperparameter_tuning", edits).status == "success"


@pytest.mark.parametrize("is_reversed", [False, True])
def test_verdict_does_not_depend_on_the_order_of_measurements(
    check_result: Callable[..., TaskResult], is_reversed: bool
) -> None:
    measurements = build_measurements(tied=0.5, better=0.9)
    measurements.append({**measurements[0], "evaluator_hash": "a" * 64})
    if is_reversed:
        measurements.reverse()
    edits = {
        "measurements": measurements,
        "output.best_run_id": "tied",
        "output.best_score": 0.5,
    }
    assert check_result("hyperparameter_tuning", edits).status == "success"


def test_a_result_with_many_evaluators_is_checked_quickly(
    check_result: Callable[..., TaskResult],
) -> None:
    (measurement,) = build_measurements(tied=0.5)
    measurements = [{**measurement, "evaluator_hash": f"{number:064x}"} for number in range(20_000)]
    edits = {
        "measurements": measurements,
        "output.best_run_id": "tied",
        "output.best_score": 0.5,
    }
    started_at = time.perf_counter()
    check_result("hyperparameter_tuning", edits)
    assert time.perf_counter() - started_at < 5
