"""Turns what a Claude Code session reported into a checked result, without raising."""

import json
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from arf.schemas.base import MAX_COUNT
from arf.schemas.cost import UNKNOWN_USD
from arf.schemas.events import SignInMode
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.result import FailureKind, ResultStatus
from arf.schemas.tasks.task import Harness
from arf.schemas.tasks.validation import SchemaViolation, to_result
from arf.workers.harness.claude_code.events import FinalEvent, SessionReport

WRONG_SHAPE_SUBTYPE = "error_max_structured_output_retries"
MAX_REASON_LENGTH = 500
UNSPENT_COST: Mapping[str, float] = {
    "input_tokens": 0,
    "cached_input_tokens": 0,
    "output_tokens": 0,
    "usd": 0.0,
    "gpu_hours": 0.0,
}
AUTH_FAILURE_STATUSES = frozenset({401, 403})
RATE_LIMIT_STATUS = 429


class SessionFailure(NamedTuple):
    status: ResultStatus
    kind: FailureKind
    reason: str


def find_session_failure(task: Task, report: SessionReport) -> SessionFailure | None:
    """Return why the session failed, or None when its answer may be checked."""
    final = report.final
    if report.stream_problem is not None:
        return SessionFailure(ResultStatus.ERROR, FailureKind.SESSION_FAILED, report.stream_problem)
    if report.was_timed_out:
        return _to_timeout_failure(task, report)
    if final is None:
        reason = f"no final event, exit {report.exit_code}: {report.stderr}"
        return SessionFailure(ResultStatus.ERROR, _to_error_kind(report), reason)
    if final.subtype == WRONG_SHAPE_SUBTYPE:
        return SessionFailure(
            ResultStatus.SCHEMA_MISMATCH, FailureKind.WRONG_SHAPE, _to_error_text(final)
        )
    if final.is_error or report.exit_code != 0:
        reason = f"{_to_error_text(final)} (exit {report.exit_code})"
        return SessionFailure(ResultStatus.ERROR, _to_error_kind(report), reason)
    if final.structured_output is None:
        reason = "the session returned no structured answer"
        return SessionFailure(ResultStatus.SCHEMA_MISMATCH, FailureKind.WRONG_SHAPE, reason)
    if report.answering_model is None:
        reason = "the session named no answering model"
        return SessionFailure(ResultStatus.ERROR, FailureKind.SESSION_FAILED, reason)
    return _find_spend_failure(task, report, final)


def find_model_swap(
    report: SessionReport, *, sign_in: SignInMode, model: str
) -> SessionFailure | None:
    """A gateway can map one model name to another; the task must not pass on a swap."""
    swapped = sorted(report.models - {model})
    if sign_in is not SignInMode.GATEWAY or not swapped:
        return None
    reason = f"the gateway answered with {', '.join(swapped)}, not {model}"
    return SessionFailure(ResultStatus.ERROR, FailureKind.SESSION_FAILED, reason)


def build_session_result(
    task: Task,
    report: SessionReport,
    *,
    output: Any,
    evidence: Sequence[Any] = (),
    files: Sequence[Mapping[str, str]] = (),
) -> TaskResult:
    """Return the checked success, or a failed result when it breaks the result schema."""
    fields = _build_fields(task, ResultStatus.SUCCESS, report=report)
    answer = {**fields, "output": output, "evidence": list(evidence), "files": list(files)}
    try:
        return to_result(json.dumps(answer), task=task)
    except (SchemaViolation, TypeError, ValueError) as error:
        failure = SessionFailure(ResultStatus.SCHEMA_MISMATCH, FailureKind.WRONG_SHAPE, str(error))
        return build_failed_result(task, failure, report=report)


def build_failed_result(
    task: Task, failure: SessionFailure, *, report: SessionReport | None
) -> TaskResult:
    """A failed result carries no files, measurements or evidence, so building it cannot fail."""
    fields = _build_fields(task, failure.status, report=report)
    reason = {"failure_reason": _to_reason(failure.reason), "failure_kind": failure.kind}
    return to_result(json.dumps({**fields, **reason}), task=task)


