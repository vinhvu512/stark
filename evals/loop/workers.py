"""Run one ARF worker task in a fresh `claude -p` session, as the scheduler would.

Shared by the amend_design cases and the loop simulation: lays out task, out, scratch and the skill,
writes task.json from the inputs, runs the worker in the skill folder, and returns its cost.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

Json = dict[str, Any]
REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "worker-kit" / "skills"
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
    "{task_type} task described in $ARF_TASK/task.json (ARF_TASK={task}). Scratch space is "
    "$ARF_SCRATCH ({scratch}). Write your result only under $ARF_OUT ({out}){extra}."
)


def read_object(path: Path) -> Json:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return cast(Json, value) if isinstance(value, dict) else {}


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n")


def save_task(stage_dir: Path, *, task_type: str, inputs: Json, params: Json, extra: Json) -> Path:
    """Write the inputs (one JSON file per role) and task.json; return the task folder."""
    task_dir = stage_dir / "task"
    for role, value in inputs.items():
        save_json(task_dir / "inputs" / f"{role}.json", value)
    task = {
        "schema_version": "arf.task.v1",
        "task_id": f"eval-{task_type}-{stage_dir.name}-{int(time.time())}",
        "campaign_id": "eval-loop",
        "task_type": task_type,
        "inputs": [{"path": f"inputs/{role}.json", "role": role} for role in inputs],
        "params": params,
        "limits": {"max_turns": 150, "wall_clock_s": 1800},
        "attempt": {"n": 1, "max": 1},
        **extra,
    }
    save_json(task_dir / "task.json", task)
    return task_dir


def save_worker(
    stage_dir: Path, task_type: str, environment: dict[str, str], *, extra_prompt: str = ""
) -> Json:
    """Run the skill on the task in stage_dir; the harness output goes to harness.json."""
    shutil.copytree(
        SKILLS / task_type, stage_dir / "skill", ignore=shutil.ignore_patterns("__pycache__")
    )
    for folder in ("out", "scratch", "bin"):
        (stage_dir / folder).mkdir(exist_ok=True)
    python = stage_dir / "bin" / "python"
    if not python.exists():
        python.symlink_to(sys.executable)
    prompt = PROMPT.format(
        task_type=task_type,
        task=stage_dir / "task",
        scratch=stage_dir / "scratch",
        out=stage_dir / "out",
        extra=extra_prompt,
    )
    env = {
        **os.environ,
        **environment,
        "ARF_TASK": str(stage_dir / "task"),
        "ARF_OUT": str(stage_dir / "out"),
        "ARF_SCRATCH": str(stage_dir / "scratch"),
        "PATH": f"{stage_dir / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    command = ["claude", "-p", prompt, "--output-format", "json", "--allowedTools", ALLOWED_TOOLS]
    command += ["--disallowedTools", "WebSearch,WebFetch,Task,Agent"]
    started = time.time()
    completed = subprocess.run(
        command, cwd=stage_dir / "skill", env=env, capture_output=True, text=True, check=False
    )
    (stage_dir / "harness.json").write_text(completed.stdout or "{}")
    return {
        "exit_code": completed.returncode,
        "wall_s": round(time.time() - started, 1),
        "usd": read_object(stage_dir / "harness.json").get("total_cost_usd"),
    }


def read_validator(command: list[str]) -> Json:
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    return {"exit": completed.returncode, "errors": completed.stdout.splitlines()[:20]}
