from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"input.parent_version_id": "v000"}, "parent_version_id"),
        ({"input.step_kind": "fix"}, "parent_version_id"),
        ({"input.main_metric": ...}, "main_metric"),
        ({"input.step_kind": "improve"}, "parent_version_id"),
    ],
)
def test_broken_search_step_task_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("search_step", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.parent_version_id": "v000"}, "parent_version_id"),
        ({"files": []}, "versions/v001"),
        ({"output.code_path": "directions/dir-01/versions/v00"}, "nothing is proposed"),
        ({"measurements": []}, "measurements"),
        ({"measurements.0.metric": "x", "measurements.1.metric": "x"}, "accuracy"),
        ({"measurements.2.metric": "x", "measurements.3.metric": "x"}, "mean_kept_tokens"),
        ({"output.crash_reason": ...}, "crash_reason"),
    ],
)
def test_broken_search_step_result_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("search_step", edits)


def test_crashed_version_is_kept_for_a_fix(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result(
        "search_step", {"measurements": [], "output.crash_reason": "out of memory"}
    ).model_dump(mode="json")
    assert accepted["output"]["version_id"] == "v001"


def test_version_cannot_be_its_own_parent(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="version_id: must differ"):
        check_result(
            "search_step",
            {"output.parent_version_id": "v001"},
            task_edits={"input.step_kind": "improve", "input.parent_version_id": "v001"},
        )


def test_version_without_a_mechanism_metric_needs_only_a_score(
    check_result: Callable[..., TaskResult],
) -> None:
    edits = {"measurements.2.metric": "x", "measurements.3.metric": "x"}
    accepted = check_result("search_step", edits, task_edits={"input.mechanism_metric": None})
    assert accepted.status == "success"


def test_version_that_did_not_crash_needs_a_score(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="'accuracy' was not measured"):
        check_result(
            "search_step", {"measurements": []}, task_edits={"input.mechanism_metric": None}
        )
