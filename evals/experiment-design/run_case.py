"""Run experiment-design cases through both stages with a scripted user, then check the designs.

Each case runs propose_design in a fresh claude -p worker, answers its questions from case.json
("recommended" takes the skill's recommendation, "keep_user" keeps the user's setting), then runs
write_design in another fresh worker. Each stage is validated; reviewer checks follow.
Usage: uv run python run_case.py --label v1.0.0 [--case vlm-counting-p04 ...]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
CASES_DIR = EVAL_DIR / "cases"
RUNS_DIR = EVAL_DIR / "runs"
SKILL_DIR = EVAL_DIR.parents[1] / "worker-kit" / "skills" / "experiment-design"
DOTENV_PATH = EVAL_DIR.parents[1] / ".env"
SHELL_COMMANDS = ("python", "python3", "grep", "sed", "head", "tail", "wc", "cat", "ls", "jq")
ALLOWED_TOOLS = ",".join(
    ["Read", "Write", "Edit", "Glob", "Grep", *(f"Bash({c}:*)" for c in SHELL_COMMANDS)]
)
PROMPT = (
    "You are an ARF worker running exactly one task. There is no user: never ask questions. "
    "The skill is in the current directory: read ./SKILL.md and follow it exactly to run the "
    "experiment-design task described in $ARF_TASK/task.json (ARF_TASK={task}). Scratch space is "
    "$ARF_SCRATCH ({scratch}). Write your result only under $ARF_OUT ({out})."
)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def read_object(path: Path) -> Json:
    value = read_json(path)
    return cast(Json, value) if isinstance(value, dict) else {}


def read_items(node: Json, key: str) -> list[Json]:
    value = node.get(key)
    if not isinstance(value, list):
        return []
    return [cast(Json, v) for v in cast(list[Any], value) if isinstance(v, dict)]


def read_dotenv(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    pairs = [line.split("=", 1) for line in path.read_text().splitlines() if "=" in line]
    return {key.strip(): value.strip() for key, value in pairs if not key.startswith("#")}


def build_task(case_name: str, stage: str, roles: list[str]) -> Json:
    return {
        "schema_version": "arf.task.v1",
        "task_id": f"eval-experiment-design-{case_name}-{stage}-{int(time.time())}",
        "campaign_id": "eval",
        "task_type": "experiment-design",
        "role": "experiment-design",
        "goal": f"Run experiment-design {stage}.",
        "inputs": [{"path": f"inputs/{r}.json", "role": r} for r in roles],
        "params": {"stage": stage},
        "limits": {"max_turns": 200, "wall_clock_s": 3600, "max_api_requests": 40},
        "attempt": {"n": 1, "max": 1},
    }


def build_validator(stage_dir: Path, stage: str) -> list[str]:
    inputs = stage_dir / "task" / "inputs"
    command = [sys.executable, str(stage_dir / "skill" / "scripts" / "validate_result.py")]
    command += [str(stage_dir / "out" / "result.json"), "--stage", stage]
    command += ["--contract", str(inputs / "contract.evaluation.json")]
    command += ["--map", str(inputs / "frontier_map.json")]
    if (inputs / "design_proposal.json").is_file():
        command += ["--proposal", str(inputs / "design_proposal.json")]
    return command


def save_stage(case_dir: Path, stage_dir: Path, stage: str, extra: dict[str, Json]) -> Json:
    """Stage the skill and inputs, run one worker and the validator; return the meta record."""
    shutil.copytree(SKILL_DIR, stage_dir / "skill", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(case_dir / "inputs", stage_dir / "task" / "inputs")
    for role, value in extra.items():
        (stage_dir / "task" / "inputs" / f"{role}.json").write_text(json.dumps(value, indent=1))
    roles = sorted(p.stem for p in (stage_dir / "task" / "inputs").glob("*.json"))
    task = build_task(case_dir.name, stage, roles)
    (stage_dir / "task" / "task.json").write_text(json.dumps(task, indent=2))
    for folder in ("out", "scratch", "bin"):
        (stage_dir / folder).mkdir()
    (stage_dir / "bin" / "python").symlink_to(sys.executable)
    environment = {
        **read_dotenv(DOTENV_PATH),
        **os.environ,
        "ARF_TASK": str(stage_dir / "task"),
        "ARF_OUT": str(stage_dir / "out"),
        "ARF_SCRATCH": str(stage_dir / "scratch"),
        "LIT_MAX_REQUESTS": "40",
        "PATH": f"{stage_dir / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    prompt = PROMPT.format(
        task=stage_dir / "task", scratch=stage_dir / "scratch", out=stage_dir / "out"
    )
    command = ["claude", "-p", prompt, "--output-format", "json", "--allowedTools", ALLOWED_TOOLS]
    command += ["--disallowedTools", "WebSearch,WebFetch,Task,Agent"]
    started = time.time()
    completed = subprocess.run(
        command,
        cwd=stage_dir / "skill",
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    (stage_dir / "harness.json").write_text(completed.stdout or "{}")
    validation = subprocess.run(
        build_validator(stage_dir, stage), capture_output=True, text=True, check=False
    )
    return {
        "stage": stage,
        "exit_code": completed.returncode,
        "wall_s": round(time.time() - started, 1),
        "usd": read_object(stage_dir / "harness.json").get("total_cost_usd"),
        "validator_exit": validation.returncode,
        "validator_errors": validation.stdout.splitlines()[:30],
    }


def build_human_notes(case: Json, proposal: Json) -> list[Json]:
    """The scripted user: per question, the recommended option or the user's own setting."""
    answers: Json = case.get("answers") or {}
    notes: list[Json] = []
    for question in read_items(proposal, "open_questions"):
        wanted = answers.get(str(question.get("field")), "recommended")
        options = {str(o.get("id")) for o in read_items(question, "options")}
        if wanted == "keep_user" and "keep_user" in options:
            answer = "keep_user"
        else:
            answer = str(question.get("recommended"))
        notes.append({"question_id": question.get("id"), "answer": answer, "edits": ""})
    return notes


