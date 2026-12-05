"""Reference aggregation: order consistency, per-criterion ratings and top-score selection."""

import importlib.util
from pathlib import Path
from typing import Any

import pytest

AGGREGATE_PATH = Path(__file__).resolve().parents[3] / "evals" / "tournament" / "aggregate.py"
CRITERIA = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)


def build_match(pair_id: str, x: str, y: str, verdicts: dict[str, str]) -> dict[str, Any]:
    return {
        "pair_id": pair_id,
        "x": x,
        "y": y,
        "criteria": [{"criterion": c, "verdict": verdicts.get(c, "tie")} for c in CRITERIA],
    }


def build_both_orders(pair_id: str, winner: str, loser: str, criteria: dict[str, str]) -> list[Any]:
    """The same judgement in both label orders: criteria map to 'winner' or 'loser'."""
    first = {c: "X" if side == "winner" else "Y" for c, side in criteria.items()}
    second = {c: "Y" if side == "winner" else "X" for c, side in criteria.items()}
    return [build_match(pair_id, winner, loser, first), build_match(pair_id, loser, winner, second)]


@pytest.fixture(scope="module")
def aggregate() -> Any:
    spec = importlib.util.spec_from_file_location("tournament_aggregate", AGGREGATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_split_across_orders_counts_as_a_tie(aggregate: Any) -> None:
    same_label = [
        build_match("p1", "A", "B", {"significance": "X"}),
        build_match("p1", "B", "A", {"significance": "X"}),
    ]

    outcomes, split_rate = aggregate.build_outcomes(same_label)

    assert outcomes["significance"] == [("A", "B", 0.5)]
    assert split_rate == pytest.approx(1 / 5)


def test_consistent_wins_raise_the_rating(aggregate: Any) -> None:
    matches = build_both_orders("p1", "A", "B", {"significance": "winner"})

    report = aggregate.build_report(matches)

    assert report["ratings"]["significance"]["A"] > report["ratings"]["significance"]["B"]
    assert report["position_split_rate"] == 0.0


def test_the_eligible_idea_with_the_highest_overall_score_is_selected(aggregate: Any) -> None:
    matches = build_both_orders("p1", "A", "B", dict.fromkeys(CRITERIA, "winner"))
    matches += build_both_orders("p2", "B", "C", dict.fromkeys(CRITERIA, "winner"))
    overall = {"A": 3.0, "B": 2.0, "C": 1.0}

    report = aggregate.build_report(matches, overall=overall, eligible=["B", "C"])

    selection = report["selection"]
    assert selection["selected"] == "B"
    assert [row["idea"] for row in selection["ranking"]] == ["B", "C"]
    assert set(selection["ranking"][0]["criteria"]) == set(CRITERIA)


def test_no_overall_scores_means_no_selection(aggregate: Any) -> None:
    matches = build_both_orders("p1", "A", "B", {"significance": "winner"})

    assert "selection" not in aggregate.build_report(matches)


def test_no_eligible_idea_selects_nothing(aggregate: Any) -> None:
    matches = build_both_orders("p1", "A", "B", {"significance": "winner"})

    report = aggregate.build_report(matches, overall={"A": 1.0}, eligible=[])

    assert report["selection"] == {"selected": None, "ranking": []}
