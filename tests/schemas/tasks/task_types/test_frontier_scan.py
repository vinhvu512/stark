from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"input.published_after": "soon"}, "published_after"),
        ({"input.max_papers": 0}, "max_papers"),
    ],
)
def test_broken_scan_task_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("frontier_scan", edits)


def test_summary_must_be_proposed(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="summary.md"):
        check_result("frontier_scan", {"files": []})


def test_more_papers_than_asked_for_are_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="output.papers"):
        check_result("frontier_scan", {}, task_edits={"input.max_papers": 1})


def test_exactly_the_paper_limit_is_accepted(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result("frontier_scan", {}, task_edits={"input.max_papers": 2})
    assert accepted.status == "success"


def test_summary_must_be_a_file_not_its_folder(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="files"):
        check_result("frontier_scan", {"output.summary_path": "frontier"})


@pytest.mark.parametrize("year", [0, 10_000])
def test_impossible_paper_year_is_rejected(
    check_result: Callable[..., TaskResult], year: int
) -> None:
    with pytest.raises(SchemaViolation, match="year"):
        check_result("frontier_scan", {"output.papers.0.year": year})


def test_repeated_paper_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    paper = {"title": "t", "year": 2025, "identifier": "example:t"}
    with pytest.raises(SchemaViolation, match="papers: .* more than once"):
        check_result("frontier_scan", {"output.papers": [paper, paper]})
