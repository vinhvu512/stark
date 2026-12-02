from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"input.frozen_commit": "main"}, "frozen_commit"),
        ({"input.checks": []}, "checks"),
        ({"input.checks": ["leakage", "leakage"]}, "checks"),
    ],
)
def test_broken_audit_task_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("audit", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        (
            {"output.findings.0.severity": "blocking", "output.findings.0.remedy": "rerun"},
            "has_passed",
        ),
        ({"output.findings.0.severity": "blocking", "output.has_passed": False}, "remedy"),
        ({"output.findings.0.remedy": "rewrite"}, "remedy"),
        ({"output.has_passed": False}, "has_passed"),
        ({"output.findings.0.evidence": []}, "evidence"),
    ],
)
def test_verdict_must_match_findings(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("audit", edits)


BLOCKING = {
    "output.has_passed": False,
    "output.findings.0.severity": "blocking",
    "output.findings.0.remedy": "rerun",
}


@pytest.mark.parametrize("remedy", ["rewrite", "rerun", "unfixable"])
def test_failed_audit_says_what_it_needs(
    check_result: Callable[..., TaskResult], remedy: str
) -> None:
    accepted = check_result("audit", {**BLOCKING, "output.findings.0.remedy": remedy})
    assert accepted.model_dump(mode="json")["output"]["findings"][0]["remedy"] == remedy


@pytest.mark.parametrize("edits", [{}, BLOCKING, {"output.findings.0.check": "rerun_numbers"}])
def test_rerun_without_a_score_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any]
) -> None:
    with pytest.raises(SchemaViolation, match="rerun_numbers"):
        check_result("audit", {**edits, "measurements": []})


def test_rerun_that_failed_needs_no_score(check_result: Callable[..., TaskResult]) -> None:
    edits: dict[str, Any] = {
        **BLOCKING,
        "output.findings.0.check": "rerun_numbers",
        "measurements": [],
    }
    assert check_result("audit", edits).status == "success"


def test_audit_without_rerun_needs_no_score(check_result: Callable[..., TaskResult]) -> None:
    edits: dict[str, Any] = {
        "measurements": [],
        "output.completed_checks": ["method_vs_code"],
    }
    accepted = check_result("audit", edits, task_edits={"input.checks": ["method_vs_code"]})
    assert accepted.status == "success"


def test_pass_that_skipped_a_check_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="completed_checks"):
        check_result("audit", {"output.completed_checks": [], "output.findings": []})


def test_finding_for_a_check_not_requested_is_rejected(
    check_result: Callable[..., TaskResult],
) -> None:
    with pytest.raises(SchemaViolation, match="findings"):
        check_result(
            "audit",
            {"output.completed_checks": ["citations"]},
            task_edits={"input.checks": ["citations"]},
        )


def test_repeated_completed_check_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="completed_checks: .* more than once"):
        check_result("audit", {"output.completed_checks": ["citations", "citations"]})


NO_LLM = {"harness": "none", "model_tier": None, "effort": None}


def test_method_check_needs_an_llm(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation, match="method_vs_code needs an LLM"):
        check_task("audit", {"routing": NO_LLM, "model_choice": ...})


def test_scripted_checks_need_no_llm(check_task: Callable[..., Task]) -> None:
    accepted = check_task(
        "audit", {"routing": NO_LLM, "model_choice": ..., "input.checks": ["rerun_numbers"]}
    )
    assert accepted.routing.harness == "none"
