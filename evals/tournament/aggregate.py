"""Reference aggregation of tournament verdicts, for the control plane (ARF-16) and evals.

Combines the two orders of each match per criterion (a win needs both orders; a split is a
tie) and fits Bradley-Terry per criterion with bootstrap intervals. Given overall scores and the
eligible ideas, it selects the eligible idea with the highest overall score and keeps the
per-criterion ratings as the reason it won. The overall formula, its weights and the handling of
close scores are not decided yet (TBD in the tournament design), so overall scores are an input
here, never computed.
Deterministic: no network, fixed bootstrap seed.
Usage: python aggregate.py <matches.json> [--overall <scores.json> --eligible <ids.json>]
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from typing import Any

Json = dict[str, Any]
CRITERIA = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)
Outcome = tuple[str, str, float]


def to_direction_verdict(verdict: str, match: Json) -> str | None:
    """The direction id a verdict names, or None for a tie."""
    return {"X": match["x"], "Y": match["y"]}.get(verdict)


def build_outcomes(matches: list[Json]) -> tuple[dict[str, list[Outcome]], float]:
    """Per criterion, (a, b, score of a) per match pair; and the share of position splits."""
    by_pair: dict[str, list[Json]] = defaultdict(list)
    for match in matches:
        by_pair[match["pair_id"]].append(match)
    outcomes: dict[str, list[Outcome]] = defaultdict(list)
    splits = judged = 0
    for orders in by_pair.values():
        if len(orders) != 2:
            continue
        first, second = orders
        a, b = sorted((first["x"], first["y"]))
        for criterion in CRITERIA:
            picks = [
                to_direction_verdict(find_verdict(order, criterion), order) for order in orders
            ]
            judged += 1
            if picks[0] != picks[1]:
                splits += 1
            score = 1.0 if picks == [a, a] else 0.0 if picks == [b, b] else 0.5
            outcomes[criterion].append((a, b, score))
    return outcomes, (splits / judged if judged else 0.0)


def find_verdict(match: Json, criterion: str) -> str:
    return next(c["verdict"] for c in match["criteria"] if c["criterion"] == criterion)


def calculate_bradley_terry(outcomes: list[Outcome], players: list[str]) -> dict[str, float]:
    """MM fit (Hunter 2004), log scale; ties are half wins; one pseudo-tie against the mean."""
    strength = dict.fromkeys(players, 1.0)
    for _ in range(200):
        wins = dict.fromkeys(players, 0.5)
        denominators = {p: 1.0 / (strength[p] + 1.0) for p in players}
        for a, b, score in outcomes:
            wins[a] += score
            wins[b] += 1.0 - score
            denominators[a] += 1.0 / (strength[a] + strength[b])
            denominators[b] += 1.0 / (strength[a] + strength[b])
        strength = {p: wins[p] / denominators[p] for p in players}
        mean = math.exp(sum(math.log(s) for s in strength.values()) / len(players))
        strength = {p: s / mean for p, s in strength.items()}
    return {p: round(math.log(s), 3) for p, s in strength.items()}


def calculate_intervals(
    outcomes: list[Outcome], players: list[str], *, resamples: int = 200
) -> dict[str, tuple[float, float]]:
    """90% bootstrap interval of each rating, resampling matches."""
    sampler = random.Random(0)
    draws: dict[str, list[float]] = defaultdict(list)
    for _ in range(resamples):
        sample = [sampler.choice(outcomes) for _ in outcomes]
        for player, rating in calculate_bradley_terry(sample, players).items():
            draws[player].append(rating)
    return {
        p: (sorted(v)[int(0.05 * len(v))], sorted(v)[int(0.95 * len(v)) - 1])
        for p, v in draws.items()
    }


def build_selection(ratings: Json, overall: dict[str, float], eligible: list[str]) -> Json:
    """The eligible idea with the highest overall score, with every idea's per-criterion ratings."""
    ranked = sorted((p for p in eligible if p in overall), key=lambda p: -overall[p])
    if not ranked:
        return {"selected": None, "ranking": []}
    ranking = [
        {"idea": p, "overall": overall[p], "criteria": {c: ratings[c][p] for c in CRITERIA}}
        for p in ranked
    ]
    return {"selected": ranked[0], "ranking": ranking}


def build_report(
    matches: list[Json],
    *,
    overall: dict[str, float] | None = None,
    eligible: list[str] | None = None,
) -> Json:
    outcomes, split_rate = build_outcomes(matches)
    players = sorted({m["x"] for m in matches} | {m["y"] for m in matches})
    ratings = {c: calculate_bradley_terry(outcomes[c], players) for c in CRITERIA}
    intervals = {c: calculate_intervals(outcomes[c], players) for c in CRITERIA}
    report: Json = {
        "position_split_rate": round(split_rate, 3),
        "ratings": ratings,
        "intervals": intervals,
    }
    if overall is not None:
        report["selection"] = build_selection(
            ratings, overall, players if eligible is None else eligible
        )
    return report


def read_json(path: str | None) -> Any:
    if path is None:
        return None
    with open(path) as handle:
        return json.load(handle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("matches", help="JSON list of {pair_id, x, y, criteria[]}")
    parser.add_argument("--overall", help="JSON {idea: overall score}, from the TBD formula")
    parser.add_argument("--eligible", help="JSON list of eligible idea ids; default all")
    args = parser.parse_args(argv)
    with open(args.matches) as handle:
        matches = json.load(handle)
    overall = read_json(args.overall)
    eligible = read_json(args.eligible)
    print(json.dumps(build_report(matches, overall=overall, eligible=eligible), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
