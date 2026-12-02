import json
from typing import Any

import pytest

from arf.workers.harness.claude_code.events import SessionReport, to_report

from .conftest import build_assistant_event, build_final_event


def read_report(*events: dict[str, Any] | str) -> SessionReport:
    lines = [event if isinstance(event, str) else json.dumps(event) for event in events]
    return to_report(lines, was_timed_out=False, exit_code=0, stderr="")


def test_tokens_come_from_the_final_event() -> None:
    report = read_report(build_assistant_event(), build_final_event())
    assert report.tokens == (1002, 200, 50)


def test_tokens_of_a_killed_session_come_from_its_messages() -> None:
    growing_usage = {"input_tokens": 2, "cache_read_input_tokens": 7, "output_tokens": 9}
    report = read_report(
        build_assistant_event(),
        build_assistant_event(usage=growing_usage),
        build_assistant_event(id="message-2"),
    )
    assert report.tokens == (104, 17, 14)


def test_answering_model_is_the_last_one_that_spoke() -> None:
    report = read_report(
        build_assistant_event(),
        build_assistant_event(id="message-2", model="claude-opus-5-5"),
        build_assistant_event(id="message-3", model="<synthetic>"),
    )
    assert report.answering_model == "claude-opus-5-5"


@pytest.mark.parametrize(
    "noise",
    ["", "not json", "[]", '{"type": "system"}', '{"type": "result"}', "[" * 200_000],
    ids=["empty", "text", "list", "unknown", "incomplete", "deep"],
)
def test_unknown_events_are_skipped(noise: str) -> None:
    report = read_report(noise, build_final_event(), noise)
    assert report.final is not None
    assert report.final.total_cost_usd == 0.01


@pytest.mark.parametrize("model", ["", " ", "\ud800"])
def test_unusable_model_name_is_not_an_answering_model(model: str) -> None:
    assert read_report(build_assistant_event(model=model)).answering_model is None


def test_unencodable_error_text_keeps_the_event_and_its_cost() -> None:
    report = read_report(build_final_event(result="\ud800", errors=["\ud800"], subtype="\ud800"))
    assert report.final is not None
    assert report.final.total_cost_usd == 0.01


@pytest.mark.parametrize(
    "edits",
    [
        {"errors": None},
        {"result": 5},
        {"modelUsage": None},
        {"modelUsage": {"claude-sonnet-5-5": {"inputTokens": 1.5}}},
    ],
)
def test_odd_optional_field_keeps_the_event_and_its_cost(edits: dict[str, Any]) -> None:
    report = read_report(build_assistant_event(), build_final_event(**edits))
    assert report.final is not None
    assert report.final.total_cost_usd == 0.01
    assert report.tokens in ((102, 10, 5), (1002, 200, 50))


@pytest.mark.parametrize("usd", [-1, "lots", float("nan")])
def test_impossible_cost_is_no_cost(usd: object) -> None:
    report = read_report(build_final_event(total_cost_usd=usd))
    assert report.final is not None
    assert report.final.total_cost_usd is None


def test_final_event_without_an_error_flag_is_no_final_event() -> None:
    event = build_final_event()
    del event["is_error"]
    assert read_report(event).final is None


@pytest.mark.parametrize("usage", [None, {"input_tokens": -1}])
def test_odd_usage_keeps_the_answering_model(usage: object) -> None:
    report = read_report(build_assistant_event(usage=usage))
    assert report.answering_model == "claude-sonnet-5-5"
    assert report.tokens == (0, 0, 0)


def test_uncached_message_counts_its_own_tokens() -> None:
    usage = {"input_tokens": 3, "cache_read_input_tokens": None, "output_tokens": 1}
    assert read_report(build_assistant_event(usage=usage)).tokens == (3, 0, 1)


def test_api_errors_are_collected_from_retries_and_messages() -> None:
    report = read_report(
        {"type": "system", "subtype": "init"},
        {"type": "system", "subtype": "api_retry", "error": "overloaded"},
        {"type": "system", "subtype": "api_retry", "error": "rate_limit"},
        {**build_assistant_event(model="<synthetic>"), "error": "authentication_failed"},
        build_final_event(),
    )
    assert report.api_errors == ("overloaded", "rate_limit", "authentication_failed")
    assert report.stream_problem is None


@pytest.mark.parametrize(
    ("extra_event", "problem"),
    [
        (build_final_event(), "2 final events"),
        ({"type": "system", "subtype": "init"}, "started 2 times"),
    ],
)
def test_stream_that_starts_or_ends_twice_is_not_believed(
    extra_event: dict[str, Any], problem: str
) -> None:
    init = {"type": "system", "subtype": "init"}
    report = read_report(init, build_assistant_event(), build_final_event(), extra_event)
    assert problem in (report.stream_problem or "")


def test_two_final_events_leave_no_final_event() -> None:
    report = read_report(build_assistant_event(), build_final_event(), build_final_event())
    assert report.final is None
