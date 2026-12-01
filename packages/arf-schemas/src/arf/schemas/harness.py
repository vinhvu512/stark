"""What the control plane calls to get a task answered, whatever harness is behind it."""

from pathlib import Path
from typing import Protocol

from arf.schemas.tasks.catalog import Task, TaskResult


class HarnessAdapter(Protocol):
    def answer_task(self, task: Task, *, campaign_repo: Path) -> TaskResult:
        """Return a result that answers `task`; a task that fails gives a failed result."""
        ...
