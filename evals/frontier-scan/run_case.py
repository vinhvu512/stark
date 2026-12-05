"""Run one frontier-scan case with one skill version in a fresh, isolated worker folder.

Stages the skill, the case inputs and a task.json the way a harness adapter would, runs Claude Code
headless, and keeps result.json, the lit.py scratch (cache, ledger, full texts) and the harness JSON
under runs/<label>/<case>/. Every run gets an empty scratch folder, so runs never share a cache.

Usage: python run_case.py --skill <skill dir> --case <case> --label <label> [--max-api-requests N]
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

EVAL_DIR = Path(__file__).resolve().parent
CASES_DIR = EVAL_DIR / "cases"
RUNS_DIR = EVAL_DIR / "runs"
ALLOWED_TOOLS = ",".join(
    [
        "Read",
        "Write",
        "Edit",
        "Glob",
        "Grep",
        *(
            f"Bash({command}:*)"
            for command in (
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
                "sort",
                "uniq",
                "cut",
                "awk",
                "echo",
                "test",
                "cp",
            )
        ),
    ]
)
PROMPT = (
    "You are an ARF worker running exactly one task. There is no user: never ask questions. "
    "The skill is in the current directory: read ./SKILL.md and follow it exactly to run the "
    "frontier-scan task described in $ARF_TASK/task.json (ARF_TASK={task}). Scratch space is "
    "$ARF_SCRATCH ({scratch}). Write your result only under $ARF_OUT ({out})."
)


def build_task(
    case: str, *, max_api_requests: int, wall_clock_s: int, as_of: str | None
) -> dict[str, Any]:
    """The task envelope an adapter would write (synthesis §3.4, minimal fields)."""
    return {
        "schema_version": "arf.task.v1",
        "task_id": f"eval-{case}-{int(time.time())}",
        "step_id": f"eval-{case}",
        "campaign_id": "eval",
        "direction_id": None,
        "fidelity_level": None,
        "task_type": "frontier-scan",
        "role": "frontier-scan",
        "goal": "Map what the field has done on the contract's lifted problem (survey mode).",
        "inputs": [
            {"path": "inputs/contract.problem.json", "role": "contract.problem"},
            {"path": "inputs/contract.venue.json", "role": "contract.venue"},
        ],
        "memory_views": [],
        "params": {"as_of": as_of} if as_of else {},
        "output_schema": {"name": "arf.result.frontier-scan", "version": "1"},
        "limits": {
            "max_turns": 400,
            "wall_clock_s": wall_clock_s,
            "max_api_requests": max_api_requests,
            "network": "literature",
        },
        "attempt": {"n": 1, "max": 1},
    }


def read_skill_version(skill_dir: Path) -> str:
    found = re.search(r'version:\s*"([^"]+)"', (skill_dir / "SKILL.md").read_text())
    return found.group(1) if found else "unknown"


def save_worker_folder(skill_dir: Path, case: str, run_dir: Path, task: dict[str, Any]) -> Path:
    """Create skill/, task/, out/, scratch/ and bin/python under run_dir; return the skill copy."""
    if run_dir.exists():
        raise SystemExit(f"{run_dir} exists; pick another --label or delete it")
    skill_copy = run_dir / "skill"
    shutil.copytree(skill_dir, skill_copy, ignore=shutil.ignore_patterns("__pycache__", ".lit"))
    shutil.copytree(CASES_DIR / case / "inputs", run_dir / "task" / "inputs")
    (run_dir / "task" / "task.json").write_text(json.dumps(task, indent=2))
    for folder in ("out", "scratch", "bin"):
        (run_dir / folder).mkdir()
    (run_dir / "bin" / "python").symlink_to(sys.executable)
    return skill_copy


def build_environment(run_dir: Path, max_api_requests: int, as_of: str | None) -> dict[str, str]:
    environment = dict(os.environ)
    environment.update(
        {
            "ARF_TASK": str(run_dir / "task"),
            "ARF_OUT": str(run_dir / "out"),
            "ARF_SCRATCH": str(run_dir / "scratch"),
            "LIT_MAX_REQUESTS": str(max_api_requests),
            "PATH": f"{run_dir / 'bin'}{os.pathsep}{environment.get('PATH', '')}",
        }
    )
    if as_of:
        environment["LIT_UNTIL"] = as_of
    return environment


def save_run(args: argparse.Namespace) -> int:
    skill_dir = Path(args.skill).resolve()
    run_dir = RUNS_DIR / args.label / args.case
    task = build_task(
        args.case,
        max_api_requests=args.max_api_requests,
        wall_clock_s=args.timeout,
        as_of=args.as_of,
    )
    skill_copy = save_worker_folder(skill_dir, args.case, run_dir, task)
    prompt = PROMPT.format(task=run_dir / "task", scratch=run_dir / "scratch", out=run_dir / "out")
    command = [
        "claude",
        "-p",
        prompt,
        "--output-format",
        "json",
        "--allowedTools",
        ALLOWED_TOOLS,
        "--disallowedTools",
        "WebSearch,WebFetch,Task,Agent",
    ]
    if args.model:
        command += ["--model", args.model]
    started = time.time()
    try:
        completed = subprocess.run(
            command,
            cwd=skill_copy,
            env=build_environment(run_dir, args.max_api_requests, args.as_of),
            capture_output=True,
            text=True,
            timeout=args.timeout,
            check=False,
        )
        stdout, stderr, exit_code = completed.stdout, completed.stderr, completed.returncode
    except subprocess.TimeoutExpired as expired:
        stdout = expired.stdout.decode() if isinstance(expired.stdout, bytes) else ""
        stderr, exit_code = "timeout", -1
    (run_dir / "harness.json").write_text(stdout or "{}")
    (run_dir / "harness.stderr.txt").write_text(stderr or "")
    meta = {
        "case": args.case,
        "label": args.label,
        "skill_dir": str(skill_dir),
        "skill_version": read_skill_version(skill_dir),
        "model": args.model,
        "max_api_requests": args.max_api_requests,
        "as_of": args.as_of,
        "has_openalex_key": bool(os.environ.get("OPENALEX_API_KEY")),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
        "wall_s": round(time.time() - started, 1),
        "exit_code": exit_code,
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta))
    return 0 if exit_code == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skill", required=True, help="skill folder to stage")
    parser.add_argument(
        "--case", required=True, choices=sorted(p.name for p in CASES_DIR.iterdir())
    )
    parser.add_argument("--label", required=True, help="run label, e.g. before or after")
    parser.add_argument("--max-api-requests", type=int, default=400)
    parser.add_argument("--timeout", type=int, default=5400, help="seconds")
    parser.add_argument("--model", default=None)
    parser.add_argument("--as-of", help="YYYY-MM-DD: replay the scan as on that date")
    return save_run(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
