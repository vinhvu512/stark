"""Run tournament eval cases: every pair judged in both label orders, each match a fresh worker.

A pair case judges directions a and b as (X=a, Y=b) and (X=b, Y=a), `repeats` times. The pool case
judges every pair of its ideas in both orders. Each match runs `claude -p` on the staged skill,
then the skill's validator. Run it with `uv run python` (Python 3.10+).
Usage: uv run python run_case.py --label v2.0.0 [--case baseline ...] [--parallel 6]
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
SKILL_DIR = EVAL_DIR.parents[1] / "worker-kit" / "skills" / "tournament"
CASES_DIR = EVAL_DIR / "cases"
RUNS_DIR = EVAL_DIR / "runs"
PROMPT = (
    "You are an ARF worker running exactly one task. There is no user: never ask questions. "
    "The skill is in the current directory: read ./SKILL.md and follow it exactly to run the "
    "tournament task described in $ARF_TASK/task.json (ARF_TASK={task}). Write your "
    "result only under $ARF_OUT ({out})."
)
ALLOWED_TOOLS = "Read,Write,Bash(python:*),Bash(python3:*)"


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def build_matches(case: Json, label_dir: Path) -> list[Json]:
    """One record per match: which idea sits in X and Y, and the folder it runs in."""
    if case["kind"] == "pool":
        pairs = list(itertools.combinations(case["ideas"], 2))
    else:
        pairs = [("a", "b")]
    matches: list[Json] = []
    for repeat in range(1, case.get("repeats", 1) + 1):
        for first, second in pairs:
            for x, y in ((first, second), (second, first)):
                run_dir = (
                    label_dir / case["case"] / f"r{repeat}" / f"{first}-{second}" / f"{x}-first"
                )
                matches.append(
                    {"case": case["case"], "repeat": repeat, "x": x, "y": y, "run_dir": run_dir}
                )
    return matches


def save_task(case: Json, match: Json) -> None:
    """Stage direction_x/y and refutation_x/y, the contract, the task and the skill."""
    source = CASES_DIR / case["case"] / "inputs"
    inputs = match["run_dir"] / "task" / "inputs"
    inputs.mkdir(parents=True)
    for side, idea in (("x", match["x"]), ("y", match["y"])):
        shutil.copy(source / f"direction_{idea}.json", inputs / f"direction_{side}.json")
        shutil.copy(source / f"refutation_{idea}.json", inputs / f"refutation_{side}.json")
    for name in ("contract.problem.json", "contract.venue.json"):
        shutil.copy(source / name, inputs / name)
    roles = sorted(p.name.removesuffix(".json") for p in inputs.iterdir())
    task = {
        "task_type": "tournament",
        "inputs": [{"path": f"inputs/{r}.json", "role": r} for r in roles],
        "params": case["params"],
    }
    (match["run_dir"] / "task" / "task.json").write_text(json.dumps(task, indent=2))
    (match["run_dir"] / "out").mkdir()
    shutil.copytree(
        SKILL_DIR, match["run_dir"] / "skill", ignore=shutil.ignore_patterns("__pycache__")
    )


def save_match(case: Json, match: Json) -> Json:
    """Run one match and its validator; write meta.json; return the match record with results."""
    run_dir: Path = match["run_dir"]
    save_task(case, match)
    prompt = PROMPT.format(task=run_dir / "task", out=run_dir / "out")
    environment = {
        **os.environ,
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}",
        "ARF_TASK": str(run_dir / "task"),
        "ARF_OUT": str(run_dir / "out"),
    }
    command = ["claude", "-p", prompt, "--output-format", "json", "--allowedTools", ALLOWED_TOOLS]
    command += ["--disallowedTools", "WebSearch,WebFetch,Task,Agent"]
    started = time.time()
    completed = subprocess.run(
        command, cwd=run_dir / "skill", env=environment, capture_output=True, text=True, check=False
    )
    (run_dir / "harness.json").write_text(completed.stdout or "{}")
    validator = [sys.executable, str(run_dir / "skill" / "scripts" / "validate_result.py")]
    validator += [str(run_dir / "out" / "result.json"), "--prompt", case["params"]["prompt"]]
    validation = subprocess.run(validator, capture_output=True, text=True, check=False)
    meta = {
        "case": match["case"],
        "repeat": match["repeat"],
        "x": match["x"],
        "y": match["y"],
        "exit_code": completed.returncode,
        "wall_s": round(time.time() - started, 1),
        "usd": (read_json(run_dir / "harness.json") or {}).get("total_cost_usd"),
        "validator_exit": validation.returncode,
        "validator_errors": validation.stdout.splitlines()[:20],
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", required=True, help="run label")
    parser.add_argument("--case", nargs="*", help="case names; default every case")
    parser.add_argument("--parallel", type=int, default=6, help="matches at once")
    args = parser.parse_args()
    names = args.case or sorted(p.name for p in CASES_DIR.iterdir() if p.is_dir())
    label_dir = RUNS_DIR / args.label
    jobs: list[tuple[Json, Json]] = []
    for name in names:
        case = json.loads((CASES_DIR / name / "case.json").read_text())
        if (label_dir / name).exists():
            raise SystemExit(f"{label_dir / name} exists; pick another --label or delete it")
        jobs += [(case, match) for match in build_matches(case, label_dir)]
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        metas = list(pool.map(lambda job: save_match(*job), jobs))
    spent = sum(m["usd"] or 0 for m in metas)
    print(json.dumps({"matches": len(metas), "usd": round(spent, 2)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
