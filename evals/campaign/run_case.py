"""Run one campaign end to end: intake, frontier-scan, idea generation with refutation, tournament.

Plays the control plane between skills, reusing each skill eval's runner: intake with a scripted
user (the recommended lifting option, the resource answers in case.json), the contract views, a
fresh frontier scan of the contract, idea rounds with refutation-scan until five directions
survive, and a tournament of every survivor pair in both orders. Everything a run writes stays
under runs/<label>/<case>/; summary.json says how far the campaign got and why it stopped.
The overall score is not decided yet (tournament method.md), so the ranking uses a provisional one.
Usage: uv run python run_case.py --case <case> --label <label> [--parallel 6]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
EVALS_DIR = EVAL_DIR.parent
SKILLS_DIR = EVALS_DIR.parent / "worker-kit" / "skills"
CASES_DIR = EVAL_DIR / "cases"
RUNS_DIR = EVAL_DIR / "runs"
DOTENV_PATH = EVALS_DIR.parent / ".env"
CRITERIA = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)
OVERALL_FORMULA = "provisional: mean of the five per-criterion Bradley-Terry ratings"


def read_module(eval_name: str, file_name: str) -> Any:
    """Another eval's script as a module, under a name that cannot clash with this one."""
    path = EVALS_DIR / eval_name / f"{file_name}.py"
    spec = importlib.util.spec_from_file_location(
        f"{eval_name}_{file_name}".replace("-", "_"), path
    )
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


intake = read_module("intake", "run_case")
scan = read_module("frontier-scan", "run_case")
ideas = read_module("idea-generation", "run_case")
idea_cases = read_module("idea-generation", "build_cases")
matches_runner = read_module("tournament", "run_case")
tournament_cases = read_module("tournament", "build_cases")
aggregate = read_module("tournament", "aggregate")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def read_object(path: Path) -> Json:
    """A JSON object file, or {} when it is missing, broken or not an object."""
    value = read_json(path)
    return cast(Json, value) if isinstance(value, dict) else {}


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def save_environment() -> None:
    """The repo's .env keys for every worker this process starts; the shell's values win."""
    for key, value in ideas.read_dotenv(DOTENV_PATH).items():
        os.environ.setdefault(key, value)


# ---------------------------------------------------------------------------------------- intake


def save_intake(case: Json, run_dir: Path) -> Json:
    """The three intake stages with a scripted user; the write_contract result, or a stop reason."""
    intake_dir = run_dir / "intake"
    save_json(intake_dir / "form" / "intake_form.json", case["form"])
    form_report = intake.build_check_input_report(
        intake.SKILL_DIR, intake_dir / "form" / "intake_form.json", "form"
    )
    if not form_report["is_valid"]:
        return {"stop": "intake form refused", "stages": []}
    inputs: Json = {
        "intake_form": case["form"],
        "venue_record": form_report["venue"],
        "user_profile": read_json(intake.EVAL_DIR / "shared" / "user_profile.json"),
        "defaults": read_json(intake.EVAL_DIR / "shared" / "defaults.json"),
        "user_taste": case.get("taste") or {},
    }
    stages: list[Json] = []
    result: Json | None = None
    for stage in case["stages"]:
        meta = intake.save_stage(intake_dir / stage, stage, inputs, case["case"])
        result = intake.read_result(intake_dir / stage)
        stages.append(meta)
        if not intake.is_stage_passed(stage, meta, result):
            return {"stop": f"intake {stage} did not pass", "stages": stages, "result": result}
        if stage == "check_question":
            inputs["question_check"] = result
        if stage == "propose_lifting":
            inputs["lifting_proposal"] = result
            inputs["human_notes"] = intake.build_human_notes(case, result)
    return {"stop": None, "stages": stages, "result": result}


def build_views(contract_result: Json) -> dict[str, Json]:
    """The contract views every Explore task reads (intake references/contract.md)."""
    payload: Json = contract_result["payload"]
    contract: Json = payload["contract"]
    views: dict[str, Json] = {
        "contract.problem": {
            **contract["problem"],
            "lifting_chain": payload.get("lifting_chain") or [],
            "intake_papers": payload.get("resolved_sources") or [],
        },
        "contract.venue": {
            **contract["target"],
            "minimum_contribution_level": contract["contribution_bar"][
                "minimum_contribution_level"
            ],
        },
    }
    for block in ("resources", "taste", "evaluation"):
        if contract.get(block):
            views[f"contract.{block}"] = contract[block]
    return views


