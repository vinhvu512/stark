"""Run one intake eval case through its stages, as the control plane would, and save every result.

Stage 0 runs scripts/check_input.py on the case's form. Each worker stage (check_question,
propose_lifting, write_contract) runs the skill in a fresh folder with `claude -p` and validates the
result. Between stages a scripted user answers: the taste answers and the resource answers come from
case.json; the lifting choice is the option the skill recommended. Results go to
runs/<label>/<case>/. A stage stops the case when its result is invalid or not accepted.
Usage: python run_case.py --case q-good-kv --label v2.0.0
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
SKILL_DIR = EVAL_DIR.parents[1] / "worker-kit" / "skills" / "intake"
SHELL_COMMANDS = ("python", "python3", "grep", "sed", "head", "tail", "wc", "cat", "ls", "mkdir")
ALLOWED_TOOLS = ",".join(
    ["Read", "Write", "Edit", "Glob", "Grep", *(f"Bash({c}:*)" for c in SHELL_COMMANDS)]
)
PROMPT = (
    "You are an ARF worker running exactly one task. There is no user: never ask questions. "
    "The skill is in the current directory: read ./SKILL.md and follow it exactly to run the "
    "intake task described in $ARF_TASK/task.json (ARF_TASK={task}). Scratch space is "
    "$ARF_SCRATCH ({scratch}). Write your result only under $ARF_OUT ({out})."
)
STAGE_INPUTS = {
    "check_question": ("intake_form", "venue_record"),
    "propose_lifting": (
        "intake_form",
        "venue_record",
        "user_profile",
        "defaults",
        "user_taste",
        "question_check",
    ),
    "write_contract": (
        "intake_form",
        "venue_record",
        "user_profile",
        "defaults",
        "user_taste",
        "question_check",
        "lifting_proposal",
        "human_notes",
    ),
}
TODAY = datetime.date(2026, 12, 2)
DOTENV_PATH = EVAL_DIR.parents[1] / ".env"


def read_dotenv(path: Path) -> dict[str, str]:
    """KEY=value lines of the repo's git-ignored .env, such as OPENALEX_API_KEY; {} if absent."""
    if not path.is_file():
        return {}
    pairs = [line.split("=", 1) for line in path.read_text().splitlines() if "=" in line]
    return {key.strip(): value.strip() for key, value in pairs if not key.startswith("#")}


def read_json(path: Path) -> Any:
    with open(path) as handle:
        return json.load(handle)


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def build_check_input_report(skill: Path, path: Path, kind: str) -> Json:
    """Stage 0 or the taste check, run as the control plane would."""
    command = [sys.executable, str(skill / "scripts" / "check_input.py"), str(path)]
    command += ["--kind", kind, "--today", TODAY.isoformat()]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    return json.loads(completed.stdout)


def build_human_notes(case: Json, proposal: Json) -> list[Json]:
    """The scripted user: picks the recommended option, answers resources from case.json."""
    answers: Json = case.get("answers") or {}
    recommended = (proposal.get("payload") or {}).get("recommended")
    notes: list[Json] = []
    for question in proposal.get("open_questions") or []:
        field = str(question.get("field"))
        if field == "lifting_choice":
            answer: Any = recommended
        elif field in answers:
            answer = answers[field]
        else:
            answer = question.get("default_if_unanswered")
        notes.append({"question_id": question.get("id"), "answer": answer, "edits": ""})
    return notes


def build_task(case_name: str, stage: str, roles: tuple[str, ...]) -> Json:
    return {
        "schema_version": "arf.task.v1",
        "task_id": f"eval-intake-{case_name}-{stage}-{int(time.time())}",
        "campaign_id": "eval",
        "task_type": "intake",
        "role": "intake",
        "goal": f"Run intake stage {stage}.",
        "inputs": [{"path": f"inputs/{role}.json", "role": role} for role in roles],
        "memory_views": [],
        "params": {"stage": stage, "lifting_round": 1},
        "output_schema": {"name": "arf.result.intake", "version": "2"},
        "limits": {"max_turns": 200, "wall_clock_s": 3600, "max_api_requests": 30},
    }


def read_cost(harness_path: Path) -> float:
    try:
        return float(read_json(harness_path).get("total_cost_usd") or 0)
    except (OSError, ValueError, AttributeError):
        return 0.0


