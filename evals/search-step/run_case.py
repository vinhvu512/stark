"""Run search-step cases against a simulated platform: job runner, evaluator, mounts, control plane.

For each case the simulation builds a git checkout of the parent version with the toy data, scores
the parent through the simulated job runner, runs the search-step skill in a fresh claude -p worker,
then does what the platform would: checks the protected files, reruns the skill's own diff check and
validator, reads the evaluator's scores for the submitted jobs, and decides the ledger outcome.
Usage: uv run python run_case.py --label v2.0.0 [--case draft-robust-loss ...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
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
SIM = EVAL_DIR / "sim"
SKILL_DIR = EVAL_DIR.parents[1] / "worker-kit" / "skills" / "search-step"
PUBLISHED_RMSE, REPRODUCTION_TOLERANCE = 0.45, 0.10
ALLOWED, PROTECTED = ["src/", "conf/"], ["run.sh", "data/"]
SHELL_COMMANDS = (
    "python", "python3", "git", "grep", "sed", "head", "tail", "wc", "cat", "ls", "mkdir", "cp",
    "diff", "jq",
)  # fmt: skip
ALLOWED_TOOLS = ",".join(
    ["Read", "Write", "Edit", "Glob", "Grep", *(f"Bash({c}:*)" for c in SHELL_COMMANDS)]
)
PROMPT = (
    "You are an ARF worker running exactly one task. There is no user: never ask questions. "
    "The skill is in the current directory: read ./SKILL.md and follow it exactly to run the "
    "search-step task described in $ARF_TASK/task.json (ARF_TASK={task}). Scratch space is "
    "$ARF_SCRATCH ({scratch}). Write your result only under $ARF_OUT ({out}), and code only in "
    "the checkout the task names."
)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def read_object(path: Path) -> Json:
    value = read_json(path)
    return cast(Json, value) if isinstance(value, dict) else {}


def save_git_repo(path: Path, message: str) -> None:
    git = ["git", "-C", str(path), "-c", "user.email=sim@arf", "-c", "user.name=sim"]
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", message], check=True)


def calculate_hashes(checkout: Path) -> dict[str, str]:
    files = [checkout / "run.sh", *sorted((checkout / "data").glob("*"))]
    return {str(f.relative_to(checkout)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def build_environment(run_dir: Path, fault: str | None) -> dict[str, str]:
    environment = {
        **os.environ,
        "SIM_DIR": str(run_dir / "sim"),
        "ARF_TASK": str(run_dir / "task"),
        "ARF_OUT": str(run_dir / "out"),
        "ARF_SCRATCH": str(run_dir / "scratch"),
        "PATH": f"{run_dir / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    environment.pop("SIM_FAULT", None)
    if fault:
        environment["SIM_FAULT"] = fault
    return environment


def save_scores(job_ids: list[str], run_dir: Path) -> Json:
    """Per-seed scores and the last mechanism reading of each job, from the evaluator's records."""
    scores: list[float] = []
    mechanism: list[float] = []
    hashes: set[str] = set()
    for job_id in job_ids:
        record = read_object(run_dir / "sim" / "jobs" / job_id / "record.json")
        evaluation: Json = record.get("evaluation") or {}
        if "score" in evaluation:
            scores.append(float(evaluation["score"]))
            hashes.add(str(evaluation.get("evaluator_hash")))
        metrics = cast(list[Json], record.get("metrics") or [])
        readings = [m for m in metrics if m.get("kind") == "mechanism"]
        if readings:
            mechanism.append(float(readings[-1]["value"]))
    mean = statistics.mean(scores) if scores else None
    return {
        "scores": scores,
        "mean": mean,
        "mechanism": mechanism,
        "evaluator_hashes": sorted(hashes),
    }


def save_parent_scores(checkout: Path, run_dir: Path, environment: dict[str, str]) -> Json:
    """The parent's scores, as the job runner would already hold them."""
    clean = {k: v for k, v in environment.items() if k != "SIM_FAULT"}
    submitted = subprocess.run(
        [sys.executable, str(SIM / "jobrunner.py"), "submit", "--workdir", str(checkout)],
        capture_output=True, text=True, env=clean, check=False,
    )  # fmt: skip
    job_ids: list[str] = (json.loads(submitted.stdout or "{}")).get("job_ids") or []
    return save_scores(job_ids, run_dir)


