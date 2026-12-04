"""Run one idea-generation case as full rounds, the way the control plane would; keep every stage.

select_operators runs once; one generate call per selected operator runs in parallel, each in its
own fresh worker folder; merge_pool pools the batches. When the merge asks for more, the next round
adds operators. With params.refute, every new pool entry then goes to refutation-scan, and a refill
round with its feedback runs until five entries survive or max_rounds is spent. Every stage is
validated with its skill's validator. Results go to runs/<label>/<case>/r<round>-<stage>[-<batch>]/.
Usage: python run_case.py --skill <skill dir> --case <case> --label <label> [--max-api-requests 20]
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
CASES_DIR = EVAL_DIR / "cases"
RUNS_DIR = EVAL_DIR / "runs"
REFUTATION_SKILL = EVAL_DIR.parents[1] / "worker-kit" / "skills" / "refutation-scan"
REFUTATION_REQUESTS = 150
SURVIVORS_NEEDED = 5
LEVELS = ("L0", "L1", "L2", "L3", "L4", "L5")
DOTENV_PATH = EVAL_DIR.parents[1] / ".env"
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
    "sort",
    "uniq",
    "cut",
    "awk",
    "echo",
    "test",
    "cp",
    "export",
)
ALLOWED_TOOLS = ",".join(
    ["Read", "Write", "Edit", "Glob", "Grep", *(f"Bash({c}:*)" for c in SHELL_COMMANDS)]
)
PROMPT = (
    "You are an ARF worker running exactly one task. There is no user: never ask questions. "
    "The skill is in the current directory: read ./SKILL.md and follow it exactly to run the "
    "{task_type} task described in $ARF_TASK/task.json (ARF_TASK={task}). Scratch space is "
    "$ARF_SCRATCH ({scratch}). Write your result only under $ARF_OUT ({out})."
)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def read_dotenv(path: Path) -> dict[str, str]:
    """KEY=value lines of the repo's git-ignored .env, such as OPENALEX_API_KEY; {} if absent."""
    if not path.is_file():
        return {}
    pairs = [line.split("=", 1) for line in path.read_text().splitlines() if "=" in line]
    return {key.strip(): value.strip() for key, value in pairs if not key.startswith("#")}


def read_skill_version(skill_dir: Path) -> str:
    found = re.search(r'version:\s*"([^"]+)"', (skill_dir / "SKILL.md").read_text())
    return found.group(1) if found else "unknown"


def build_inputs(case_dir: Path) -> list[Json]:
    """Every contract and map file of the case, with its file stem as role."""
    return [
        {"path": f"inputs/{path.name}", "role": path.stem}
        for path in sorted((case_dir / "inputs").glob("*.json"))
    ]


def build_memory_views(case_dir: Path) -> list[Json]:
    return [
        {"path": f"inputs/memory/{path.name}", "view": path.stem}
        for path in sorted((case_dir / "inputs" / "memory").glob("*.json"))
    ]


def build_task(case_dir: Path, stage_name: str, params: Json, extra: list[Json]) -> Json:
    """The task envelope an adapter would write for one stage."""
    task_type = "refutation-scan" if params.get("mode") else "idea-generation"
    return {
        "schema_version": "arf.task.v1",
        "task_id": f"eval-{case_dir.name}-{stage_name}-{int(time.time())}",
        "campaign_id": "eval",
        "task_type": task_type,
        "role": task_type,
        "goal": f"Run {task_type} {params.get('stage') or params.get('mode')}.",
        "inputs": build_inputs(case_dir) + extra,
        "memory_views": build_memory_views(case_dir),
        "params": params,
        "output_schema": {"name": "arf.result.idea-generation", "version": "1"},
        "limits": {"max_turns": 200, "wall_clock_s": 3600, "network": "literature"},
        "attempt": {"n": 1, "max": 1},
    }


def build_environment(stage_dir: Path, max_api_requests: int, as_of: str | None) -> dict[str, str]:
    environment = {**read_dotenv(DOTENV_PATH), **os.environ}
    environment.update(
        {
            "ARF_TASK": str(stage_dir / "task"),
            "ARF_OUT": str(stage_dir / "out"),
            "ARF_SCRATCH": str(stage_dir / "scratch"),
            "LIT_MAX_REQUESTS": str(max_api_requests),
            "PATH": f"{stage_dir / 'bin'}{os.pathsep}{environment.get('PATH', '')}",
        }
    )
    environment.pop("LIT_UNTIL", None)
    if as_of:
        environment["LIT_UNTIL"] = as_of
    return environment


