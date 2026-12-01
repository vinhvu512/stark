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
    assert (report.input_tokens, report.output_tokens) == (1202, 50)


def test_tokens_of_a_killed_session_come_from_its_messages() -> None:
    growing_usage = {"input_tokens": 2, "output_tokens": 9}
    report = read_report(
        build_assistant_event(),
        build_assistant_event(usage=growing_usage),
        build_assistant_event(id="message-2"),
    )
    assert (report.input_tokens, report.output_tokens) == (114, 14)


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
    assert report.input_tokens in (112, 1202)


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
    assert report.input_tokens == 0


def test_uncached_message_counts_its_own_tokens() -> None:
    usage = {"input_tokens": 3, "cache_read_input_tokens": None, "output_tokens": 1}
    assert read_report(build_assistant_event(usage=usage)).input_tokens == 3
