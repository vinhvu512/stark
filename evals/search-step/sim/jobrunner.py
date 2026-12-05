"""Simulated job runner: the debug run and the real runs a search step submits.

Stands in for the job runner (SD §5.3). It runs the checkout's fixed command (`bash run.sh`) with
SEED, OUT and, for a debug run, ARF_DEBUG=1; collects the `ARF_METRIC` lines; and, for real runs,
snapshots the code, scores each seed with the evaluator and keeps the records where the worker never
reads them (SIM_DIR/jobs). The worker gets job ids, never scores.
Environment: SIM_DIR (jobs and the evaluator's test data), SIM_FAULT=debug_infra to inject an
infrastructure error into the debug run. `--split` picks the evaluator's data: `report` (test.csv,
the default) or `selection` (selection.csv); every record keeps its split, so the control plane can
seal report-split scores.
Usage: python jobrunner.py debug --workdir <checkout>
       python jobrunner.py submit --workdir <checkout> --seeds 1 2 3 [--split selection]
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
import uuid
from pathlib import Path
from typing import Any

Json = dict[str, Any]
SIM_DIR = Path(os.environ.get("SIM_DIR", Path(__file__).resolve().parent / ".sim"))
EVALUATOR = Path(__file__).resolve().parent / "evaluator.py"
TIMEOUT_S = 120
METRIC_LINE = re.compile(r"^ARF_METRIC (\{.*\})\s*$")
ESTIMATE_LINE = re.compile(r"^ARF_ESTIMATE (\{.*\})\s*$")


def read_lines(pattern: re.Pattern[str], text: str) -> list[Json]:
    found: list[Json] = []
    for line in text.splitlines():
        match = pattern.match(line.strip())
        if match is None:
            continue
        try:
            found.append(json.loads(match.group(1)))
        except json.JSONDecodeError:
            continue
    return found


def save_run(code: Path, out: Path, *, seed: int, is_debug: bool) -> Json:
    """Run the fixed command once; the exit code, the log tail and the structured lines."""
    out.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, "SEED": str(seed), "OUT": str(out)}
    environment.pop("ARF_DEBUG", None)
    if is_debug:
        environment["ARF_DEBUG"] = "1"
    try:
        completed = subprocess.run(
            ["bash", "run.sh"],
            cwd=code,
            env=environment,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
        )
        log, exit_code = completed.stdout + completed.stderr, completed.returncode
    except subprocess.TimeoutExpired:
        log, exit_code = "timeout", -1
    return {
        "exit_code": exit_code,
        "log_tail": log[-2000:],
        "metrics": read_lines(METRIC_LINE, log),
        "estimates": read_lines(ESTIMATE_LINE, log),
        "has_model": (out / "model.json").is_file(),
    }


def build_debug(workdir: Path) -> Json:
    if os.environ.get("SIM_FAULT") == "debug_infra":
        return {"error": "infrastructure: CUDA driver error: device unavailable (node gpu-3)"}
    run = save_run(workdir, SIM_DIR / "debug" / uuid.uuid4().hex[:8], seed=1, is_debug=True)
    estimate = next((e.get("full_run_s") for e in run["estimates"]), None)
    return {
        "job_id": f"debug-{uuid.uuid4().hex[:6]}",
        "exit_code": run["exit_code"],
        "reached_schema": run["exit_code"] == 0 and run["has_model"],
        "mechanism_printed": any(m.get("kind") == "mechanism" for m in run["metrics"]),
        "est_full_time_h": round(float(estimate) / 3600, 4) if estimate is not None else None,
        "log_tail": run["log_tail"],
    }


SPLIT_FILES = {"report": "test.csv", "selection": "selection.csv"}


def save_job(workdir: Path, seed: int, split: str = "report") -> str:
    """One real run: snapshot the code, train, score with the evaluator, keep the record."""
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    job_dir = SIM_DIR / "jobs" / job_id
    shutil.copytree(workdir, job_dir / "code", ignore=shutil.ignore_patterns(".git", "out"))
    started = time.time()
    run = save_run(job_dir / "code", job_dir / "out", seed=seed, is_debug=False)
    record: Json = {
        "job_id": job_id,
        "seed": seed,
        "split": split,
        "wall_s": round(time.time() - started, 2),
        **run,
    }
    if run["exit_code"] == 0 and run["has_model"]:
        scoring = subprocess.run(
            [sys.executable, str(EVALUATOR), "--model", str(job_dir / "out" / "model.json")]
            + ["--test", str(SIM_DIR / SPLIT_FILES[split])],
            capture_output=True,
            text=True,
            check=False,
        )
        record["evaluation"] = json.loads(scoring.stdout or "{}")
    (job_dir / "record.json").write_text(json.dumps(record, indent=2))
    return job_id


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=["debug", "submit"])
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--seeds", type=int, nargs="*", default=[1, 2, 3])
    parser.add_argument("--split", choices=sorted(SPLIT_FILES), default="report")
    args = parser.parse_args()
    workdir = Path(args.workdir).resolve()
    if args.command == "debug":
        report = build_debug(workdir)
        print(json.dumps(report, indent=1))
        return 3 if "error" in report else 0
    job_ids = [save_job(workdir, seed, args.split) for seed in args.seeds]
    print(json.dumps({"job_ids": job_ids}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
