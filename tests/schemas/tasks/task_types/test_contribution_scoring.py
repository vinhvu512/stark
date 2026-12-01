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
        ({"input.baseline_run_ids": ["run-012", "run-012"]}, "baseline_run_ids"),
        ({"input.ablation_run_ids": ["run-010", "run-010"]}, "ablation_run_ids"),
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


@pytest.mark.parametrize("level", ["L3", "L4", "L5"])
@pytest.mark.parametrize(
    ("field", "missing_support"),
    [
        ("is_mechanism_isolated", False),
        ("is_gain_kept_after_tuning", False),
        ("is_holdout_confirmed", False),
        ("is_holdout_confirmed", None),
    ],
)
def test_new_mechanism_needs_every_support(
    check_result: Callable[..., TaskResult], level: str, field: str, missing_support: bool | None
) -> None:
    edits = {
        "output.rated_contribution_level": level,
        "output.is_holdout_confirmed": True,
        f"output.{field}": missing_support,
    }
    with pytest.raises(SchemaViolation, match="rated_contribution_level"):
        check_result("contribution_scoring", edits)


def test_backed_new_mechanism_is_accepted(check_result: Callable[..., TaskResult]) -> None:
    edits = {"output.rated_contribution_level": "L3", "output.is_holdout_confirmed": True}
    assert check_result("contribution_scoring", edits).status == "success"


def test_lower_level_needs_no_holdout(check_result: Callable[..., TaskResult]) -> None:
    edits = {"output.rated_contribution_level": "L2", "output.is_mechanism_isolated": False}
    assert check_result("contribution_scoring", edits).status == "success"
