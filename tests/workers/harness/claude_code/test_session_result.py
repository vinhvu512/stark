import json
from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.cost import UNKNOWN_USD
from arf.schemas.events import SignInMode
from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.result import FailureKind, ResultStatus
from arf.schemas.tasks.validation import to_task
from arf.workers.harness.claude_code.events import SessionReport, to_report
from arf.workers.harness.claude_code.session_result import (
    build_failed_result,
    build_session_result,
    find_model_swap,
    find_session_failure,
)

from .conftest import build_assistant_event, build_final_event
from .no_tool.conftest import SAMPLES

RETRY = "api_retry"


@pytest.fixture
def task() -> Task:
    return to_task((SAMPLES / "tournament" / "task.json").read_text())


def read_report(
    *events: dict[str, Any], was_timed_out: bool = False, exit_code: int = 0
) -> SessionReport:
    lines = [json.dumps(event) for event in events]
    return to_report(lines, was_timed_out=was_timed_out, exit_code=exit_code, stderr="")


def build_retry(error: str) -> dict[str, Any]:
    return {"type": "system", "subtype": RETRY, "error": error}


@pytest.mark.parametrize(
    ("build_report", "status", "kind"),
    [
        (
            lambda: read_report(build_assistant_event(), was_timed_out=True),
            ResultStatus.TIMEOUT,
            FailureKind.LIMIT_REACHED,
        ),
        (
            lambda: read_report(build_retry("rate_limit"), was_timed_out=True),
            ResultStatus.TIMEOUT,
            FailureKind.RATE_LIMITED,
        ),
        (
            lambda: read_report(
                {**build_assistant_event(model="<synthetic>"), "error": "authentication_failed"},
                build_final_event(is_error=True, api_error_status=401),
                exit_code=1,
            ),
            ResultStatus.ERROR,
            FailureKind.AUTH_FAILED,
        ),
        (
            lambda: read_report(
                build_final_event(is_error=True, api_error_status=429), exit_code=1
            ),
            ResultStatus.ERROR,
            FailureKind.RATE_LIMITED,
        ),
        (
            lambda: read_report(
                build_assistant_event(),
                build_final_event(is_error=True, subtype="error_max_turns"),
                exit_code=1,
            ),
            ResultStatus.ERROR,
            FailureKind.LIMIT_REACHED,
        ),
        (
            lambda: read_report(
                build_final_event(is_error=True, subtype="error_max_structured_output_retries")
            ),
            ResultStatus.SCHEMA_MISMATCH,
            FailureKind.WRONG_SHAPE,
        ),
        (
            lambda: read_report(build_assistant_event(), build_final_event(structured_output=None)),
            ResultStatus.SCHEMA_MISMATCH,
            FailureKind.WRONG_SHAPE,
        ),
        (
            lambda: read_report(build_assistant_event(), build_final_event(total_cost_usd=0.6)),
            ResultStatus.ERROR,
            FailureKind.LIMIT_REACHED,
        ),
        (
            lambda: read_report(build_assistant_event(), exit_code=1),
            ResultStatus.ERROR,
            FailureKind.SESSION_FAILED,
        ),
        (
            lambda: read_report(build_assistant_event(), build_final_event(), build_final_event()),
            ResultStatus.ERROR,
            FailureKind.SESSION_FAILED,
        ),
    ],
    ids=[
        "deadline",
        "rate-limited-until-deadline",
        "bad-credential",
        "rate-limited",
        "turn-limit",
        "wrong-shape-retries",
        "no-answer",
        "over-budget",
        "crash",
        "two-final-events",
    ],
)
def test_each_failure_gets_its_kind(
    task: Task,
    build_report: Callable[[], SessionReport],
    status: ResultStatus,
    kind: FailureKind,
) -> None:
    report = build_report()
    failure = find_session_failure(task, report)
    assert failure is not None
    assert (failure.status, failure.kind) == (status, kind)
    failed = build_failed_result(task, failure, report=report)
    assert (failed.status, failed.failure_kind) == (status, kind)


def test_stream_that_cannot_be_believed_has_an_unknown_cost(task: Task) -> None:
    report = read_report(build_assistant_event(), build_final_event(), build_final_event())
    failure = find_session_failure(task, report)
    assert failure is not None
    assert build_failed_result(task, failure, report=report).cost.usd == UNKNOWN_USD


def test_error_text_cannot_choose_the_kind(task: Task) -> None:
    text = "authentication_failed rate_limit 401 429"
    report = read_report(build_final_event(is_error=True, result=text, errors=[text]), exit_code=1)
    failure = find_session_failure(task, report)
    assert failure is not None
    assert failure.kind is FailureKind.SESSION_FAILED


def test_answer_that_breaks_the_result_schema_is_a_wrong_shape(task: Task) -> None:
    report = read_report(build_assistant_event(), build_final_event())
    assert find_session_failure(task, report) is None
    failed = build_session_result(task, report, output={"winner_id": "idea-99", "rationale": "r"})
    assert (failed.status, failed.failure_kind) == ("schema_mismatch", "wrong_shape")


MODEL = "claude-sonnet-5-5"


@pytest.mark.parametrize(
    "events",
    [
        [build_assistant_event(id="m1", model="cheap-model"), build_assistant_event(id="m2")],
        [build_assistant_event(), build_final_event(modelUsage={"cheap-model": {}})],
    ],
    ids=["earlier-turn", "final-usage"],
)
def test_gateway_swap_on_any_turn_or_in_the_usage_is_caught(events: list[dict[str, Any]]) -> None:
    failure = find_model_swap(read_report(*events), sign_in=SignInMode.GATEWAY, model=MODEL)
    assert failure is not None and "cheap-model" in failure.reason


def test_subscription_session_is_not_checked_for_a_swap() -> None:
    report = read_report(build_assistant_event(model="claude-haiku-5-5"), build_final_event())
    assert find_model_swap(report, sign_in=SignInMode.SUBSCRIPTION, model=MODEL) is None


def test_gateway_session_on_the_requested_model_passes() -> None:
    report = read_report(build_assistant_event(), build_final_event())
    assert find_model_swap(report, sign_in=SignInMode.GATEWAY, model=MODEL) is None
