"""What the control plane calls to get a task answered, whatever harness is behind it."""

from pathlib import Path
from typing import Protocol

from arf.schemas.tasks.catalog import Task, TaskResult

TRANSCRIPT_NAME = "transcript.jsonl"
EVENTS_NAME = "events.jsonl"
WORKSPACE_NAME = "workspace"
# Written only for a schema_mismatch result: the final answer as the session gave it.
RAW_OUTPUT_NAME = "raw_output.json"


class HarnessAdapter(Protocol):
    def answer_task(self, task: Task, *, campaign_repo: Path, session_folder: Path) -> TaskResult:
        """Return a result that answers `task`; a task that fails gives a failed result.

        `session_folder` must not exist yet: the adapter creates it, one per attempt, and leaves
        there `transcript.jsonl`, `events.jsonl` and, for a session with tools, the `workspace/`
        that the result's `workspace_path` values are relative to; on schema_mismatch, also
        `raw_output.json`.
        """
        ...
