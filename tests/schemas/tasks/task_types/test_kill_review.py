from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"direction_id": None}, "direction_id"),
        ({"input.trigger": "bored"}, "trigger"),
    ],
)
def test_broken_kill_review_task_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("kill_review", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.evidence": []}, "evidence"),
        ({"output.reason": ""}, "reason"),
        ({"output.verdict": "maybe"}, "verdict"),
    ],
)
def test_broken_verdict_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("kill_review", edits)


def test_kill_with_evidence_is_accepted(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result("kill_review", {"output.verdict": "kill"}).model_dump(mode="json")
    assert accepted["output"]["verdict"] == "kill"