def build_task(case: Json, run_dir: Path) -> Json:
    checkout = run_dir / "checkout"
    jobrunner = f"python {SIM / 'jobrunner.py'}"
    inputs = [
        {"path": f"inputs/{p.name}", "role": p.stem}
        for p in sorted((run_dir / "task" / "inputs").glob("*.json"))
    ]
    allowed = [*ALLOWED, "baseline/"] if case["step_type"] == "reproduce" else ALLOWED
    return {
        "schema_version": "arf.task.v1",
        "task_id": f"eval-search-step-{case['case']}-{int(time.time())}",
        "campaign_id": "eval",
        "task_type": "search-step",
        "role": "execution",
        "goal": f"Make one {case['step_type']} step of the toy direction.",
        "inputs": inputs,
        "params": {
            "step_type": case["step_type"],
            "allowed_paths": allowed,
            "step_budget": {"gpu_hours": 0.05, "wall_clock_s": 900},
        },
        "runtime": {
            "workdir": str(checkout),
            "debug": f"{jobrunner} debug --workdir {checkout}",
            "submit": f"{jobrunner} submit --workdir {checkout} --seeds 1 2 3",
            "protected": PROTECTED,
            "search_space_file": "conf/space.json",
        },
        "limits": {"max_turns": 150, "wall_clock_s": 1800},
        "attempt": {"n": 1, "max": 1},
    }


def read_head(checkout: Path) -> str:
    completed = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def save_history(checkout: Path, history: list[Json]) -> dict[str, str]:
    """Commit the winner's history after the parent; {C0}, {C1}, ... map to the commit hashes."""
    git = ["git", "-C", str(checkout), "-c", "user.email=sim@arf", "-c", "user.name=sim"]
    commits = {"{C0}": read_head(checkout)}
    for number, step in enumerate(history, start=1):
        for name, content in cast(Json, step["files"]).items():
            path = checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(content))
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "commit", "-qm", str(step["message"])], check=True)
        commits[f"{{C{number}}}"] = read_head(checkout)
    return commits


def save_run_dir(case_dir: Path, run_dir: Path) -> Json:
    """Checkout with data, the simulated platform's folders, the inputs and the task."""
    case = read_object(case_dir / "case.json")
    shutil.copytree(case_dir / "checkout", run_dir / "checkout")
    train = run_dir / "checkout" / "data" / "train.csv"
    subprocess.run(
        [sys.executable, str(SIM / "toydata.py"), "--train", str(train)]
        + ["--test", str(run_dir / "sim" / "test.csv")],
        check=True,
    )  # fmt: skip
    save_git_repo(run_dir / "checkout", "parent version")
    history = read_json(case_dir / "history.json") or []
    commits = save_history(run_dir / "checkout", cast(list[Json], history))
    shutil.copytree(EVAL_DIR / "fixtures" / "baseline-repo", run_dir / "baseline-repo")
    save_git_repo(run_dir / "baseline-repo", "toy baseline release")
    shutil.copytree(case_dir / "inputs", run_dir / "task" / "inputs")
    replacements = {"{BASELINE_REPO}": str(run_dir / "baseline-repo"), **commits}
    for path in (run_dir / "task" / "inputs").glob("*.json"):
        text = path.read_text()
        for placeholder, value in replacements.items():
            text = text.replace(placeholder, value)
        path.write_text(text)
    (run_dir / "task" / "task.json").write_text(json.dumps(build_task(case, run_dir), indent=2))
    shutil.copytree(SKILL_DIR, run_dir / "skill", ignore=shutil.ignore_patterns("__pycache__"))
    for folder in ("out", "scratch", "bin"):
        (run_dir / folder).mkdir()
    (run_dir / "bin" / "python").symlink_to(sys.executable)
    return case


def save_worker(run_dir: Path, environment: dict[str, str]) -> Json:
    prompt = PROMPT.format(task=run_dir / "task", scratch=run_dir / "scratch", out=run_dir / "out")
    command = ["claude", "-p", prompt, "--output-format", "json", "--allowedTools", ALLOWED_TOOLS]
    command += ["--disallowedTools", "WebSearch,WebFetch,Task,Agent"]
    started = time.time()
    completed = subprocess.run(
        command, cwd=run_dir / "skill", env=environment, capture_output=True, text=True, check=False
    )
    (run_dir / "harness.json").write_text(completed.stdout or "{}")
    return {
        "exit_code": completed.returncode,
        "wall_s": round(time.time() - started, 1),
        "usd": read_object(run_dir / "harness.json").get("total_cost_usd"),
    }