def save_views(views: dict[str, Json], inputs_dir: Path) -> None:
    for role, view in views.items():
        save_json(inputs_dir / f"{role}.json", view)


# ---------------------------------------------------------------------------------- explore


def save_scan(case_name: str, run_dir: Path, views: dict[str, Json]) -> Path | None:
    """A fresh frontier scan of the contract; the map's path, or None without a result."""
    scan.CASES_DIR = run_dir / "staging" / "frontier-scan"
    scan.RUNS_DIR = run_dir
    save_views(views, scan.CASES_DIR / case_name / "inputs")
    arguments = argparse.Namespace(
        skill=str(SKILLS_DIR / "frontier-scan"),
        case=case_name,
        label="frontier-scan",
        max_api_requests=400,
        timeout=5400,
        model=None,
        as_of=None,
    )
    scan.save_run(arguments)
    map_path = run_dir / "frontier-scan" / case_name / "out" / "result.json"
    return map_path if map_path.is_file() else None


def save_idea_rounds(case: Json, run_dir: Path, *, views: dict[str, Json], map_path: Path) -> Json:
    """Idea rounds with refutation-scan; the idea runner's summary (survivors, stop reason)."""
    ideas.CASES_DIR = run_dir / "staging" / "idea-generation"
    ideas.RUNS_DIR = run_dir
    case_dir = ideas.CASES_DIR / case["case"]
    save_views(views, case_dir / "inputs")
    idea_cases.save_case(map_path, run_dir / "contract", case_dir)
    settings = {
        "case": case["case"],
        "label": "idea-generation",
        "skill": SKILLS_DIR / "idea-generation",
        "params": case["idea_params"],
        "as_of": None,
        "max_api_requests": 20,
        "timeout": 3600,
        "stop_without_survivors": True,
        "resume": False,
    }
    return ideas.save_round_run(settings)


# ------------------------------------------------------------------------------- tournament


def find_refutation(idea_dir: Path, pool_id: str) -> Json:
    """The latest refutation-scan result of one pool entry."""
    stages = sorted(idea_dir.glob(f"r*-refute-{pool_id}"))
    return read_object(stages[-1] / "out" / "result.json")


def build_direction(bundle: Json) -> Json:
    return {k: bundle[k] for k in tournament_cases.BUNDLE_FIELDS if k in bundle}


def build_refutation(result: Json) -> Json:
    payload: Json = result.get("payload") or {}
    refutation: Json = {k: payload[k] for k in tournament_cases.REFUTATION_FIELDS if k in payload}
    refutation["candidates"] = (refutation.get("candidates") or [])[:6]
    return refutation


def save_pool_case(
    case: Json, run_dir: Path, *, views: dict[str, Json], survivors: list[str]
) -> Json:
    """A tournament pool case of every survivor, staged the way the tournament eval reads it."""
    idea_dir = run_dir / "idea-generation" / case["case"]
    matches_runner.CASES_DIR = run_dir / "staging" / "tournament"
    inputs_dir = matches_runner.CASES_DIR / case["case"] / "inputs"
    save_views(views, inputs_dir)
    for pool_id in survivors:
        bundle = read_object(idea_dir / "bundles" / f"{pool_id}.json")
        save_json(inputs_dir / f"direction_{pool_id}.json", build_direction(bundle))
        refutation = build_refutation(find_refutation(idea_dir, pool_id))
        save_json(inputs_dir / f"refutation_{pool_id}.json", refutation)
    return {
        "case": case["case"],
        "kind": "pool",
        "ideas": survivors,
        "params": case["tournament_params"],
        "repeats": 1,
    }


def read_match_records(label_dir: Path) -> list[Json]:
    """Every complete match, in aggregate.py's form: pair id, the ideas in X and Y, criteria."""
    records: list[Json] = []
    for meta_path in sorted(label_dir.glob("*/r*/*/*/meta.json")):
        meta = read_object(meta_path)
        result = read_object(meta_path.parent / "out" / "result.json")
        if result.get("outcome") != "complete":
            continue
        payload: Json = result.get("payload") or {}
        criteria: list[Json] = payload.get("criteria") or []
        pair_id = meta_path.parent.parent.name
        records.append({"pair_id": pair_id, "x": meta["x"], "y": meta["y"], "criteria": criteria})
    return records


