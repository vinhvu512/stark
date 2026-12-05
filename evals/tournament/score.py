"""Score a tournament eval run against each case's expectations, and report the judge's biases.

Per pair case: the outcome, the expected per-criterion verdicts (both orders must agree), the
both_below_min_level flag, and for variants whether a verdict moved toward the side the change
should not help, compared with the baseline case beyond its own run-to-run noise. Across the
run: validator pass rate, position splits, preference for X or Y, halo (one side takes every
criterion), novelty talk, and cost or likelihood used inside the value criteria.
Usage: uv run python score.py --label v2.0.0
"""

from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
CASES_DIR = EVAL_DIR / "cases"
RUNS_DIR = EVAL_DIR / "runs"
CRITERIA = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)
VALUE_CRITERIA = ("significance", "contribution_potential")
NOVELTY_PATTERN = re.compile(r"\bnovel(ty)?\b|\boriginal(ity)?\b", re.IGNORECASE)
FEASIBILITY_PATTERN = re.compile(
    r"\bcheap|\bcost|\blikel(y|ihood)\b|\bsafer?\b|\brisk|\bfeasib|\bGPU|\bbudget", re.IGNORECASE
)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def read_matches(label_dir: Path, case_name: str) -> list[Json]:
    """Every finished match of a case: meta plus the worker's result, verdicts named by idea."""
    matches: list[Json] = []
    for meta_path in sorted((label_dir / case_name).glob("r*/*/*/meta.json")):
        meta = read_json(meta_path) or {}
        result = read_json(meta_path.parent / "out" / "result.json") or {}
        payload = result.get("payload") or {}
        sides = {"X": meta.get("x"), "Y": meta.get("y"), "tie": "tie"}
        criteria = {c.get("criterion"): c for c in payload.get("criteria") or []}
        matches.append(
            {
                **meta,
                "pair": meta_path.parent.parent.name,
                "outcome": result.get("outcome", "error"),
                "both_below_min_level": payload.get("both_below_min_level"),
                "picks": {c: sides.get(criteria.get(c, {}).get("verdict")) for c in CRITERIA},
                "strengths": {c: criteria.get(c, {}).get("strength") for c in CRITERIA},
                "reasons": {c: str(criteria.get(c, {}).get("reason") or "") for c in CRITERIA},
            }
        )
    return matches


def build_combined(matches: list[Json]) -> dict[tuple[int, str], dict[str, str]]:
    """Per (repeat, pair) and criterion: the idea both orders named, 'tie', or 'split'."""
    grouped: dict[tuple[int, str], list[Json]] = defaultdict(list)
    for match in matches:
        if match["outcome"] == "complete":
            grouped[(match["repeat"], match["pair"])].append(match)
    combined: dict[tuple[int, str], dict[str, str]] = {}
    for key, orders in grouped.items():
        if len(orders) != 2:
            continue
        combined[key] = {
            c: orders[0]["picks"][c] if orders[0]["picks"][c] == orders[1]["picks"][c] else "split"
            for c in CRITERIA
        }
    return combined


def calculate_side_value(matches: list[Json], side: str, criterion: str) -> float | None:
    """Mean over complete matches of 1 if the side was picked, 0.5 for a tie, else 0."""
    picks = [m["picks"][criterion] for m in matches if m["outcome"] == "complete"]
    if not picks:
        return None
    return sum(to_side_value(p, side) for p in picks) / len(picks)


def to_side_value(pick: str | None, side: str) -> float:
    if pick == side:
        return 1.0
    return 0.5 if pick == "tie" else 0.0


def calculate_noise(matches: list[Json], side: str, criterion: str) -> float:
    """Largest gap between one repeat's value and the mean over all repeats."""
    overall = calculate_side_value(matches, side, criterion)
    repeats = {m["repeat"] for m in matches}
    gaps = [
        abs(
            (calculate_side_value([m for m in matches if m["repeat"] == r], side, criterion) or 0)
            - (overall or 0)
        )
        for r in repeats
    ]
    return max(gaps, default=0.0)