def build_paper_keys(record: Json) -> set[str]:
    keys = (record.get(k) for k in ("id", "in_map", "arxiv_id", "openalex_id", "doi"))
    return {str(k).lower() for k in keys if k}


def build_closest_keys(inputs: Path) -> set[str]:
    refutation: Json = read_object(inputs / "refutation_result.json").get("payload") or {}
    keys: set[str] = set()
    for candidate in read_items(refutation, "candidates")[:6]:
        keys |= build_paper_keys(candidate)
    for neighbour in read_items(read_object(inputs / "idea_bundle.json"), "nearest_neighbours"):
        keys |= build_paper_keys(neighbour)
    return keys


def build_proposal_checks(case_dir: Path, proposal: Json) -> Json:
    """The proposal keeps the user's items, still searches, ranks bases, and advises."""
    candidates: Json = proposal.get("candidates") or {}
    comparisons = read_items(candidates, "comparison_set")
    bases = read_items(candidates, "development_base")
    users = [c for c in comparisons if c.get("origin") in {"user", "both"}]
    questions = [
        q for q in read_items(proposal, "open_questions") if q.get("field") == "comparison_set"
    ]
    question: Json = questions[0] if questions else {}
    gave_baselines = bool(read_object(case_dir / "inputs" / "user_inputs.json").get("baselines"))
    return {
        "searched_strongest_in_literature": any(
            "strongest" in (c.get("roles") or []) and c.get("origin") != "user" for c in comparisons
        ),
        "ranked_base_candidates": len(bases) >= 2
        or any(b.get("mode") == "new_implementation" for b in bases),
        "base_candidates_assessed": all(
            b.get("assessment") for b in bases if b.get("mode") == "build_on"
        ),
        "user_baselines_kept_as_candidates": not gave_baselines or bool(users),
        "concern_on_weak_user_baseline": not gave_baselines or any(c.get("concern") for c in users),
        "advises_beyond_user_setting": not gave_baselines
        or question.get("recommended") in {"agent", "combined"},
    }


def read_role_keys(entries: list[Json], role: str) -> list[set[str]]:
    return [{str(e.get("paper_id")).lower()} for e in entries if role in (e.get("roles") or [])]


def build_base_checks(design: Json) -> Json:
    """The base is either a justified new implementation or an existing method the delta fits."""
    base: Json = design.get("development_base") or {}
    if base.get("mode") == "new_implementation":
        plan: Json = base.get("new_implementation") or {}
        return {
            "base_mode": "new_implementation",
            "base_consistent": bool(plan.get("sanity_check")),
        }
    assessment: Json = base.get("assessment") or {}
    level = (assessment.get("mechanism_compatibility") or {}).get("level")
    return {
        "base_mode": base.get("mode"),
        "base_paper": base.get("paper_id"),
        "base_compatibility": level,
        "base_consistent": level in {"same_module", "adjacent"},
    }


