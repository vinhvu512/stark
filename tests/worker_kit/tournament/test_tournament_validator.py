"""The tournament validator enforces references/records.md."""

import importlib.util
from pathlib import Path
from typing import Any

import pytest

VALIDATOR_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "tournament"
    / "scripts"
    / "validate_result.py"
)
CRITERIA = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)


def build_record(criterion: str, verdict: str = "X") -> dict[str, Any]:
    return {
        "criterion": criterion,
        "verdict": verdict,
        "strength": "clear",
        "reason": "X breaks the shared assumption; Y tunes one benchmark.",
        "evidence_x": ["direction_x.delta_statement"],
        "evidence_y": ["refutation_y.surviving_delta"],
        "losing_side_best_point": "Y is cheaper to test.",
    }


def build_result() -> dict[str, Any]:
    return {
        "outcome": "complete",
        "payload": {
            "restatements": {"x": "X re-plans budgets.", "y": "Y tunes a window."},
            "criteria": [build_record(c) for c in CRITERIA],
            "both_below_min_level": False,
        },
    }


@pytest.fixture(scope="module")
def validator() -> Any:
    spec = importlib.util.spec_from_file_location("tournament_validator", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_errors(validator: Any, result: dict[str, Any], prompt: str = "simple") -> list[str]:
    return [m for _at, m in validator.build_result_errors(result, prompt=prompt)]


def test_five_cited_verdicts_pass(validator: Any) -> None:
    assert find_errors(validator, build_result()) == []


def test_an_overall_winner_is_refused(validator: Any) -> None:
    result = build_result()
    result["payload"]["winner"] = "X"

    assert "payload has an overall field 'winner'" in find_errors(validator, result)


def test_criteria_must_all_appear_in_order(validator: Any) -> None:
    result = build_result()
    result["payload"]["criteria"].reverse()

    assert any(e.startswith("criteria must be exactly") for e in find_errors(validator, result))


def test_evidence_must_point_into_the_right_side(validator: Any) -> None:
    result = build_result()
    result["payload"]["criteria"][0]["evidence_x"] = ["direction_y.hypothesis"]

    assert "significance: evidence_x needs input paths for side X" in find_errors(validator, result)


def test_a_tie_needs_no_strength_or_losing_point(validator: Any) -> None:
    result = build_result()
    tie = build_record("risk", "tie")
    del tie["strength"], tie["losing_side_best_point"]
    result["payload"]["criteria"][-1] = tie

    assert find_errors(validator, result) == []


def test_long_reasons_and_short_debates_are_reported(validator: Any) -> None:
    result = build_result()
    result["payload"]["criteria"][1]["reason"] = "One. Two. Three."

    errors = find_errors(validator, result, prompt="debate")

    assert "contribution_potential: reason must be 1 or 2 sentences" in errors
    assert "debate needs 3 to 10 turns, got 0" in errors
