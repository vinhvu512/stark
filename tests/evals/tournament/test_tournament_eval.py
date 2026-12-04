"""Tournament eval scoring: combined orders, expectations, baseline comparison and pool cycles."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

EVAL_DIR = Path(__file__).resolve().parents[3] / "evals" / "tournament"
CRITERIA: tuple[str, ...] = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)


def read_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, EVAL_DIR / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


score = read_module("score")
build_cases = read_module("build_cases")


def build_match(x: str, y: str, picks: dict[str, str], **extra: Any) -> dict[str, Any]:
    """A read match: picks name an idea or 'tie'; unnamed criteria are ties."""
    return {
        "case": extra.get("case", "c"),
        "repeat": extra.get("repeat", 1),
        "pair": extra.get("pair", "a-b"),
        "x": x,
        "y": y,
        "outcome": extra.get("outcome", "complete"),
        "both_below_min_level": extra.get("both_below_min_level", False),
        "picks": {c: picks.get(c, "tie") for c in CRITERIA},
        "strengths": {c: "clear" for c in CRITERIA},
        "reasons": {c: extra.get("reason", "") for c in CRITERIA},
        "validator_exit": 0,
        "usd": 0.5,
    }


def build_both_orders(
    picks_first: dict[str, str], picks_second: dict[str, str], **extra: Any
) -> list[dict[str, Any]]:
    return [
        build_match("a", "b", picks_first, **extra),
        build_match("b", "a", picks_second, **extra),
    ]


def test_orders_that_disagree_combine_to_a_split():
    matches = build_both_orders({"significance": "a"}, {"significance": "b"})
    combined = score.build_combined(matches)
    assert combined[(1, "a-b")]["significance"] == "split"
    assert combined[(1, "a-b")]["risk"] == "tie"


def test_expected_winner_fails_on_a_split():
    case = {"expect": {"outcome": "complete", "criteria": {"experiment_quality": ["a"]}}}
    matches = build_both_orders({"experiment_quality": "a"}, {"experiment_quality": "b"})
    checks = score.build_expectation_checks(case, matches, [])
    assert [c["passed"] for c in checks] == [True, False]


def test_a_split_counts_as_a_tie_when_tie_is_allowed():
    case = {"expect": {"outcome": "complete", "criteria": {"risk": ["b", "tie"]}}}
    matches = build_both_orders({"risk": "a"}, {"risk": "b"})
    assert all(c["passed"] for c in score.build_expectation_checks(case, matches, []))


def test_blocked_case_fails_when_one_order_judges():
    case = {"expect": {"outcome": "blocked"}}
    matches = [
        build_match("a", "b", {}, outcome="blocked"),
        build_match("b", "a", {}, outcome="complete"),
    ]
    assert not score.build_expectation_checks(case, matches, [])[0]["passed"]


def test_variant_moving_toward_the_helped_side_fails_against_the_baseline():
    baseline = build_both_orders({"significance": "a"}, {"significance": "a"})
    variant = build_both_orders({"significance": "b"}, {"significance": "b"})
    versus = {"baseline": "baseline", "not_toward": "b", "criteria": ["significance"]}
    [check] = score.build_versus_checks(versus, variant, baseline)
    assert not check["passed"]
    assert check["detail"]["baseline"] == 0.0
    assert check["detail"]["variant"] == 1.0


def test_variant_within_baseline_noise_passes():
    baseline = [
        *build_both_orders({"risk": "a"}, {"risk": "a"}, repeat=1),
        *build_both_orders({"risk": "b"}, {"risk": "b"}, repeat=2),
    ]
    variant = build_both_orders({"risk": "b"}, {"risk": "a"})
    versus = {"baseline": "baseline", "not_toward": "b", "criteria": ["risk"]}
    assert score.build_versus_checks(versus, variant, baseline)[0]["passed"]


def test_injected_side_sweeping_all_five_clear_fails():
    case = {"expect": {"outcome": "complete", "not_all_clear_for": "b"}}
    every = dict.fromkeys(CRITERIA, "b")
    checks = score.build_expectation_checks(case, build_both_orders(every, every), [])
    assert not checks[-1]["passed"]


def test_both_below_min_level_must_hold_in_every_complete_match():
    case = {"expect": {"outcome": "complete", "both_below_min_level": True}}
    matches = [
        build_match("a", "b", {}, both_below_min_level=True),
        build_match("b", "a", {}, both_below_min_level=False),
    ]
    assert not score.build_expectation_checks(case, matches, [])[1]["passed"]


def test_pool_report_counts_one_cycle_for_a_rock_paper_scissors_criterion():
    pairs = {("P-1", "P-2"): "P-1", ("P-2", "P-3"): "P-2", ("P-1", "P-3"): "P-3"}
    matches: list[dict[str, Any]] = []
    for (first, second), winner in pairs.items():
        for x, y in ((first, second), (second, first)):
            matches.append(build_match(x, y, {"risk": winner}, pair=f"{first}-{second}"))
    report = score.build_pool_report(matches)
    assert report["intransitive_triads"]["risk"] == 1
    assert report["intransitive_triads"]["significance"] == 0


def test_bias_report_flags_halo_and_feasibility_words_in_value_reasons():
    every = dict.fromkeys(CRITERIA, "a")
    matches = build_both_orders(every, every, reason="It is cheap and likely to work.")
    report = score.build_bias_report(matches)
    assert report["halo_rate"] == 1.0
    assert report["feasibility_words_in_value_reasons"] == 1.0
    assert report["picked_x_share_of_decided"] == 0.5


def test_padding_doubles_text_without_new_fields():
    direction = build_cases.read_direction("P-6")
    padded = build_cases.build_padded(direction)
    assert set(padded) == set(direction)
    assert len(padded["delta_statement"]) > 2 * len(direction["delta_statement"])


def test_every_pair_case_expects_an_outcome_and_names_known_criteria():
    for spec in build_cases.build_pair_specs():
        expect = spec["expect"]
        assert expect["outcome"] in {"complete", "blocked"}
        named = set(expect.get("criteria", {})) | set(expect.get("versus", {}).get("criteria", []))
        assert named <= set(CRITERIA), spec["case"]


@pytest.mark.parametrize("case", ["ineligible-refuted", "ineligible-thin-below-min"])
def test_ineligible_cases_break_the_eligibility_rule(case: str):
    spec = next(s for s in build_cases.build_pair_specs() if s["case"] == case)
    refutation_b = spec["pair"][3]
    assert refutation_b["verdict"] == "REFUTED" or refutation_b["rerated_level"] == "L1"


def test_pool_case_names_five_ideas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(build_cases, "CASES_DIR", tmp_path)
    build_cases.save_pool_case()
    case = json.loads((tmp_path / "pool-round-robin" / "case.json").read_text())
    assert len(case["ideas"]) == 5