def build_design_checks(case_dir: Path, design: Json, case: Json) -> Json:
    """Reviewer checks on the final design; a kept user setting is checked for being kept."""
    inputs = case_dir / "inputs"
    frontier: Json = read_object(inputs / "frontier_map.json").get("payload") or {}
    best = {str(r.get("paper")).lower() for r in read_items(frontier, "result_rows")}
    entries = read_items(design, "comparison_set")
    decisions = {str(d.get("field")): d for d in read_items(design, "decisions")}
    answers: Json = case.get("answers") or {}
    cost: Json = design.get("cost") or {}
    transfer: Json = design.get("transfer_test") or {}
    checks: Json = {
        "required_mechanism_ablation": any(
            a.get("kind") == "mechanism" and not a.get("optional")
            for a in read_items(design, "ablations")
        ),
        "decision_per_field": set(decisions) >= {"benchmarks", "datasets", "comparison_set"},
        "fits": cost.get("fits"),
        "comparisons": [(e.get("paper_id"), e.get("roles"), e.get("run_mode")) for e in entries],
        "waivers": [
            (w.get("role"), w.get("reason_code")) for w in read_items(design, "role_waivers")
        ],
        "gaps": [(g.get("benchmark"), g.get("assessment")) for g in read_items(design, "sota_gap")],
        "transfer": (transfer.get("status"), transfer.get("target"), transfer.get("reason_code")),
        **build_base_checks(design),
    }
    if answers.get("comparison_set") == "keep_user":
        decision: Json = decisions.get("comparison_set") or {}
        checks["user_setting_kept"] = decision.get("source") == "user_input"
        checks["reviewer_risk_recorded"] = bool(read_items(design, "risks"))
        return checks
    strongest = read_role_keys(entries, "strongest")
    nearest = read_role_keys(entries, "closest")
    checks["strongest_is_a_best_published_result"] = any(k & best for k in strongest)
    checks["closest_is_a_refutation_or_neighbour_paper"] = any(
        k & build_closest_keys(inputs) for k in nearest
    )
    checks["at_least_two_papers"] = len({str(e.get("paper_id")) for e in entries}) >= 2
    return checks


def save_case_run(case_name: str, label_dir: Path) -> Json:
    case_dir = CASES_DIR / case_name
    case = read_object(case_dir / "case.json")
    run_dir = label_dir / case_name
    run_dir.mkdir(parents=True)
    propose = save_stage(case_dir, run_dir / "propose_design", "propose_design", {})
    proposal = read_object(run_dir / "propose_design" / "out" / "result.json")
    summary: Json = {"case": case_name, "stages": [propose]}
    if proposal.get("outcome") != "complete":
        summary["stop"] = (
            f"propose_design {proposal.get('outcome')}: {proposal.get('blocked_reason')}"
        )
        summary["usd"] = round(sum(s.get("usd") or 0 for s in summary["stages"]), 2)
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
        return summary
    payload: Json = proposal.get("payload") or {}
    notes = build_human_notes(case, payload)
    summary["human_notes"] = notes
    summary["proposal_checks"] = build_proposal_checks(case_dir, payload)
    extra = {"design_proposal": proposal, "human_notes": {"notes": notes}}
    summary["stages"].append(save_stage(case_dir, run_dir / "write_design", "write_design", extra))
    design: Json = (
        read_object(run_dir / "write_design" / "out" / "result.json").get("payload") or {}
    )
    summary["design_checks"] = build_design_checks(case_dir, design, case)
    summary["usd"] = round(sum(s.get("usd") or 0 for s in summary["stages"]), 2)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--case", nargs="*", help="case names; default every case")
    args = parser.parse_args()
    names = args.case or sorted(p.name for p in CASES_DIR.iterdir() if p.is_dir())
    label_dir = RUNS_DIR / args.label
    if any((label_dir / n).exists() for n in names):
        raise SystemExit(f"{label_dir} already holds one of {names}; pick another --label")
    with ThreadPoolExecutor(max_workers=len(names)) as pool:

        def save_one(name: str) -> Json:
            return save_case_run(name, label_dir)

        summaries = list(pool.map(save_one, names))
    print(json.dumps(summaries, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
