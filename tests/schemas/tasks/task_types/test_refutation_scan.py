from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.verdict": "refuted", "output.prior_work": []}, "prior_work"),
        ({"output.prior_work.0.overlap": ""}, "overlap"),
    ],
)
def test_broken_refutation_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("refutation_scan", edits)


def test_refutation_with_prior_work_is_accepted(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result("refutation_scan", {"output.verdict": "refuted"}).model_dump(
        mode="json"
    )
    assert accepted["output"]["verdict"] == "refuted"


def test_repeated_prior_work_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    paper = {"title": "t", "year": 2025, "identifier": "example:t"}
    prior_work = [{"paper": paper, "overlap": overlap} for overlap in ("a", "b")]
    with pytest.raises(SchemaViolation, match="prior_work: .* more than once"):
        check_result("refutation_scan", {"output.prior_work": prior_work})