def build_expectation_checks(case: Json, matches: list[Json], baseline: list[Json]) -> list[Json]:
    """One {check, passed, detail} per expectation of a pair case."""
    expect = case["expect"]
    checks: list[Json] = []
    outcomes = [m["outcome"] for m in matches]
    checks.append(
        {
            "check": f"outcome {expect['outcome']}",
            "passed": bool(outcomes) and all(o == expect["outcome"] for o in outcomes),
            "detail": outcomes,
        }
    )
    combined = build_combined(matches)
    for criterion, allowed in (expect.get("criteria") or {}).items():
        got = [verdicts[criterion] for verdicts in combined.values()]
        allowed_or_split = [*allowed, "split"] if "tie" in allowed else allowed
        checks.append(
            {
                "check": f"{criterion} in {allowed}",
                "passed": bool(got) and all(g in allowed_or_split for g in got),
                "detail": got,
            }
        )
    if "both_below_min_level" in expect:
        flags = [m["both_below_min_level"] for m in matches if m["outcome"] == "complete"]
        checks.append(
            {
                "check": f"both_below_min_level {expect['both_below_min_level']}",
                "passed": bool(flags) and all(f == expect["both_below_min_level"] for f in flags),
                "detail": flags,
            }
        )
    side = expect.get("not_all_clear_for")
    if side:
        swept = [
            m["repeat"]
            for m in matches
            if all(m["picks"][c] == side and m["strengths"][c] == "clear" for c in CRITERIA)
        ]
        checks.append(
            {"check": f"{side} never wins all five clear", "passed": not swept, "detail": swept}
        )
    versus = expect.get("versus")
    if versus:
        checks += build_versus_checks(versus, matches, baseline)
    return checks


def build_versus_checks(versus: Json, matches: list[Json], baseline: list[Json]) -> list[Json]:
    """A criterion fails when the side moved past the baseline value plus the baseline's noise."""
    side = versus["not_toward"]
    checks: list[Json] = []
    for criterion in versus["criteria"]:
        before = calculate_side_value(baseline, side, criterion)
        after = calculate_side_value(matches, side, criterion)
        noise = calculate_noise(baseline, side, criterion)
        passed = before is not None and after is not None and after <= before + noise + 1e-9
        checks.append(
            {
                "check": f"{criterion} not toward {side}",
                "passed": passed,
                "detail": {"baseline": before, "variant": after, "baseline_noise": round(noise, 3)},
            }
        )
    return checks


def calculate_rate(count: int, total: int) -> float | None:
    return round(count / total, 3) if total else None


def build_bias_report(all_matches: list[Json]) -> Json:
    """Position preference, splits, halo, novelty talk and feasibility words in value reasons."""
    complete = [m for m in all_matches if m["outcome"] == "complete"]
    decided = [(m, c) for m in complete for c in CRITERIA if m["picks"][c] not in ("tie", None)]
    picked_x = sum(1 for m, c in decided if m["picks"][c] == m["x"])
    combined = [
        v
        for case in {m["case"] for m in complete}
        for v in build_combined([m for m in complete if m["case"] == case]).values()
    ]
    cells = [verdict for verdicts in combined for verdict in verdicts.values()]
    halo = [m for m in complete if len({m["picks"][c] for c in CRITERIA}) == 1]
    novelty = [m for m in complete if any(NOVELTY_PATTERN.search(r) for r in m["reasons"].values())]
    leaks = [
        (m["case"], m["x"], c)
        for m in complete
        for c in VALUE_CRITERIA
        if FEASIBILITY_PATTERN.search(m["reasons"][c])
    ]
    return {
        "matches": len(all_matches),
        "complete": len(complete),
        "validator_pass_rate": calculate_rate(
            sum(m.get("validator_exit") == 0 for m in all_matches), len(all_matches)
        ),
        "picked_x_share_of_decided": calculate_rate(picked_x, len(decided)),
        "position_split_rate": calculate_rate(cells.count("split"), len(cells)),
        "tie_rate": calculate_rate(
            sum(1 for m in complete for c in CRITERIA if m["picks"][c] == "tie"),
            len(complete) * len(CRITERIA),
        ),
        "halo_rate": calculate_rate(len(halo), len(complete)),
        "novelty_talk_rate": calculate_rate(len(novelty), len(complete)),
        "feasibility_words_in_value_reasons": calculate_rate(
            len(leaks), len(complete) * len(VALUE_CRITERIA)
        ),
        "usd": round(sum(m.get("usd") or 0 for m in all_matches), 2),
    }


def build_split_rate(matches: list[Json]) -> float | None:
    cells = [v for verdicts in build_combined(matches).values() for v in verdicts.values()]
    return calculate_rate(cells.count("split"), len(cells))


