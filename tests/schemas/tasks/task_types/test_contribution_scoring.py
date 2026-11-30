from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"input.claimed_contribution_level": "L0"}, "claimed_contribution_level"),
        ({"input.baseline_run_ids": []}, "baseline_run_ids"),
    ],
)
def test_broken_scoring_task_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("contribution_scoring", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.evidence": []}, "evidence"),
        ({"output.rated_contribution_level": "L9"}, "rated_contribution_level"),
    ],
)
def test_broken_rating_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("contribution_scoring", edits)


def test_work_may_be_rated_as_tuning_only(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result(
        "contribution_scoring", {"output.rated_contribution_level": "L0"}
    ).model_dump(mode="json")
    assert accepted["output"]["rated_contribution_level"] == "L0"
