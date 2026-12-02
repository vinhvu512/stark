"""What every Claude Code session gets, whatever adapter starts it."""

from collections.abc import Mapping
from pathlib import Path

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.task import HARNESS_FAMILIES, Harness

# Words in a user message that make Claude Code act, even when a file is what holds them.
FIXED_VARIABLES: Mapping[str, str] = {
    "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
    "CLAUDE_CODE_DISABLE_ULTRATHINK": "1",
}


class UnsupportedTask(ValueError):
    """This adapter cannot answer the task, whatever the model says."""


def get_model(task: Task) -> str:
    """Return the model the router chose; raise UnsupportedTask when Claude Code cannot run it."""
    if task.routing.harness is not Harness.CLAUDE_CODE:
        raise UnsupportedTask(f"routed to {task.routing.harness}, not to claude_code")
    if task.routing.effort is None:
        raise UnsupportedTask("the task names no effort")
    model_choice = task.model_choice
    if model_choice is None:
        raise UnsupportedTask("the task names no model")
    if model_choice.family not in HARNESS_FAMILIES[Harness.CLAUDE_CODE]:
        raise UnsupportedTask(f"claude_code cannot serve family {model_choice.family!r}")
    return model_choice.model


def assert_folder_outside_repo(session_folder: Path, campaign_repo: Path) -> None:
    """Raise UnsupportedTask when the folder is inside, equal to or above the campaign repo."""
    folder = session_folder.parent.resolve() / session_folder.name
    repo = campaign_repo.resolve()
    if folder.is_relative_to(repo) or repo.is_relative_to(folder):
        raise UnsupportedTask("the session folder must be outside the campaign repo")