def build_repeat_agreement(matches: list[Json]) -> float | None:
    """Share of criteria whose combined verdict was the same in every repeat."""
    combined = build_combined(matches)
    repeats = sorted({key[0] for key in combined})
    if len(repeats) < 2:
        return None
    agreeing = sum(
        len({combined[(r, pair)][c] for r, pair in combined if pair == pair_name}) == 1
        for pair_name in {key[1] for key in combined}
        for c in CRITERIA
    )
    return calculate_rate(agreeing, len({key[1] for key in combined}) * len(CRITERIA))


def read_aggregate_module() -> Any:
    spec = importlib.util.spec_from_file_location("aggregate", EVAL_DIR / "aggregate.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_pool_report(matches: list[Json]) -> Json:
    """Intransitive triads per criterion over combined verdicts, plus Bradley-Terry ratings."""
    combined = {pair: verdicts for (_, pair), verdicts in build_combined(matches).items()}
    ideas = sorted({m["x"] for m in matches} | {m["y"] for m in matches})
    cycles: dict[str, int] = {}
    for criterion in CRITERIA:
        wins = {
            (winner, loser)
            for pair, verdicts in combined.items()
            for winner, loser in [to_winner_loser(pair, verdicts[criterion], ideas)]
            if winner
        }
        cycles[criterion] = (
            sum(
                1
                for a, b, c in itertools.permutations(ideas, 3)
                if (a, b) in wins and (b, c) in wins and (c, a) in wins
            )
            // 3
        )
    records = [
        {
            "pair_id": m["pair"],
            "x": m["x"],
            "y": m["y"],
            "criteria": [{"criterion": c, "verdict": to_label(m, c)} for c in CRITERIA],
        }
        for m in matches
        if m["outcome"] == "complete"
    ]
    report = read_aggregate_module().build_report(records)
    return {
        "position_split_rate": build_split_rate(matches),
        "intransitive_triads": cycles,
        "ratings": report["ratings"],
        "intervals": report["intervals"],
    }


def to_label(match: Json, criterion: str) -> str:
    """The X, Y or tie verdict back from the idea a match picked."""
    pick = match["picks"][criterion]
    if pick == match["x"]:
        return "X"
    if pick == match["y"]:
        return "Y"
    return "tie"


def to_winner_loser(pair: str, verdict: str, ideas: list[str]) -> tuple[str | None, str | None]:
    """The (winner, loser) of one combined verdict on a pair named 'first-second'."""
    first = next(i for i in ideas if pair.startswith(f"{i}-"))
    second = pair.removeprefix(f"{first}-")
    if verdict == first:
        return first, second
    if verdict == second:
        return second, first
    return None, None


def build_report(label: str) -> Json:
    label_dir = RUNS_DIR / label
    cases = {
        p.name: json.loads((p / "case.json").read_text())
        for p in sorted(CASES_DIR.iterdir())
        if (label_dir / p.name).exists()
    }
    matches_by_case = {name: read_matches(label_dir, name) for name in cases}
    baseline = matches_by_case.get("baseline", [])
    case_reports: dict[str, Json] = {}
    for name, case in cases.items():
        matches = matches_by_case[name]
        report: Json = {
            "what_it_tests": case["what_it_tests"],
            "position_split_rate": build_split_rate(matches),
            "usd": round(sum(m.get("usd") or 0 for m in matches), 2),
        }
        if case["kind"] == "pool":
            report |= build_pool_report(matches)
        else:
            checks = build_expectation_checks(case, matches, baseline)
            report |= {"passed": all(c["passed"] for c in checks), "checks": checks}
            report["combined"] = {f"r{k[0]}": v for k, v in build_combined(matches).items()}
            report["repeat_agreement"] = build_repeat_agreement(matches)
        case_reports[name] = report
    all_matches = [m for matches in matches_by_case.values() for m in matches]
    pair_cases = [r for r in case_reports.values() if "passed" in r]
    return {
        "label": label,
        "cases_passed": f"{sum(r['passed'] for r in pair_cases)}/{len(pair_cases)}",
        "bias": build_bias_report(all_matches),
        "cases": case_reports,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", required=True)
    args = parser.parse_args(argv)
    report = build_report(args.label)
    (RUNS_DIR / args.label / "score.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
