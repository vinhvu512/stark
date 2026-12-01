from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.estimate.rungs": []}, "rungs"),
        ({"output.basis": "guessed"}, "basis"),
    ],
)
def test_broken_estimate_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("resource_estimation", edits)


def test_measured_basis_needs_probe_runs(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="output.basis"):
        check_result("resource_estimation", {}, task_edits={"input.probe_run_ids": []})


def test_predicted_basis_needs_no_probe_runs(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result(
        "resource_estimation", {"output.basis": "predicted"}, task_edits={"input.probe_run_ids": []}
    ).model_dump(mode="json")
    assert accepted["output"]["basis"] == "predicted"


def test_repeated_probe_run_is_rejected(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation, match="probe_run_ids"):
        check_task("resource_estimation", {"input.probe_run_ids": ["run-001", "run-001"]})
