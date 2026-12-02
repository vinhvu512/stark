"""Finds the worker kit, which is shipped inside this package."""

from importlib import resources
from pathlib import Path


def get_skills_folder() -> Path:
    """Return the folder that holds one skill folder per task type."""
    return Path(str(resources.files("arf.workers") / "worker_kit" / "skills"))


def get_claude_code_folder() -> Path:
    """Return the folder of Claude Code's managed settings and hooks for worker containers."""
    return Path(str(resources.files("arf.workers") / "worker_kit" / "claude-code"))
