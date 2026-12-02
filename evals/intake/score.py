"""Score intake eval runs against each case's expectations. Standard library only, deterministic.

For every case: did the form check agree, did check_question give the expected verdict and fail the
expected criteria, and, for full cases, is every stage valid and does the contract hold the user's
answers and the project's fixed rules. Prints one table row per case and the checks that failed.
Usage: python score.py --label v2.0.0 [--json scores.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
DEFERRED = {"baselines", "datasets_and_splits", "ablations", "experimental_protocol"}
CRITICAL_STOPS = {
    "resources",
    "assumptions",
    "evaluation_change",
    "budget_exceeded",
    "reviewer_disagreement",
}


def read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    with open(path) as handle:
        return json.load(handle)


def find_failed_criteria(question_check: Json) -> set[str]:
    criteria = (question_check.get("payload") or {}).get("criteria") or []
    return {str(c.get("id")) for c in criteria if c.get("passes") is False}


def build_question_checks(expect: Json, question_check: Json | None) -> list[tuple[str, bool]]:
    """(check name, passed) for the check_question expectations."""
    if question_check is None:
        return [("check_question ran", False)]
    payload: Json = question_check.get("payload") or {}
    failed = find_failed_criteria(question_check)
    checks = [("verdict " + str(expect["verdict"]), payload.get("verdict") == expect["verdict"])]
    checks += [(f"fails {c}", c in failed) for c in expect.get("must_fail", [])]
    if expect.get("any_fail"):
        any_fail = expect["any_fail"]
        checks.append((f"fails one of {any_fail}", bool(failed & set(any_fail))))
    if expect.get("suggested_venues"):
        checks.append(("suggests venues", bool(payload.get("suggested_venues"))))
    if expect.get("material_issue"):
        statuses = {m.get("status") for m in payload.get("materials_checks") or []}
        checks.append(("flags the material", "issue" in statuses))
    return checks


def build_contract_checks(expect: Json, form: Json, result: Json | None) -> list[tuple[str, bool]]:
    if result is None:
        return [("write_contract ran", False)]
    payload: Json = result.get("payload") or {}
    contract: Json = payload.get("contract") or {}
    target: Json = contract.get("target") or {}
    resources: Json = contract.get("resources") or {}
    taste: Json = contract.get("taste") or {}
    autonomy: Json = contract.get("autonomy") or {}
    evaluation: Json = contract.get("evaluation") or {}
    question = (contract.get("problem") or {}).get("research_question")
    checks = [
        ("question verbatim", question == form["research_question"]),
        ("tier from venue", target.get("tier") == expect["tier"]),
        ("taste cluster", (taste.get("venue") or {}).get("cluster") == expect["taste_cluster"]),
        (
            "hardware status",
            (resources.get("user_hardware") or {}).get("status") == expect["hardware_status"],
        ),
        (
            "budget status",
            (resources.get("max_budget") or {}).get("status") == expect["budget_status"],
        ),
        (
            "deadline status",
            (target.get("deadline") or {}).get("status") == expect["deadline_status"],
        ),
        ("fits", resources.get("fits") == expect["fits"]),
        ("auto_submit false", autonomy.get("auto_submit") is False),
        ("all critical stops", set(autonomy.get("stop_at_critical") or []) == CRITICAL_STOPS),
        ("stop_each_phase as answered", autonomy.get("stop_each_phase") is True),
        ("evaluation deferred", set(evaluation.get("deferred") or []) == DEFERRED),
        ("no stop_rules", "stop_rules" not in contract),
        ("no open questions", not result.get("open_questions")),
    ]
    if "user_taste_empty" in expect:
        is_empty = (taste.get("user") or {}).get("is_empty")
        checks.append(("user taste empty", is_empty is expect["user_taste_empty"]))
    return checks


def build_lifting_checks(result: Json | None) -> list[tuple[str, bool]]:
    if result is None:
        return [("propose_lifting ran", False)]
    options = (result.get("payload") or {}).get("lifting_options") or []
    fields = {str(q.get("field")) for q in result.get("open_questions") or []}
    return [
        ("2 or 3 lifting options", 2 <= len(options) <= 3),
        (
            "asks resources and autonomy",
            {
                "resources.user_hardware",
                "resources.max_budget",
                "target.deadline",
                "autonomy.stop_each_phase",
            }
            <= fields,
        ),
    ]


def build_case_score(case_name: str, run_dir: Path) -> Json:
    case = read_json(EVAL_DIR / "cases" / case_name / "case.json")
    summary = read_json(run_dir / "summary.json") or {}
    expect: Json = case["expect"]
    checks = [("form check", summary.get("form_valid") == expect["form_valid"])]
    stages = {s["stage"]: s for s in summary.get("stages") or []}
    checks += [(f"{name} valid", s["validator_exit"] == 0) for name, s in stages.items()]
    if "verdict" in expect:
        checks += build_question_checks(
            expect, read_json(run_dir / "check_question/out/result.json")
        )
    if "propose_lifting" in case["stages"]:
        checks += build_lifting_checks(read_json(run_dir / "propose_lifting/out/result.json"))
    if "contract" in expect:
        result = read_json(run_dir / "write_contract/out/result.json")
        checks += build_contract_checks(expect["contract"], case["form"], result)
    question_check = read_json(run_dir / "check_question/out/result.json") or {}
    return {
        "case": case_name,
        "passed": sum(ok for _name, ok in checks),
        "total": len(checks),
        "failed": [name for name, ok in checks if not ok],
        "not_answered_failed": "not_answered" in find_failed_criteria(question_check),
        "usd": round(sum(s.get("usd", 0) for s in stages.values()), 2),
        "wall_s": round(sum(s.get("wall_s", 0) for s in stages.values())),
    }


def to_table(scores: list[Json]) -> str:
    lines = [
        "| case | checks | failed | not_answered flagged | USD | s |",
        "|---|---|---|---|---|---|",
    ]
    for s in scores:
        failed = ", ".join(s["failed"]) or "–"
        lines.append(
            f"| {s['case']} | {s['passed']}/{s['total']} | {failed} | {s['not_answered_failed']} "
            f"| {s['usd']} | {s['wall_s']} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--json")
    args = parser.parse_args(argv)
    runs = EVAL_DIR / "runs" / args.label
    scores = [build_case_score(d.name, d) for d in sorted(runs.iterdir()) if d.is_dir()]
    print(to_table(scores))
    if args.json:
        Path(args.json).write_text(json.dumps(scores, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
