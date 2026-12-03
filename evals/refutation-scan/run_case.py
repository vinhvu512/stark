"""Run refutation-scan on one idea bundle in a fresh worker folder, validate it and score it.

A case folder holds `idea_bundle.json` and `case.json` (`map`: Frontier Map path under evals/;
`target_papers` the scan should find and `expected_verdicts`). Contracts come from the frontier-scan
kv-cache case. Results go to runs/<label>/<case>/; `score.json` says whether a target was found.
Usage: python run_case.py --case seeded-head-budgets --label v1.0.0
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
SKILL_DIR = EVAL_DIR.parents[1] / "worker-kit" / "skills" / "refutation-scan"
CONTRACT_DIR = EVAL_DIR.parent / "frontier-scan" / "cases" / "kv-cache" / "inputs"
SHELL_COMMANDS = (
    "python",
    "python3",
    "grep",
    "sed",
    "head",
    "tail",
    "wc",
    "cat",
    "ls",
    "mkdir",
    "jq",
    "echo",
    "export",
)
ALLOWED_TOOLS = ",".join(
    ["Read", "Write", "Edit", "Glob", "Grep", *(f"Bash({c}:*)" for c in SHELL_COMMANDS)]
)
PROMPT = (
    "You are an ARF worker running exactly one task. There is no user: never ask questions. "
    "The skill is in the current directory: read ./SKILL.md and follow it exactly to run the "
    "refutation-scan task described in $ARF_TASK/task.json (ARF_TASK={task}). Scratch space is "
    "$ARF_SCRATCH ({scratch}). Write your result only under $ARF_OUT ({out})."
)
INPUTS = (
    ("idea_bundle.json", "idea_bundle"),
    ("contract.problem.json", "contract.problem"),
    ("contract.venue.json", "contract.venue"),
    ("frontier_map.json", "frontier_map"),
)


def build_task(case: str, max_api_requests: int) -> Json:
    return {
        "schema_version": "arf.task.v1",
        "task_id": f"eval-refutation-{case}-{int(time.time())}",
        "campaign_id": "eval",
        "task_type": "refutation-scan",
        "role": "refutation-scan",
        "goal": "Find published work that already does this idea, or document the search boundary.",
        "inputs": [{"path": f"inputs/{name}", "role": role} for name, role in INPUTS],
        "memory_views": [],
        "params": {"mode": "pre_probe"},
        "limits": {"max_turns": 300, "wall_clock_s": 5400, "max_api_requests": max_api_requests},
    }


def save_inputs(case_dir: Path, inputs: Path) -> None:
    case = json.loads((case_dir / "case.json").read_text())
    inputs.mkdir(parents=True)
    shutil.copy(case_dir / "idea_bundle.json", inputs / "idea_bundle.json")
    for name in ("contract.problem.json", "contract.venue.json"):
        shutil.copy(CONTRACT_DIR / name, inputs / name)
    shutil.copy(EVAL_DIR.parent / case["map"], inputs / "frontier_map.json")


def to_normal_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def build_score(case_dir: Path, run_dir: Path) -> Json:
    """Verdict, whether a target paper was found and whether it was named as the refutation."""
    case = json.loads((case_dir / "case.json").read_text())
    try:
        result = json.loads((run_dir / "out" / "result.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {"verdict": None, "error": "no result.json"}
    payload = result.get("payload") or {}
    candidates = payload.get("candidates") or []
    targets = case.get("target_papers") or []

    def is_target(candidate: Json) -> bool:
        title = to_normal_title(str(candidate.get("title") or ""))
        return any(
            candidate.get("openalex_id") == t["openalex_id"]
            or (t.get("arxiv_id") and candidate.get("arxiv_id") == t["arxiv_id"])
            or to_normal_title(t["title"]) == title
            for t in targets
        )

    found = [c for c in candidates if is_target(c)]
    return {
        "verdict": payload.get("verdict"),
        "rerated_level": payload.get("rerated_level"),
        "expected_verdicts": case.get("expected_verdicts"),
        "target_found": bool(found) if targets else None,
        "target_named_as_refutation": any(
            c.get("id") == payload.get("refuting_paper") for c in found
        ),
        "screened": (payload.get("search_boundary") or {}).get("titles_screened"),
        "fulltexts": (payload.get("search_boundary") or {}).get("fulltexts_read"),
    }


def save_run(args: argparse.Namespace) -> int:
    case_dir = EVAL_DIR / "cases" / args.case
    run_dir = EVAL_DIR / "runs" / args.label / args.case
    if run_dir.exists():
        raise SystemExit(f"{run_dir} exists; pick another --label or delete it")
    skill_copy = run_dir / "skill"
    shutil.copytree(SKILL_DIR, skill_copy, ignore=shutil.ignore_patterns("__pycache__"))
    save_inputs(case_dir, run_dir / "task" / "inputs")
    task = build_task(args.case, args.max_api_requests)
    (run_dir / "task" / "task.json").write_text(json.dumps(task, indent=2))
    for folder in ("out", "scratch", "bin"):
        (run_dir / folder).mkdir()
    (run_dir / "bin" / "python").symlink_to(sys.executable)
    environment = {
        **os.environ,
        "ARF_TASK": str(run_dir / "task"),
        "ARF_OUT": str(run_dir / "out"),
        "ARF_SCRATCH": str(run_dir / "scratch"),
        "LIT_MAX_REQUESTS": str(args.max_api_requests),
        "PATH": f"{run_dir / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    environment.pop("LIT_UNTIL", None)
    prompt = PROMPT.format(task=run_dir / "task", scratch=run_dir / "scratch", out=run_dir / "out")
    command = ["claude", "-p", prompt, "--output-format", "json", "--allowedTools", ALLOWED_TOOLS]
    command += ["--disallowedTools", "WebSearch,WebFetch,Task,Agent"]
    started = time.time()
    completed = subprocess.run(
        command, cwd=skill_copy, env=environment, capture_output=True, text=True, check=False
    )
    (run_dir / "harness.json").write_text(completed.stdout or "{}")
    validation = subprocess.run(
        [sys.executable, str(skill_copy / "scripts" / "validate_result.py")]
        + [str(run_dir / "out" / "result.json"), "--scratch", str(run_dir / "scratch")]
        + ["--bundle", str(run_dir / "task" / "inputs" / "idea_bundle.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    harness = json.loads(completed.stdout or "{}")
    score = {
        "case": args.case,
        "wall_s": round(time.time() - started, 1),
        "usd": harness.get("total_cost_usd"),
        "validator_exit": validation.returncode,
        "validator_errors": validation.stdout.splitlines()[:20],
        **build_score(case_dir, run_dir),
    }
    (run_dir / "score.json").write_text(json.dumps(score, indent=2))
    print(json.dumps(score))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--max-api-requests", type=int, default=150)
    return save_run(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