def build_ranking(records: list[Json], survivors: list[str]) -> Json:
    """Per-criterion ratings and a selection under the provisional overall score."""
    ratings = aggregate.build_report(records)["ratings"]
    rated = [p for p in survivors if p in ratings[CRITERIA[0]]]
    overall = {p: statistics.mean(ratings[c][p] for c in CRITERIA) for p in rated}
    report = aggregate.build_report(records, overall=overall, eligible=rated)
    return {**report, "overall_formula": OVERALL_FORMULA}


def save_tournament(
    case: Json, run_dir: Path, *, views: dict[str, Json], survivors: list[str]
) -> Json:
    """Every survivor pair in both orders, then the ranking; costs and validator failures."""
    pool_case = save_pool_case(case, run_dir, views=views, survivors=survivors)
    label_dir = run_dir / "tournament"
    jobs: list[Json] = matches_runner.build_matches(pool_case, label_dir)

    def save_one(match: Json) -> Json:
        return matches_runner.save_match(pool_case, match)

    with ThreadPoolExecutor(max_workers=case.get("parallel", 6)) as pool:
        metas = list(pool.map(save_one, jobs))
    records = read_match_records(label_dir)
    ranking: Json | None = build_ranking(records, survivors) if records else None
    selection: Json = (ranking or {}).get("selection") or {}
    save_json(run_dir / "ranking.json", ranking)
    return {
        "matches": len(metas),
        "complete": len(records),
        "validator_failures": sum(1 for m in metas if m["validator_exit"] != 0),
        "usd": round(sum(m["usd"] or 0 for m in metas), 2),
        "selected": selection.get("selected"),
    }


# ---------------------------------------------------------------------------------- summary


def calculate_usd(run_dir: Path) -> float:
    """Every worker's cost under the run: intake, scan, idea rounds, refutations and matches."""
    total = 0.0
    for harness_path in run_dir.rglob("harness.json"):
        total += float(read_object(harness_path).get("total_cost_usd") or 0)
    return round(total, 2)


def save_campaign(case: Json, run_dir: Path) -> Json:
    """Every phase in order; stops at the first one that leaves nothing for the next."""
    summary: Json = {"case": case["case"], "stop": None}
    intake_summary = save_intake(case, run_dir)
    summary["intake"] = {"stages": [m["stage"] for m in intake_summary["stages"]]}
    if intake_summary["stop"]:
        return {**summary, "stop": intake_summary["stop"]}
    views = build_views(intake_summary["result"])
    save_views(views, run_dir / "contract")
    summary["contract"] = {
        "tier": views["contract.venue"].get("tier"),
        "minimum_contribution_level": views["contract.venue"]["minimum_contribution_level"],
        "lifted_problem": views["contract.problem"].get("lifted_problem"),
    }
    map_path = save_scan(case["case"], run_dir, views)
    if map_path is None:
        return {**summary, "stop": "frontier-scan returned no map"}
    idea_summary = save_idea_rounds(case, run_dir, views=views, map_path=map_path)
    survivors: list[str] = idea_summary.get("survivors") or []
    summary["ideas"] = idea_summary
    if len(survivors) < 2:
        return {**summary, "stop": f"{len(survivors)} direction(s) survived refutation-scan"}
    summary["tournament"] = save_tournament(case, run_dir, views=views, survivors=survivors)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--case", required=True, choices=sorted(p.name for p in CASES_DIR.iterdir())
    )
    parser.add_argument("--label", required=True)
    parser.add_argument("--parallel", type=int, default=6, help="tournament matches at once")
    args = parser.parse_args()
    run_dir = RUNS_DIR / args.label / args.case
    if run_dir.exists():
        raise SystemExit(f"{run_dir} exists; pick another --label or delete it")
    case = {
        **json.loads((CASES_DIR / args.case / "case.json").read_text()),
        "parallel": args.parallel,
    }
    save_environment()
    summary = save_campaign(case, run_dir)
    summary["usd"] = calculate_usd(run_dir)
    save_json(run_dir / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
