"""Answers short tasks that need no tools, with Claude Code in place of a direct API call."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from arf.schemas.base import MAX_COUNT
from arf.schemas.cost import UNKNOWN_USD
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.result import ResultStatus
from arf.schemas.tasks.task import HARNESS_FAMILIES, Harness, ModelChoice, TaskType
from arf.schemas.tasks.validation import SchemaViolation, to_result
from arf.workers.harness.claude_code.events import FinalEvent, SessionReport
from arf.workers.harness.claude_code.no_tool.prompt import build_output_schema, build_prompt
from arf.workers.harness.claude_code.no_tool.session import (
    SessionNotStarted,
    SessionRequest,
    post_session,
)
from arf.workers.harness.input_files import UnreadableInput, read_input_files, read_skill

# Types whose result holds only an answer: no files, no measurements.
NO_TOOL_TASK_TYPES = frozenset(
    {
        TaskType.TOURNAMENT,
        TaskType.REFUTATION_SCAN,
        TaskType.RESOURCE_ESTIMATION,
        TaskType.INTERNAL_REVIEW,
        TaskType.HOLDOUT_REVIEW,
    }
)
WRONG_SHAPE_SUBTYPE = "error_max_structured_output_retries"
MAX_REASON_LENGTH = 500
# The operating system refuses to wait for weeks, and only after the session has started.
MAX_WALL_SECONDS = 86_400


class UnsupportedTask(ValueError):
    """This adapter cannot answer the task, whatever the model says."""


class NoToolAdapter:
    """A `HarnessAdapter` for tasks that only need the model to read and answer."""

    def __init__(self, *, skills_folder: Path, executable: str = "claude") -> None:
        self._skills_folder = skills_folder
        self._executable = executable

    def answer_task(self, task: Task, *, campaign_repo: Path) -> TaskResult:
        """Return the checked result; whatever goes wrong gives a failed result."""
        try:
            request = self._build_request(task, campaign_repo)
            report = post_session(request, executable=self._executable)
        except (UnsupportedTask, UnreadableInput, SessionNotStarted) as error:
            return _to_unstarted_result(task, str(error))
        return _to_session_result(task, report)

    def _build_request(self, task: Task, campaign_repo: Path) -> SessionRequest:
        assert_supported(task)
        model_choice = _get_model_choice(task)
        effort = task.routing.effort
        if effort is None:
            raise UnsupportedTask("the task names no effort")
        prompt = build_prompt(
            task,
            skill=read_skill(self._skills_folder, task.task_type),
            texts_by_path=read_input_files(campaign_repo, task.input_files),
        )
        return SessionRequest(
            prompt=prompt,
            output_schema=build_output_schema(task.task_type),
            model=model_choice.model,
            effort=effort,
            limits=task.limits,
        )


def assert_supported(task: Task) -> None:
    """Raise UnsupportedTask for a task that needs more than reading and answering."""
    if task.task_type not in NO_TOOL_TASK_TYPES:
        raise UnsupportedTask(f"{task.task_type} needs more than an answer")
    if task.routing.harness is not Harness.CLAUDE_CODE:
        raise UnsupportedTask(f"routed to {task.routing.harness}, not to claude_code")
    if task.limits.allowed_tools:
        raise UnsupportedTask("the task allows tools, this adapter has none")
    if task.limits.max_wall_seconds > MAX_WALL_SECONDS:
        raise UnsupportedTask(f"a short task gets at most {MAX_WALL_SECONDS} s")


def _get_model_choice(task: Task) -> ModelChoice:
    """Config load already refuses another family; a task built by hand may still name one."""
    model_choice = task.model_choice
    if model_choice is None:
        raise UnsupportedTask("the task names no model")
    if model_choice.family not in HARNESS_FAMILIES[Harness.CLAUDE_CODE]:
        raise UnsupportedTask(f"claude_code cannot serve family {model_choice.family!r}")
    return model_choice


def _to_unstarted_result(task: Task, reason: str) -> TaskResult:
    cost = {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
        "usd": 0.0,
        "gpu_hours": 0.0,
    }
    return _to_failed_result(
        task, status=ResultStatus.ERROR, reason=reason, cost=cost, actual_model=None
    )


def _to_session_result(task: Task, report: SessionReport) -> TaskResult:
    cost = _to_cost(report)
    actual_model = _to_actual_model(report)
    failure = _find_failure(task, report)
    if failure is not None:
        status, reason = failure
        return _to_failed_result(
            task, status=status, reason=reason, cost=cost, actual_model=actual_model
        )
    output = report.final.structured_output if report.final is not None else None
    fields = _build_fields(task, ResultStatus.SUCCESS, cost=cost, actual_model=actual_model)
    try:
        return to_result(json.dumps({**fields, "output": output}), task=task)
    except SchemaViolation as error:
        return _to_failed_result(
            task,
            status=ResultStatus.SCHEMA_MISMATCH,
            reason=str(error),
            cost=cost,
            actual_model=actual_model,
        )


def _find_failure(task: Task, report: SessionReport) -> tuple[ResultStatus, str] | None:
    final = report.final
    if report.was_timed_out:
        seconds = task.limits.max_wall_seconds
        return ResultStatus.TIMEOUT, f"the session was killed after {seconds} s"
    if final is None:
        return ResultStatus.ERROR, f"no final event, exit {report.exit_code}: {report.stderr}"
    if final.subtype == WRONG_SHAPE_SUBTYPE:
        return ResultStatus.SCHEMA_MISMATCH, _to_error_text(final)
    if final.is_error or report.exit_code != 0:
        return ResultStatus.ERROR, f"{_to_error_text(final)} (exit {report.exit_code})"
    if final.structured_output is None:
        return ResultStatus.SCHEMA_MISMATCH, "the session returned no structured answer"
    if report.answering_model is None:
        return ResultStatus.ERROR, "the session named no answering model"
    return _find_spend_failure(task, report, final)


def _find_spend_failure(
    task: Task, report: SessionReport, final: FinalEvent
) -> tuple[ResultStatus, str] | None:
    limits = task.limits
    if final.total_cost_usd is None:
        return ResultStatus.ERROR, "the session reported no cost"
    if final.total_cost_usd > limits.max_cost_usd:
        return ResultStatus.ERROR, f"spent {final.total_cost_usd} of {limits.max_cost_usd} usd"
    spent_tokens = report.tokens.new_input + report.tokens.output
    if limits.max_tokens is not None and spent_tokens > limits.max_tokens:
        return ResultStatus.ERROR, f"used {spent_tokens} of {limits.max_tokens} tokens"
    return None


def _to_error_text(final: FinalEvent) -> str:
    return "; ".join(final.errors or ()) or final.answer_text or final.subtype


def _to_cost(report: SessionReport) -> dict[str, float]:
    """A session that ended without a final event never said what it cost."""
    usd = report.final.total_cost_usd if report.final is not None else None
    return {
        "input_tokens": min(report.tokens.new_input, MAX_COUNT),
        "cached_input_tokens": min(report.tokens.cached_input, MAX_COUNT),
        "output_tokens": min(report.tokens.output, MAX_COUNT),
        "usd": UNKNOWN_USD if usd is None else usd,
        "gpu_hours": 0.0,
    }


def _to_actual_model(report: SessionReport) -> dict[str, str] | None:
    if report.answering_model is None:
        return None
    return {"harness": Harness.CLAUDE_CODE.value, "model": report.answering_model}


def _build_fields(
    task: Task,
    status: ResultStatus,
    *,
    cost: Mapping[str, float],
    actual_model: Mapping[str, str] | None,
) -> dict[str, Any]:
    return {
        "task_id": task.task_id,
        "task_type": task.task_type,
        "status": status,
        "files": [],
        "measurements": [],
        "evidence": [],
        "cost": cost,
        "actual_model": actual_model,
    }


def _to_failed_result(
    task: Task,
    *,
    status: ResultStatus,
    reason: str,
    cost: Mapping[str, float],
    actual_model: Mapping[str, str] | None,
) -> TaskResult:
    fields = _build_fields(task, status, cost=cost, actual_model=actual_model)
    return to_result(json.dumps({**fields, "failure_reason": _to_reason(reason)}), task=task)


def _to_reason(text: str) -> str:
    """Session text is untrusted, so one short printable line is kept."""
    printable = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(printable.split())[:MAX_REASON_LENGTH].strip() or "no reason given"
