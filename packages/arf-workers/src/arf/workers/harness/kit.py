"""Finds the worker kit, which is shipped inside this package."""

from importlib import resources
from pathlib import Path


def get_skills_folder() -> Path:
    """Return the folder that holds one skill folder per task type."""
    return Path(str(resources.files("arf.workers") / "worker_kit" / "skills"))
