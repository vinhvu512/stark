import time
from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import TaskResult
from arf.schemas.tasks.task import TaskType
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"cost": ...}, "cost"),
        ({"surprise": 1}, "surprise"),
        ({"status": "fine"}, "status"),
        ({"cost.usd": "0.6"}, "cost.usd"),
        ({"measurements.0.score": float("nan")}, "measurements"),
        ({"measurements.0.evaluator_hash": "abc"}, "evaluator_hash"),
        ({"files.0.repo_path": "../x"}, "repo_path"),
        ({"files.0.repo_path": ".git/hooks/post-commit"}, "repo_path"),
        ({"files.0.workspace_path": "/etc/passwd"}, "workspace_path"),
        ({"files.0.sha256": "abc"}, "sha256"),
    ],
)
def test_result_with_a_broken_field_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("search_step", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output": None}, "output"),
        ({"failure_reason": "broke"}, "failure_reason"),
        ({"failure_kind": "refused"}, "failure_kind"),
        ({"status": "error", "failure_reason": "broke", "failure_kind": "refused"}, "output"),
        ({"status": "error", "output": None, "failure_kind": "refused"}, "failure_reason"),
        ({"status": "error", "output": None, "failure_reason": "broke"}, "failure_kind"),
        (
            {"status": "error", "output": None, "failure_reason": "broke", "failure_kind": "late"},
            "failure_kind",
        ),
        (
            {"status": "timeout", "output": None, "failure_reason": " ", "failure_kind": "refused"},
            "failure_reason",
        ),
    ],
)
def test_status_must_match_content(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("kill_review", edits)


def test_only_a_failure_may_have_an_unknown_cost(check_result: Callable[..., TaskResult]) -> None:
    unknown_cost = {"cost.usd": -1.0}
    failure = {
        "status": "timeout",
        "output": None,
        "failure_reason": "broke",
        "failure_kind": "limit_reached",
    }
    assert check_result("kill_review", {**unknown_cost, **failure}).cost.usd == -1
    with pytest.raises(SchemaViolation, match="cost.usd: may be unknown"):
        check_result("kill_review", unknown_cost)


@pytest.mark.parametrize("task_type", TaskType)
@pytest.mark.parametrize("status", ["error", "schema_mismatch", "timeout"])
def test_failure_with_a_reason_and_no_output_is_accepted(
    check_result: Callable[..., TaskResult], task_type: str, status: str
) -> None:
    edits: dict[str, Any] = {
        "status": status,
        "output": None,
        "failure_reason": "broke",
        "failure_kind": "session_failed",
        "actual_model": None,
        "files": [],
        "measurements": [],
    }
    assert check_result(task_type, edits).status == status


@pytest.mark.parametrize(
    ("first", "second"),
    [("Paper/x", "paper/x"), ("\u00e9", "e\u0301"), ("\u00c9", "e\u0301"), ("A", "a/b")],
)
def test_paths_that_clash_on_disk_are_rejected(
    check_result: Callable[..., TaskResult], first: str, second: str
) -> None:
    proposed_files = [
        {"repo_path": path, "workspace_path": "a", "sha256": "0" * 64} for path in (first, second)
    ]
    with pytest.raises(SchemaViolation, match="files"):
        check_result("kill_review", {"files": proposed_files})


def test_two_files_with_one_path_are_rejected(check_result: Callable[..., TaskResult]) -> None:
    proposed_file = {"repo_path": "a", "workspace_path": "a", "sha256": "0" * 64}
    with pytest.raises(SchemaViolation, match="files"):
        check_result("kill_review", {"files": [proposed_file, proposed_file]})


def test_a_path_cannot_be_both_a_file_and_a_folder(
    check_result: Callable[..., TaskResult],
) -> None:
    proposed_files = [
        {"repo_path": path, "workspace_path": "a", "sha256": "0" * 64} for path in ("a", "a/b")
    ]
    with pytest.raises(SchemaViolation, match="files"):
        check_result("kill_review", {"files": proposed_files})


def test_a_folder_spelled_two_ways_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    proposed_files = [
        {"repo_path": path, "workspace_path": "a", "sha256": "0" * 64} for path in ("A/x", "a/y")
    ]
    with pytest.raises(SchemaViolation, match="a folder spelled two ways"):
        check_result("kill_review", {"files": proposed_files})


def test_files_that_only_share_a_prefix_are_accepted(
    check_result: Callable[..., TaskResult],
) -> None:
    proposed_files = [
        {"repo_path": path, "workspace_path": "a", "sha256": "0" * 64}
        for path in ("a", "a-b", "a.py", "ab/c", "b/a")
    ]
    assert len(check_result("kill_review", {"files": proposed_files}).files) == 5


@pytest.mark.parametrize("sibling", ["a-b", "a.py", "a b", "a!"])
def test_a_sibling_does_not_hide_a_file_that_is_also_a_folder(
    check_result: Callable[..., TaskResult], sibling: str
) -> None:
    proposed_files = [
        {"repo_path": path, "workspace_path": "a", "sha256": "0" * 64}
        for path in ("a/b/c", sibling, "a")
    ]
    with pytest.raises(SchemaViolation, match="both a file and a folder"):
        check_result("kill_review", {"files": proposed_files})


def test_a_result_with_many_files_is_checked_quickly(
    check_result: Callable[..., TaskResult],
) -> None:
    proposed_files = [
        {"repo_path": f"d/{number}", "workspace_path": "a", "sha256": "0" * 64}
        for number in range(20_000)
    ]
    started_at = time.perf_counter()
    check_result("kill_review", {"files": proposed_files})
    assert time.perf_counter() - started_at < 5


def test_a_long_path_of_combining_marks_is_rejected_quickly(
    check_result: Callable[..., TaskResult],
) -> None:
    path = "a" + "\u0301\u0323" * 100_000
    proposed_file = {"repo_path": path, "workspace_path": "a", "sha256": "0" * 64}
    started_at = time.perf_counter()
    with pytest.raises(SchemaViolation, match="repo_path"):
        check_result("kill_review", {"files": [proposed_file]})
    assert time.perf_counter() - started_at < 2


def test_one_run_cannot_have_two_scores_for_a_metric(
    check_result: Callable[..., TaskResult],
) -> None:
    same_run = {"measurements.1.run_id": "run-001", "measurements.1.seed": 0}
    with pytest.raises(SchemaViolation, match="more than once"):
        check_result("search_step", same_run)


@pytest.mark.parametrize("edits", [{"seed": 7}, {"fidelity_level": "full"}])
def test_one_run_cannot_have_two_seeds_or_levels(
    check_result: Callable[..., TaskResult], edits: dict[str, Any]
) -> None:
    (field, conflicting), *_ = edits.items()
    with pytest.raises(SchemaViolation, match="two seeds or fidelity levels"):
        check_result("search_step", {f"measurements.2.{field}": conflicting})


@pytest.mark.parametrize(
    "task_type",
    sorted(set(TaskType) - {"search_step", "hyperparameter_tuning", "audit"}),
)
def test_a_role_that_runs_nothing_cannot_report_scores(
    check_result: Callable[..., TaskResult], task_type: str
) -> None:
    measurement = {
        "run_id": "run-001",
        "metric": "accuracy",
        "score": 0.9,
        "fidelity_level": "probe",
        "evaluator_hash": "0" * 64,
    }
    with pytest.raises(SchemaViolation, match="measurements"):
        check_result(task_type, {"measurements": [measurement]})


def test_no_llm_is_not_a_model_that_answered(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="actual_model.harness"):
        check_result("kill_review", {"actual_model": {"harness": "none", "model": "x"}})