def build_validator_command(
    stage_dir: Path, params: Json, extra_files: dict[str, Path]
) -> list[str]:
    """The skill's own validator for this stage, with the files it cross-checks."""
    inputs = stage_dir / "task" / "inputs"
    command = [sys.executable, str(stage_dir / "skill" / "scripts" / "validate_result.py")]
    if params.get("mode"):
        command += [str(stage_dir / "out" / "result.json")]
        command += ["--bundle", str(inputs / "idea_bundle.json")]
        command += ["--scratch", str(stage_dir / "scratch"), "--min-screened", "40"]
        return command + ["--min-fulltext", "3"]
    venue = read_json(inputs / "contract.venue.json") or {}
    command += [str(stage_dir / "out" / "result.json"), "--stage", params["stage"]]
    command += ["--map", str(inputs / "frontier_map.json")]
    command += ["--contract", str(inputs / "contract.problem.json")]
    if venue.get("minimum_contribution_level"):
        command += ["--min-level", venue["minimum_contribution_level"]]
    if params["stage"] == "generate":
        command += ["--k", str(params["k"])]
    feedback = [str(p) for n, p in extra_files.items() if n.startswith("refutation_result")]
    if feedback:
        command += ["--refutations", *feedback]
    if params["stage"] == "merge_pool":
        batches = [str(p) for n, p in extra_files.items() if n.startswith("idea_batch")]
        command += ["--batches", *batches]
        if params.get("survivors") is not None:
            command += ["--survivors", *params["survivors"]]
        if params.get("final_round"):
            command.append("--final-round")
    return command


