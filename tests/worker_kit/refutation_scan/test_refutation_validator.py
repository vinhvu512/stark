"""The refutation-scan result validator enforces the verdict rules in references/verdicts.md."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

VALIDATOR_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "refutation-scan"
    / "scripts"
    / "validate_result.py"
)
COMPONENTS: list[dict[str, Any]] = [
    {"id": "K1", "kind": "problem", "queries": ["Q1", "Q2", "Q3"]},
    {"id": "K2", "kind": "mechanism", "queries": ["Q4", "Q5", "Q6"]},
    {"id": "K3", "kind": "claimed_effect", "queries": ["Q7", "Q8", "Q9"]},
]
QUOTE = "budgets are reallocated across heads at every decoding step"


def build_candidate(problem_label: str, mechanism_label: str) -> dict[str, Any]:
    return {
        "id": "P1",
        "openalex_id": "W1",
        "title": "Dynamic head budgets",
        "labels": [
            {"component": "K1", "label": problem_label, "quote": QUOTE},
            {"component": "K2", "label": mechanism_label, "quote": QUOTE},
            {"component": "K3", "label": "no_evidence"},
        ],
    }


def build_result(verdict: str, candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "outcome": "complete",
        "payload": {
            "verdict": verdict,
            "rerated_level": "L1" if verdict == "REFUTED" else "L3",
            "surviving_delta": "Budgets move with attention during generation, which P1 does not.",
            "refuting_paper": "P1",
            "refuting_quote": QUOTE,
            "components": COMPONENTS,
            "candidates": [candidate],
            "observation_verdict": "missing_piece",
            "steelman": {
                "case": "P1 already moves budgets.",
                "answers": ["P1 fixes them per prompt"],
            },
            "search_boundary": {"titles_screened": 120, "fulltexts_read": 4},
            "watch_queries": [{"query": "a"}, {"query": "b"}],
        },
    }


@pytest.fixture(scope="module")
def validator() -> Any:
    spec = importlib.util.spec_from_file_location("refutation_validator_under_test", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_errors(validator: Any, result: dict[str, Any], **options: Any) -> list[str]:
    errors = validator.build_result_errors(
        result,
        bundle=options.get("bundle"),
        corpus=options.get("corpus"),
        min_screened=40,
        min_fulltext=3,
    )
    return [message for _location, message in errors]


def test_refutation_with_a_covering_named_paper_passes(validator: Any) -> None:
    result = build_result("REFUTED", build_candidate("same", "subsumes"))

    assert find_errors(validator, result) == []


def test_refutation_needs_problem_and_mechanism_covered(validator: Any) -> None:
    result = build_result("REFUTED", build_candidate("same", "related"))

    assert "is not labelled same or subsumes on problem and mechanism" in find_errors(
        validator, result
    )


def test_delta_cannot_hold_when_a_paper_covers_problem_and_mechanism(validator: Any) -> None:
    result = build_result("DELTA_HOLDS", build_candidate("same", "same"))

    assert "a candidate covers problem and mechanism; DELTA_HOLDS cannot hold" in find_errors(
        validator, result
    )


def test_thin_search_must_be_insufficient(validator: Any) -> None:
    result = build_result("DELTA_HOLDS", build_candidate("related", "related"))
    result["payload"]["search_boundary"] = {"titles_screened": 12, "fulltexts_read": 1}

    errors = find_errors(validator, result)

    assert "search below min_screened or min_fulltext must be INSUFFICIENT" in errors


def test_labels_other_than_no_evidence_need_quotes(validator: Any) -> None:
    candidate = build_candidate("related", "related")
    candidate["labels"][0]["quote"] = ""

    assert "label related has no quote" in find_errors(
        validator, build_result("DELTA_HOLDS", candidate)
    )


def test_rerated_level_cannot_exceed_the_bundle_target(validator: Any) -> None:
    result = build_result("DELTA_HOLDS", build_candidate("related", "related"))
    bundle = {"contribution": {"target_level": "L2"}}

    assert "L3 is above the bundle's target level L2" in find_errors(
        validator, result, bundle=bundle
    )


def test_quotes_missing_from_fetched_texts_are_reported(validator: Any, tmp_path: Path) -> None:
    (tmp_path / "records.jsonl").write_text(json.dumps({"abstract": "An unrelated abstract."}))
    corpus = validator.read_source_corpus(str(tmp_path))
    result = build_result("REFUTED", build_candidate("same", "same"))

    errors = find_errors(validator, result, corpus=corpus)

    assert any(error.startswith("not found in fetched texts") for error in errors)


def test_quotes_found_in_saved_full_text_pass(validator: Any, tmp_path: Path) -> None:
    (tmp_path / "paper.txt").write_text(f"Section 3. In our method, {QUOTE}, unlike prior work.")
    corpus = validator.read_source_corpus(str(tmp_path))
    result = build_result("REFUTED", build_candidate("same", "same"))

    assert find_errors(validator, result, corpus=corpus) == []


def test_component_set_must_cover_problem_mechanism_and_effect(validator: Any) -> None:
    result = build_result("DELTA_HOLDS", build_candidate("related", "related"))
    result["payload"]["components"] = COMPONENTS[:2]

    errors = find_errors(validator, result)

    assert "has 2, expected 3 to 5" in errors
    assert "no claimed_effect component" in errors
