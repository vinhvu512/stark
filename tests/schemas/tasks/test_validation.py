import traceback
from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import (
    MAX_ERROR_LENGTH,
    MAX_ERRORS,
    SchemaViolation,
    to_result,
    to_task,
)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"task_id": "task-999"}, "task_id"),
        ({"actual_model": None}, "actual_model"),
    ],
)
def test_result_that_does_not_answer_the_task_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("kill_review", edits)


@pytest.mark.parametrize(
    "actual_model",
    [
        {"harness": "claude_code", "model": "claude-haiku-5-5"},
        {"harness": "pi", "model": "claude-opus-5-5"},
    ],
)
def test_success_from_another_model_or_harness_is_rejected(
    check_result: Callable[..., TaskResult], actual_model: dict[str, str]
) -> None:
    with pytest.raises(SchemaViolation, match="claude_code/claude-opus-5-5 was requested"):
        check_result("kill_review", {"actual_model": actual_model})


def test_failure_keeps_whichever_model_answered(
    check_result: Callable[..., TaskResult],
) -> None:
    failed = check_result(
        "kill_review",
        {
            "status": "error",
            "output": ...,
            "failure_reason": "killed",
            "failure_kind": "session_failed",
            "actual_model.model": "claude-haiku-5-5",
        },
    )
    assert failed.actual_model is not None
    assert failed.actual_model.model == "claude-haiku-5-5"


def test_model_is_not_allowed_when_the_task_uses_no_llm(
    check_result: Callable[..., TaskResult],
) -> None:
    with pytest.raises(SchemaViolation, match="actual_model"):
        check_result("hyperparameter_tuning", {"actual_model": {"harness": "pi", "model": "m"}})


@pytest.mark.parametrize("raw_json", ["", "{", "[]", "null", b"\xff"])
def test_payload_that_is_not_a_json_object_is_rejected(raw_json: str | bytes) -> None:
    with pytest.raises(SchemaViolation):
        to_task(raw_json)


def test_result_of_another_task_type_is_rejected(
    check_task: Callable[..., Task], check_result: Callable[..., TaskResult]
) -> None:
    review = check_result("internal_review", {})
    with pytest.raises(SchemaViolation, match="task_type"):
        to_result(review.model_dump_json(), task=check_task("holdout_review", {}))


def test_output_of_another_task_type_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="output"):
        check_result("kill_review", {"task_type": "audit"})


def test_violation_lists_every_broken_field(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation) as caught:
        check_task("kill_review", {"role": "boss", "campaign_id": ""})
    assert len(caught.value.errors) == 2


def test_task_survives_a_round_trip(check_task: Callable[..., Task]) -> None:
    task = check_task("search_step", {})
    assert to_task(task.model_dump_json()) == task


@pytest.mark.parametrize("task_type", ["search_step", "hyperparameter_tuning"])
def test_measurement_at_another_fidelity_level_is_rejected(
    check_result: Callable[..., TaskResult], task_type: str
) -> None:
    with pytest.raises(SchemaViolation, match="measurements.fidelity_level"):
        check_result(task_type, {}, task_edits={"fidelity_level": "confirm"})


def test_error_lines_escape_worker_text(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation) as caught:
        check_task("kill_review", {"x\n2026 INFO accepted\x1b[31m": 1})
    assert len(str(caught.value).splitlines()) == 1
    assert str(caught.value).isprintable()


def test_traceback_holds_no_raw_worker_text(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation) as caught:
        check_task("kill_review", {"x\n2026 INFO accepted\x1b[31m": 1})
    printed = "".join(traceback.format_exception(caught.value))
    assert "\n2026 INFO accepted" not in printed
    assert "\x1b" not in printed


def test_escaped_text_is_bounded(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation) as caught:
        check_task("kill_review", {"\x1b" * 1000: 1})
    assert len(str(caught.value)) <= MAX_ERROR_LENGTH


def test_error_text_is_bounded(
    check_task: Callable[..., Task], check_result: Callable[..., TaskResult]
) -> None:
    with pytest.raises(SchemaViolation) as many_errors:
        check_task("kill_review", {f"unknown{number}": 1 for number in range(1000)})
    with pytest.raises(SchemaViolation) as long_error:
        check_result("kill_review", {"task_id": "a" * 100_000})
    assert len(many_errors.value.errors) == MAX_ERRORS
    assert len(str(long_error.value)) <= MAX_ERROR_LENGTH
