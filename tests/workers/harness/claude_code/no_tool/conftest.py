import json
import sys
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.task import ModelTier
from arf.schemas.tasks.validation import to_task
from arf.workers.harness.claude_code.no_tool.adapter import NoToolAdapter

from ..conftest import build_assistant_event, build_final_event

SAMPLES = resources.files("arf.schemas.tasks") / "samples"
FAKE_CLAUDE = """#!{python}
import json, os, pathlib, subprocess, sys, time
pathlib.Path({record!r}).write_text(json.dumps({{
    "argv": sys.argv[1:],
    "environment": dict(os.environ),
    "folder": os.getcwd(),
    "file_names": sorted(os.listdir()),
    "system_prompt": pathlib.Path(sys.argv[sys.argv.index("--system-prompt-file") + 1]).read_text(),
    "stdin": sys.stdin.read(),
}}))
for line in {lines!r}:
    print(line, flush=True)
{extra}
"""


class FakeClaude:
    def __init__(self, folder: Path) -> None:
        self.executable = folder / "claude"
        self.record_path = folder / "record.json"

    def save(self, *events: dict[str, Any] | str, extra: str = "") -> None:
        lines = [event if isinstance(event, str) else json.dumps(event) for event in events]
        script = FAKE_CLAUDE.format(
            python=sys.executable, record=str(self.record_path), lines=lines, extra=extra
        )
        self.executable.write_text(script)
        self.executable.chmod(0o755)

    def read_record(self) -> dict[str, Any]:
        return json.loads(self.record_path.read_text())


@pytest.fixture
def fake_claude(tmp_path: Path) -> FakeClaude:
    folder = tmp_path / "bin"
    folder.mkdir()
    fake = FakeClaude(folder)
    fake.save(build_assistant_event(), build_final_event())
    return fake


@pytest.fixture
def adapter(fake_claude: FakeClaude, skills_folder: Path) -> NoToolAdapter:
    return NoToolAdapter(
        skills_folder=skills_folder,
        models_by_tier={ModelTier.MID: "claude-sonnet-5-5"},
        executable=str(fake_claude.executable),
    )


@pytest.fixture
def build_task() -> Callable[..., Task]:
    def build(task_type: str = "tournament", **edits: Any) -> Task:
        sample = json.loads((SAMPLES / task_type / "task.json").read_text())
        for section in ("limits", "routing"):
            sample[section].update(edits.pop(section, {}))
        return to_task(json.dumps({**sample, **edits}))

    return build
