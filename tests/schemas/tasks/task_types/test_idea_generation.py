from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"input.target_cells.0.contribution_level": "L0"}, "contribution_level"),
        ({"input.operators": []}, "operators"),
        ({"input.target_cells": []}, "target_cells"),
        ({"input.operators": ["merge_lines", "merge_lines"]}, "operators"),
        (
            {"input.target_cells": [{"contribution_level": "L2", "mechanism_type": "data"}] * 2},
            "target_cells",
        ),
    ],
)
def test_broken_generation_task_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("idea_generation", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.ideas.1.idea_id": "idea-01"}, "ideas"),
        ({"output.ideas.0.nearest_neighbors": []}, "nearest_neighbors"),
        ({"output.ideas.0.hypothesis": ""}, "hypothesis"),
    ],
)
def test_broken_idea_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("idea_generation", edits)


def test_more_ideas_than_asked_for_are_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="idea_count"):
        check_result("idea_generation", {}, task_edits={"input.idea_count": 1})


def test_idea_from_another_operator_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="operator"):
        check_result("idea_generation", {"output.ideas.0.operator": "merge_lines"})


def test_idea_outside_the_target_cells_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="archive cells"):
        check_result("idea_generation", {"output.ideas.0.mechanism_type": "data"})


def test_exactly_the_idea_count_is_accepted(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result("idea_generation", {}, task_edits={"input.idea_count": 2})
    assert accepted.status == "success"


def test_repeated_neighbor_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    paper = {"title": "t", "year": 2025, "identifier": "example:t"}
    neighbors = [{"paper": paper, "difference": difference} for difference in ("a", "b")]
    with pytest.raises(SchemaViolation, match="nearest_neighbors: .* more than once"):
        check_result("idea_generation", {"output.ideas.0.nearest_neighbors": neighbors})