def save_stage(stage_dir: Path, stage: str, inputs: Json, case_name: str) -> Json:
    """Run one worker stage in a fresh folder; return its meta record."""
    roles = STAGE_INPUTS[stage]
    skill_copy = stage_dir / "skill"
    shutil.copytree(SKILL_DIR, skill_copy, ignore=shutil.ignore_patterns("__pycache__"))
    for role in roles:
        save_json(stage_dir / "task" / "inputs" / f"{role}.json", inputs[role])
    save_json(stage_dir / "task" / "task.json", build_task(case_name, stage, roles))
    for folder in ("out", "scratch", "bin"):
        (stage_dir / folder).mkdir(exist_ok=True)
    (stage_dir / "bin" / "python").symlink_to(sys.executable)
    environment = {
        **read_dotenv(DOTENV_PATH),
        **os.environ,
        "ARF_TASK": str(stage_dir / "task"),
        "ARF_OUT": str(stage_dir / "out"),
        "ARF_SCRATCH": str(stage_dir / "scratch"),
        "LIT_MAX_REQUESTS": "30",
        "PATH": f"{stage_dir / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    prompt = PROMPT.format(
        task=stage_dir / "task", scratch=stage_dir / "scratch", out=stage_dir / "out"
    )
    command = ["claude", "-p", prompt, "--output-format", "json", "--allowedTools", ALLOWED_TOOLS]
    command += ["--disallowedTools", "WebSearch,WebFetch,Task,Agent"]
    started = time.time()
    completed = subprocess.run(
        command, cwd=skill_copy, env=environment, capture_output=True, text=True, check=False
    )
    (stage_dir / "harness.json").write_text(completed.stdout or "{}")
    validator = [sys.executable, str(skill_copy / "scripts" / "validate_result.py")]
    validator += [str(stage_dir / "out" / "result.json"), "--stage", stage]
    if stage == "write_contract":
        validator += ["--form", str(stage_dir / "task" / "inputs" / "intake_form.json")]
        validator += ["--venue-record", str(stage_dir / "task" / "inputs" / "venue_record.json")]
    validation = subprocess.run(validator, capture_output=True, text=True, check=False)
    meta = {
        "stage": stage,
        "exit_code": completed.returncode,
        "wall_s": round(time.time() - started, 1),
        "usd": read_cost(stage_dir / "harness.json"),
        "validator_exit": validation.returncode,
        "validator_errors": validation.stdout.splitlines(),
    }
    save_json(stage_dir / "meta.json", meta)
    return meta


def read_result(stage_dir: Path) -> Json | None:
    path = stage_dir / "out" / "result.json"
    return read_json(path) if path.is_file() else None


def is_stage_passed(stage: str, meta: Json, result: Json | None) -> bool:
    if meta["validator_exit"] != 0 or result is None or result.get("outcome") == "blocked":
        return False
    if stage == "check_question":
        return (result.get("payload") or {}).get("verdict") == "accepted"
    return True


def save_case_run(case_name: str, label: str) -> Json:
    case = read_json(EVAL_DIR / "cases" / case_name / "case.json")
    run_dir = EVAL_DIR / "runs" / label / case_name
    if run_dir.exists():
        raise SystemExit(f"{run_dir} exists; pick another --label or delete it")
    save_json(run_dir / "form" / "intake_form.json", case["form"])
    form_report = build_check_input_report(SKILL_DIR, run_dir / "form" / "intake_form.json", "form")
    save_json(run_dir / "form" / "report.json", form_report)
    summary: Json = {"case": case_name, "form_valid": form_report["is_valid"], "stages": []}
    if not form_report["is_valid"]:
        save_json(run_dir / "summary.json", summary)
        return summary
    save_json(run_dir / "taste" / "user_taste.json", case.get("taste") or {})
    taste_report = build_check_input_report(
        SKILL_DIR, run_dir / "taste" / "user_taste.json", "taste"
    )
    inputs: Json = {
        "intake_form": case["form"],
        "venue_record": form_report["venue"],
        "user_profile": read_json(EVAL_DIR / "shared" / "user_profile.json"),
        "defaults": read_json(EVAL_DIR / "shared" / "defaults.json"),
        "user_taste": case.get("taste") or {},
    }
    summary["taste_valid"] = taste_report["is_valid"]
    for stage in case["stages"]:
        stage_dir = run_dir / stage
        meta = save_stage(stage_dir, stage, inputs, case_name)
        result = read_result(stage_dir)
        summary["stages"].append(meta)
        if not is_stage_passed(stage, meta, result):
            break
        if stage == "check_question":
            inputs["question_check"] = result
        if stage == "propose_lifting" and result is not None:
            inputs["lifting_proposal"] = result
            inputs["human_notes"] = build_human_notes(case, result)
    save_json(run_dir / "summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--case", required=True)
    parser.add_argument("--label", required=True)
    args = parser.parse_args(argv)
    print(json.dumps(save_case_run(args.case, args.label)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
