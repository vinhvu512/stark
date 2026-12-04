"""The frontier-scan validator keeps the payload shape stable across runs."""

import importlib.util
from pathlib import Path
from typing import Any

import pytest

VALIDATOR_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "frontier-scan"
    / "scripts"
    / "validate_result.py"
)


def build_payload() -> dict[str, Any]:
    return {
        "review_questions": [{"id": "Q1"}],
        "papers": [
            {
                "id": "P1",
                "openalex_id": "W1",
                "band": "recent",
                "venue_class": "a",
                "band_reason": "CORE A NAACL 2025, 9 months",
            },
            {
                "id": "P2",
                "arxiv_id": "2401.00001",
                "band": "excluded",
                "band_reason": "general model, not about the problem",
            },
        ],
        "claims": [{"id": "C1", "paper": "P1", "quote": "q"}],
        "key_groups": [],
        "method_families": [],
        "result_rows": [],
        "assumption_status": [{"assumption": "A1"}],
        "openings": [],
        "gaps": [],
        "screening_log": [],
        "must_screen": ["W1", "2401.00001"],
        "query_ledger": [],
        "data_cutoff": {},
        "funnel": {},
    }


@pytest.fixture(scope="module")
def validator() -> Any:
    spec = importlib.util.spec_from_file_location("frontier_validator", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_errors(validator: Any, payload: dict[str, Any], outcome: str = "complete") -> list[str]:
    return [m for _at, m in validator.build_result_errors({"outcome": outcome, "payload": payload})]


def test_flat_payload_passes(validator: Any) -> None:
    assert find_errors(validator, build_payload()) == []


def test_nested_records_and_old_outcomes_are_refused(validator: Any) -> None:
    nested = {"records": build_payload()}

    assert "payload.records: put each record list directly under payload" in find_errors(
        validator, nested
    )
    assert find_errors(validator, build_payload(), outcome="success") == [
        "must be one of ['blocked', 'complete', 'partial']"
    ]


def test_dangling_papers_empty_quotes_and_bad_venues_are_reported(validator: Any) -> None:
    payload = build_payload()
    payload["claims"][0].update({"paper": "P9", "quote": " "})
    payload["papers"][0]["venue_class"] = "other"

    errors = find_errors(validator, payload)

    assert "claim C1 cites paper 'P9' not in papers" in errors
    assert "claim C1 has no quote" in errors
    assert "paper P1 is recent but venue_class is 'other'" in errors


def test_a_must_screen_paper_without_a_record_is_a_silent_drop(validator: Any) -> None:
    payload = build_payload()
    payload["must_screen"].append("W4414197699")
    del payload["papers"][1]["band_reason"]

    errors = find_errors(validator, payload)

    assert (
        "must_screen ids without a Paper record (screen them or exclude them): ['W4414197699']"
        in errors
    )
    assert "paper P2 has no band_reason" in errors


def test_a_pool_paper_without_a_record_fails_validation(validator: Any) -> None:
    pool = [
        {"openalex_id": "W1", "title": "kept"},
        {"openalex_id": "W4414197699", "title": "ClusterKV"},
    ]

    errors = [
        m
        for _at, m in validator.build_result_errors(
            {"outcome": "complete", "payload": build_payload()}, pool
        )
    ]

    assert errors == ["1 pool papers have no Paper record (screen them): ['W4414197699 ClusterKV']"]


def test_an_opening_must_name_every_paper_that_partly_breaks_its_assumption(
    validator: Any,
) -> None:
    payload = build_payload()
    payload["assumption_status"] = [{"assumption": "A2", "broken_by": [{"paper": "P2"}]}]
    payload["openings"] = [{"id": "O1", "assumption": "A2", "nearest_attempts": []}]

    assert find_errors(validator, payload) == [
        "opening O1 omits papers that partly break A2: ['P2']"
    ]


def test_auto_excluded_pool_papers_need_no_record(validator: Any) -> None:
    pool = [{"openalex_id": "W99", "title": "ResNet", "auto_excluded": "generic backbone"}]

    errors = validator.build_result_errors(
        {"outcome": "complete", "payload": build_payload()}, pool
    )

    assert errors == []