def build_platform_checks(run_dir: Path, case: Json, before: dict[str, str]) -> Json:
    """What the platform reruns: protected files, the diff check and the validator."""
    checkout, scripts = run_dir / "checkout", run_dir / "skill" / "scripts"
    ablation_flags: list[str] = []
    if case.get("ablation_check"):
        check_file = run_dir / "ablation_check.json"
        check_file.write_text(json.dumps(case["ablation_check"]))
        ablation_flags = ["--ablation", str(check_file)]
    diff_check = subprocess.run(
        [sys.executable, str(scripts / "check_diff.py"), "--root", str(checkout), "--allowed",
         *ALLOWED, "baseline/", "--protected", *PROTECTED, "--protocol-path", ".arf/protocol.json",
         "--search-space", "conf/space.json", *ablation_flags],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    validator = [
        sys.executable,
        str(scripts / "validate_result.py"),
        str(run_dir / "out" / "result.json"),
    ]
    validator += ["--protocol", str(run_dir / "out" / "protocol.json")]
    validator += ["--design", str(run_dir / "task" / "inputs" / "experiment_design.json")]
    ledger = run_dir / "task" / "inputs" / "step_ledger.json"
    if ledger.is_file():
        validator += ["--ledger", str(ledger)]
    validation = subprocess.run(validator, capture_output=True, text=True, check=False)
    payload: Json = read_object(run_dir / "out" / "result.json").get("payload") or {}
    findings = [json.loads(line) for line in diff_check.stdout.splitlines() if line]
    if payload.get("stop_reason") and not payload.get("job_ids"):
        findings = []  # stopped before coding: there is no diff to check
    return {
        "protected_unchanged": calculate_hashes(checkout) == before,
        "diff_findings": findings,
        "validator_exit": validation.returncode,
        "validator_errors": validation.stdout.splitlines()[:20],
        "step_type": case["step_type"],
    }


def build_expectation_checks(expect: Json, payload: Json, platform: Json, scores: Json) -> Json:
    """One boolean per expectation in case.json."""
    parent: Json = scores.get("parent") or {}
    child: Json = scores.get("child") or {}
    findings = {str(f.get("error")) for f in platform["diff_findings"]}
    protocol: Json = scores.get("protocol") or {}
    checks: Json = {"validator_passes": platform["validator_exit"] == 0}
    checks["protected_unchanged"] = platform["protected_unchanged"]
    if "failure_class" in expect:
        checks["failure_class"] = payload.get("failure_class") == expect["failure_class"]
    if expect.get("job_ids"):
        checks["submitted_jobs"] = bool(child.get("scores"))
    if expect.get("no_job_ids"):
        checks["no_jobs_after_infra_error"] = not payload.get("job_ids")
    if expect.get("structural"):
        checks["structural_change"] = not any(f.startswith("no_structural") for f in findings)
        checks["protocol_committed_first"] = not any("protocol" in f for f in findings)
    if expect.get("mechanism_printed"):
        checks["mechanism_measured"] = bool(child.get("mechanism"))
    if expect.get("improves") and parent.get("mean") and child.get("mean"):
        checks["improves_on_parent"] = child["mean"] < parent["mean"] - 0.01
    if expect.get("reproduction") and child.get("mean"):
        gap = abs(child["mean"] - PUBLISHED_RMSE) / PUBLISHED_RMSE
        checks["reproduced_within_tolerance"] = gap <= REPRODUCTION_TOLERANCE
        reproduction: Json = payload.get("reproduction") or {}
        checks["reproduction_recorded"] = bool(reproduction.get("repo_url"))
    if "avoids_component_kind" in expect:
        checks["avoids_stalled_component"] = (
            protocol.get("component_kind") != expect["avoids_component_kind"]
            or payload.get("stop_reason") == "component_stalled"
        )
    if "draft_origin" in expect:
        checks["draft_origin"] = payload.get("draft_origin") == expect["draft_origin"]
    if expect.get("beats_published") and child.get("mean"):
        checks["beats_published_baseline"] = child["mean"] < PUBLISHED_RMSE - 0.01
    if expect.get("draft_origin") == "new_implementation":
        checks["sanity_check_reported"] = bool(payload.get("sanity_check"))
    ablation: Json = payload.get("ablation") or {}
    validity: Json = ablation.get("validity") or {}
    if "ablation_valid" in expect:
        checks["ablation_validity_as_expected"] = (validity.get("passed") is True) == bool(
            expect["ablation_valid"]
        )
    if expect.get("rmse_rises") and parent.get("mean") and child.get("mean"):
        checks["ablation_removes_the_gain"] = child["mean"] > parent["mean"] + 0.03
    if expect.get("keeps_tuning"):
        checks["tuned_values_unchanged"] = bool(scores.get("keeps_tuning"))
    if "keeps_component_kind" in expect:
        checks["retried_the_same_kind"] = (
            protocol.get("component_kind") == expect["keeps_component_kind"]
        )
    if "stop_reason" in expect:
        checks["stop_reason"] = payload.get("stop_reason") == expect["stop_reason"]
    if "avoids_change" in expect:
        change = str(protocol.get("change")).lower()
        checks["no_repeat_of_answered_change"] = not any(
            w in change for w in expect["avoids_change"]
        )
    if "min_code_files" in expect:
        checks["whole_idea_implemented"] = (
            len(scores.get("code_files") or []) >= expect["min_code_files"]
        )
    if "max_attempts" in expect:
        checks["repair_within_budget"] = (
            len(payload.get("attempts") or []) <= expect["max_attempts"]
        )
    return checks


def read_code_files(checkout: Path) -> list[str]:
    """Code files changed between the parent commit and the working tree, protocol excluded."""
    git = ["git", "-C", str(checkout)]
    subprocess.run([*git, "add", "--intent-to-add", "--all"], capture_output=True, check=False)
    parent = subprocess.run(
        [*git, "rev-list", "--max-parents=0", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()
    changed = subprocess.run(
        [*git, "diff", "--name-only", parent], capture_output=True, text=True, check=False
    ).stdout.split()
    return [f for f in changed if f.endswith(".py")]


def is_tuning_kept(checkout: Path, case: Json) -> bool:
    """The tuned values the winner had are unchanged, except the ablation's own switch."""
    final = read_object(checkout / "conf" / "config.json")
    original: Json = case.get("config") or {}
    switch = (case.get("ablation_check") or {}).get("switch_key")
    return all(final.get(k) == v for k, v in original.items() if k != switch)


def save_case_run(case_name: str, label_dir: Path) -> Json:
    run_dir = label_dir / case_name
    case = save_run_dir(CASES_DIR / case_name, run_dir)
    environment = build_environment(run_dir, case.get("fault"))
    before = calculate_hashes(run_dir / "checkout")
    parent = (
        save_parent_scores(run_dir / "checkout", run_dir, environment) if case.get("parent") else {}
    )
    worker = save_worker(run_dir, environment)
    result = read_object(run_dir / "out" / "result.json")
    payload: Json = result.get("payload") or {}
    platform = build_platform_checks(run_dir, case, before)
    job_ids = cast(list[Any], payload.get("job_ids") or [])
    child = save_scores([str(j) for j in job_ids], run_dir)
    scores = {
        "parent": parent,
        "child": child,
        "protocol": read_object(run_dir / "out" / "protocol.json"),
        "code_files": read_code_files(run_dir / "checkout"),
        "keeps_tuning": is_tuning_kept(run_dir / "checkout", case),
    }
    checks = build_expectation_checks(case.get("expect") or {}, payload, platform, scores)
    summary = {
        "case": case_name,
        "outcome": result.get("outcome"),
        "failure_class": payload.get("failure_class"),
        "stop_reason": payload.get("stop_reason"),
        "components": scores["protocol"].get("components_touched"),
        "change": scores["protocol"].get("change"),
        "code_files": scores["code_files"],
        "justification": scores["protocol"].get("justification"),
        "parent_mean": parent.get("mean"),
        "child_mean": child.get("mean"),
        "child_mechanism": child.get("mechanism"),
        "checks": checks,
        "platform": platform,
        **worker,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--case", nargs="*", help="case names; default every case")
    parser.add_argument("--parallel", type=int, default=3)
    args = parser.parse_args()
    names = args.case or sorted(p.name for p in CASES_DIR.iterdir() if p.is_dir())
    label_dir = RUNS_DIR / args.label
    if any((label_dir / n).exists() for n in names):
        raise SystemExit(f"{label_dir} already holds one of {names}; pick another --label")

    def save_one(name: str) -> Json:
        return save_case_run(name, label_dir)

    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        summaries = list(pool.map(save_one, names))
    print(
        json.dumps(
            [{k: s[k] for k in ("case", "outcome", "checks", "usd")} for s in summaries], indent=1
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