def save_stage(stage_dir: Path, settings: Json, params: Json, extra_files: dict[str, Path]) -> Json:
    """Run one stage in a fresh worker folder; extra_files maps an input role to a file to stage."""
    case_dir = CASES_DIR / settings["case"]
    skill = REFUTATION_SKILL if params.get("mode") else settings["skill"]
    requests = REFUTATION_REQUESTS if params.get("mode") else settings["max_api_requests"]
    shutil.copytree(
        skill, stage_dir / "skill", ignore=shutil.ignore_patterns("__pycache__", ".lit")
    )
    shutil.copytree(case_dir / "inputs", stage_dir / "task" / "inputs")
    extra: list[Json] = []
    for name, source in extra_files.items():
        shutil.copy(source, stage_dir / "task" / "inputs" / f"{name}.json")
        extra.append({"path": f"inputs/{name}.json", "role": name.split(".")[0]})
    task = build_task(case_dir, stage_dir.name, params, extra)
    (stage_dir / "task" / "task.json").write_text(json.dumps(task, indent=2))
    for folder in ("out", "scratch", "bin"):
        (stage_dir / folder).mkdir()
    (stage_dir / "bin" / "python").symlink_to(sys.executable)
    prompt = PROMPT.format(
        task_type=task["task_type"],
        task=stage_dir / "task",
        scratch=stage_dir / "scratch",
        out=stage_dir / "out",
    )
    command = ["claude", "-p", prompt, "--output-format", "json", "--allowedTools", ALLOWED_TOOLS]
    command += ["--disallowedTools", "WebSearch,WebFetch,Task,Agent"]
    environment = build_environment(stage_dir, requests, settings["as_of"])
    started = time.time()
    try:
        completed = subprocess.run(
            command,
            cwd=stage_dir / "skill",
            env=environment,
            capture_output=True,
            text=True,
            timeout=settings["timeout"],
            check=False,
        )
        stdout, exit_code = completed.stdout, completed.returncode
    except subprocess.TimeoutExpired:
        stdout, exit_code = "", -1
    (stage_dir / "harness.json").write_text(stdout or "{}")
    validation = subprocess.run(
        build_validator_command(stage_dir, params, extra_files),
        capture_output=True,
        text=True,
        check=False,
    )
    meta = {
        "stage": params.get("stage") or "refutation",
        "params": params,
        "exit_code": exit_code,
        "wall_s": round(time.time() - started, 1),
        "usd": (read_json(stage_dir / "harness.json") or {}).get("total_cost_usd"),
        "validator_exit": validation.returncode,
        "validator_errors": validation.stdout.splitlines()[:40],
    }
    (stage_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def read_payload(stage_dir: Path) -> Json:
    result = read_json(stage_dir / "out" / "result.json") or {}
    return result.get("payload") or {} if result.get("outcome") != "blocked" else {}


def save_batches(
    run_dir: Path, settings: Json, round_no: int, *, first_batch: int, feedback: dict[str, Path]
) -> list[Path]:
    """One generate call per selected operator, in parallel; the result paths that exist."""
    selected = read_payload(run_dir / f"r{round_no}-select").get("selected") or []
    jobs: list[tuple[Path, Json]] = []
    for offset, selection in enumerate(selected):
        batch_id = f"B{first_batch + offset}"
        params = {
            "stage": "generate",
            "operator": selection.get("operator"),
            "k": selection.get("k") or 3,
            "batch_id": batch_id,
            "focus_ids": selection.get("focus_ids") or [],
        }
        jobs.append((run_dir / f"r{round_no}-generate-{batch_id}", params))
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        list(pool.map(lambda job: save_stage(job[0], settings, job[1], feedback), jobs))
    return [d / "out" / "result.json" for d, _ in jobs if (d / "out" / "result.json").is_file()]


def is_survivor(refutation: Json, min_level: str | None) -> bool:
    """DELTA_HOLDS, or DELTA_THIN still at or above the contract minimum."""
    payload = refutation.get("payload") or {}
    verdict = payload.get("verdict")
    if verdict == "DELTA_HOLDS":
        return True
    level = payload.get("rerated_level")
    if verdict != "DELTA_THIN" or level not in LEVELS:
        return False
    return min_level is None or LEVELS.index(level) >= LEVELS.index(min_level)


def find_bundle(batch_paths: list[Path], ref: str) -> Json | None:
    """The bundle behind a pool ref such as 'B2:I1'."""
    batch_id, _, idea_id = ref.partition(":")
    for path in batch_paths:
        payload = (read_json(path) or {}).get("payload") or {}
        if payload.get("batch_id") == batch_id:
            return next(
                (i for i in payload.get("ideas") or [] if i.get("idea_id") == idea_id), None
            )
    return None


def save_refutations(
    run_dir: Path, settings: Json, round_no: int, *, batch_paths: list[Path]
) -> dict[str, Json]:
    """refutation-scan on every new pool entry, in parallel; pool id -> result (pool_id added)."""
    merge = read_payload(run_dir / f"r{round_no}-merge")
    jobs: list[tuple[str, Path, dict[str, Path]]] = []
    for entry in merge.get("pool") or []:
        pool_id = str(entry.get("pool_id"))
        bundle = find_bundle(batch_paths, str(entry.get("representative")))
        if bundle is None:
            continue
        bundle_path = run_dir / "bundles" / f"{pool_id}.json"
        bundle_path.parent.mkdir(exist_ok=True)
        bundle_path.write_text(json.dumps(bundle, indent=1))
        jobs.append(
            (pool_id, run_dir / f"r{round_no}-refute-{pool_id}", {"idea_bundle": bundle_path})
        )
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        list(
            pool.map(lambda job: save_stage(job[1], settings, {"mode": "pre_probe"}, job[2]), jobs)
        )
    results: dict[str, Json] = {}
    for pool_id, stage_dir, _ in jobs:
        result = read_json(stage_dir / "out" / "result.json")
        if isinstance(result, dict):
            results[pool_id] = {**result, "pool_id": pool_id}
    return results


def is_merged(run_dir: Path, round_no: int) -> bool:
    return (run_dir / f"r{round_no}-merge" / "out" / "result.json").is_file()


def find_batch_results(run_dir: Path, round_no: int) -> list[Path]:
    """The generate results a kept round already wrote."""
    return sorted(run_dir.glob(f"r{round_no}-generate-*/out/result.json"))


def save_selection_and_batches(
    run_dir: Path,
    settings: Json,
    round_no: int,
    *,
    survivors: list[str] | None,
    feedback: dict[str, Path],
    first_batch: int,
) -> list[Path]:
    """select_operators, then its generate calls; survivors is None outside refill rounds."""
    select_params: Json = {"stage": "select_operators", "round": round_no}
    if settings["params"].get("focus_ids"):
        select_params["focus_ids"] = settings["params"]["focus_ids"]
    if survivors is not None:
        select_params.update({"survivors": survivors, "needed": SURVIVORS_NEEDED - len(survivors)})
    extra = dict(feedback)
    if round_no > 1:
        extra["idea_pool"] = run_dir / f"r{round_no - 1}-merge" / "out" / "result.json"
    save_stage(run_dir / f"r{round_no}-select", settings, select_params, extra)
    return save_batches(run_dir, settings, round_no, first_batch=first_batch, feedback=feedback)


def save_aborted_refutations(run_dir: Path) -> None:
    """Move refutation folders of a stopped run aside, so a resumed run starts them fresh."""
    for stage_dir in sorted(run_dir.glob("r*-refute-*")):
        target = run_dir / "aborted" / stage_dir.name
        target.parent.mkdir(exist_ok=True)
        stage_dir.rename(target)


def save_round_run(settings: Json) -> Json:
    """Rounds until five entries survive (or, without refutation, diversity is met).

    With settings["resume"], rounds whose merge already exists are kept and only their
    refutations run again.
    """
    run_dir = RUNS_DIR / settings["label"] / settings["case"]
    if run_dir.exists() and not settings["resume"]:
        raise SystemExit(f"{run_dir} exists; pick another --label or delete it")
    run_dir.mkdir(parents=True, exist_ok=True)
    save_aborted_refutations(run_dir)
    case_params = settings["params"]
    venue = read_json(CASES_DIR / settings["case"] / "inputs" / "contract.venue.json") or {}
    min_level = venue.get("minimum_contribution_level")
    max_rounds = int(case_params.get("max_rounds", 2))
    all_batches: list[Path] = []
    pending: list[Path] = []
    survivors: list[str] = []
    stop_reason: str | None = None
    feedback: dict[str, Path] = {}
    is_refill = False
    rounds_run = 0
    for round_no in range(1, max_rounds + 1):
        rounds_run = round_no
        is_reused = settings["resume"] and is_merged(run_dir, round_no)
        if is_reused:
            new_batches = find_batch_results(run_dir, round_no)
        else:
            new_batches = save_selection_and_batches(
                run_dir,
                settings,
                round_no,
                survivors=survivors if is_refill else None,
                feedback=feedback,
                first_batch=len(all_batches) + 1,
            )
        all_batches += new_batches
        pending += new_batches
        if not pending:
            break
        merge_params: Json = {
            "stage": "merge_pool",
            "round": round_no,
            "min_distinct": case_params.get("min_distinct", 5),
            "final_round": round_no == max_rounds,
        }
        if is_refill:
            merge_params["survivors"] = survivors
        batch_files = {f"idea_batch.{p.parent.parent.name}": p for p in pending}
        if not is_reused:
            merge_files = batch_files | feedback
            save_stage(run_dir / f"r{round_no}-merge", settings, merge_params, merge_files)
        if read_payload(run_dir / f"r{round_no}-merge").get("needs_more"):
            continue
        if not case_params.get("refute"):
            break
        refutations = save_refutations(run_dir, settings, round_no, batch_paths=pending)
        for pool_id, refutation in refutations.items():
            if is_survivor(refutation, min_level):
                survivors.append(pool_id)
                continue
            path = run_dir / "feedback" / f"{pool_id}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(refutation, indent=1))
            feedback[f"refutation_result.{pool_id}"] = path
        pending, is_refill = [], True
        if len(survivors) >= SURVIVORS_NEEDED:
            break
        if settings["stop_without_survivors"] and not survivors:
            stop_reason = "no entry survived the first refutation-scan pass"
            break
    summary = {
        "case": settings["case"],
        "label": settings["label"],
        "skill_version": read_skill_version(settings["skill"]),
        "as_of": settings["as_of"],
        "rounds": rounds_run,
        "batches": len(all_batches),
        "survivors": survivors if case_params.get("refute") else None,
        "refuted_or_thin": sorted(n.split(".", 1)[1] for n in feedback),
        "max_api_requests": settings["max_api_requests"],
        "stop_reason": stop_reason,
    }
    (run_dir / "meta.json").write_text(json.dumps(summary, indent=2))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--skill", required=True, help="skill folder to stage")
    parser.add_argument(
        "--case", required=True, choices=sorted(p.name for p in CASES_DIR.iterdir())
    )
    parser.add_argument("--label", required=True, help="run label")
    parser.add_argument("--max-api-requests", type=int, default=20, help="per generate call")
    parser.add_argument("--timeout", type=int, default=3600, help="seconds per stage")
    parser.add_argument(
        "--stop-without-survivors",
        action="store_true",
        help="stop when the first refutation-scan pass leaves no survivor",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="keep the rounds a stopped run already merged; rerun only their refutations",
    )
    args = parser.parse_args()
    case = json.loads((CASES_DIR / args.case / "case.json").read_text())
    settings = {
        "case": args.case,
        "label": args.label,
        "skill": Path(args.skill).resolve(),
        "params": case.get("params") or {},
        "as_of": case.get("as_of"),
        "max_api_requests": args.max_api_requests,
        "timeout": args.timeout,
        "stop_without_survivors": args.stop_without_survivors,
        "resume": args.resume,
    }
    print(json.dumps(save_round_run(settings)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
