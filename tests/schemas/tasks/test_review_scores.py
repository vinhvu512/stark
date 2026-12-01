from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize("task_type", ["internal_review", "holdout_review"])
@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.score": 10.5}, "score_scale_max"),
        ({"output.criterion_scores.0.score": 11.0}, "score_scale_max"),
        ({"output.score": -1.0}, "score"),
        ({"output.criterion_scores": []}, "criterion_scores"),
        ({"output.criterion_scores.0.criterion": "style"}, "criterion_scores"),
        ({"output.criterion_scores": [{"criterion": "novelty", "score": 1.0}]}, "criterion_scores"),
        ({"output.score_scale_max": 1000.0}, "score_scale_max"),
    ],
)
def test_broken_scores_are_rejected(
    check_result: Callable[..., TaskResult],
    task_type: str,
    edits: dict[str, Any],
    broken_field: str,
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result(task_type, edits)


@pytest.mark.parametrize("task_type", ["internal_review", "holdout_review"])
def test_top_score_is_accepted(check_result: Callable[..., TaskResult], task_type: str) -> None:
    accepted = check_result(task_type, {"output.score": 10.0}).model_dump(mode="json")
    assert accepted["output"]["score"] == 10.0


@pytest.mark.parametrize("task_type", ["internal_review", "holdout_review"])
@pytest.mark.parametrize("criteria", [[], ["novelty", "novelty"]])
def test_broken_criteria_are_rejected(
    check_task: Callable[..., Task], task_type: str, criteria: list[str]
) -> None:
    with pytest.raises(SchemaViolation, match="criteria"):
        check_task(task_type, {"input.criteria": criteria})


@pytest.mark.parametrize("task_type", ["internal_review", "holdout_review"])
def test_criterion_scored_twice_is_rejected(
    check_result: Callable[..., TaskResult], task_type: str
) -> None:
    scores = [
        {"criterion": criterion, "score": 5.0} for criterion in ("novelty", "soundness", "novelty")
    ]
    with pytest.raises(SchemaViolation, match="more than once"):
        check_result(task_type, {"output.criterion_scores": scores})
