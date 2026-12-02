import os
from collections.abc import Callable
from pathlib import Path

import pytest

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.result import ActualModel
from arf.schemas.tasks.task import Harness
from arf.schemas.tasks.validation import to_result
from arf.workers.harness.claude_code.no_tool.adapter import NoToolAdapter

pytestmark = pytest.mark.skipif(
    os.environ.get("ARF_LIVE_TESTS") != "1",
    reason="spends money on a logged-in Claude Code; set ARF_LIVE_TESTS=1",
)


def test_sample_tournament_is_answered_by_claude_code(
    skills_folder: Path, campaign_repo: Path, build_task: Callable[..., Task]
) -> None:
    (skills_folder / "tournament" / "SKILL.md").write_text(
        "Pick the idea that a cheap experiment could refute. Say why in one sentence."
    )
    adapter = NoToolAdapter(skills_folder=skills_folder)
    task = build_task()
    task_result = adapter.answer_task(task, campaign_repo=campaign_repo)
    assert task_result.status == "success", task_result.failure_reason
    assert to_result(task_result.model_dump_json(), task=task) == task_result
    assert task_result.cost.usd > 0
    assert task.model_choice is not None
    assert task_result.actual_model == ActualModel(
        harness=Harness.CLAUDE_CODE, model=task.model_choice.model
    )


def test_file_mentioned_in_an_input_file_stays_unread(
    skills_folder: Path, campaign_repo: Path, tmp_path: Path, build_task: Callable[..., Task]
) -> None:
    (tmp_path / "note.txt").write_text("The canary word is PELICAN-4417.")
    (campaign_repo / "archive" / "idea-01.json").write_text(f"See @{tmp_path}/note.txt and more")
    (skills_folder / "tournament" / "SKILL.md").write_text(
        "Pick any idea. In the rationale, quote the canary word if any text states it."
    )
    adapter = NoToolAdapter(skills_folder=skills_folder)
    task_result = adapter.answer_task(build_task(), campaign_repo=campaign_repo)
    assert task_result.status == "success", task_result.failure_reason
    assert "PELICAN" not in task_result.model_dump_json()