def build_unstarted_result(task: Task, kind: FailureKind, reason: str) -> TaskResult:
    """Return the failed result of a task that never reached a session: nothing was spent."""
    return build_failed_result(task, SessionFailure(ResultStatus.ERROR, kind, reason), report=None)


def to_cost(report: SessionReport | None) -> dict[str, float]:
    """A session that ended without a final event never said what it cost."""
    if report is None:
        return dict(UNSPENT_COST)
    usd = report.final.total_cost_usd if report.final is not None else None
    return {
        "input_tokens": min(report.tokens.new_input, MAX_COUNT),
        "cached_input_tokens": min(report.tokens.cached_input, MAX_COUNT),
        "output_tokens": min(report.tokens.output, MAX_COUNT),
        "usd": UNKNOWN_USD if usd is None else usd,
        "gpu_hours": 0.0,
    }


def to_actual_model(report: SessionReport | None) -> dict[str, str] | None:
    if report is None or report.answering_model is None:
        return None
    return {"harness": Harness.CLAUDE_CODE.value, "model": report.answering_model}


def _to_timeout_failure(task: Task, report: SessionReport) -> SessionFailure:
    seconds = task.limits.max_wall_seconds
    if report.api_errors and report.api_errors[-1] == "rate_limit":
        reason = f"the model refused requests for usage limits until the {seconds} s deadline"
        return SessionFailure(ResultStatus.TIMEOUT, FailureKind.RATE_LIMITED, reason)
    reason = f"the session was killed after {seconds} s"
    return SessionFailure(ResultStatus.TIMEOUT, FailureKind.LIMIT_REACHED, reason)


def _to_error_kind(report: SessionReport) -> FailureKind:
    final = report.final
    status = final.api_error_status if final is not None else None
    if "authentication_failed" in report.api_errors or status in AUTH_FAILURE_STATUSES:
        return FailureKind.AUTH_FAILED
    if "rate_limit" in report.api_errors[-1:] or status == RATE_LIMIT_STATUS:
        return FailureKind.RATE_LIMITED
    if final is not None and final.subtype.startswith("error_max_"):
        return FailureKind.LIMIT_REACHED
    return FailureKind.SESSION_FAILED


def _find_spend_failure(
    task: Task, report: SessionReport, final: FinalEvent
) -> SessionFailure | None:
    limits = task.limits
    if final.total_cost_usd is None:
        reason = "the session reported no cost"
        return SessionFailure(ResultStatus.ERROR, FailureKind.SESSION_FAILED, reason)
    if final.total_cost_usd > limits.max_cost_usd:
        reason = f"spent {final.total_cost_usd} of {limits.max_cost_usd} usd"
        return SessionFailure(ResultStatus.ERROR, FailureKind.LIMIT_REACHED, reason)
    spent_tokens = report.tokens.new_input + report.tokens.output
    if limits.max_tokens is not None and spent_tokens > limits.max_tokens:
        reason = f"used {spent_tokens} of {limits.max_tokens} tokens"
        return SessionFailure(ResultStatus.ERROR, FailureKind.LIMIT_REACHED, reason)
    return None


def _to_error_text(final: FinalEvent) -> str:
    return "; ".join(final.errors or ()) or final.answer_text or final.subtype


def _build_fields(
    task: Task, status: ResultStatus, *, report: SessionReport | None
) -> dict[str, Any]:
    return {
        "task_id": task.task_id,
        "task_type": task.task_type,
        "status": status,
        "files": [],
        "measurements": [],
        "evidence": [],
        "cost": to_cost(report),
        "actual_model": to_actual_model(report),
    }


def _to_reason(text: str) -> str:
    """Session text is untrusted, so one short printable line is kept."""
    printable = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(printable.split())[:MAX_REASON_LENGTH].strip() or "no reason given"
