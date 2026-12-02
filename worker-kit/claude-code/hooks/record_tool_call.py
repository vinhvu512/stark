"""Claude Code hook: saves what it is told about one tool call as one file in /records.

Runs inside the worker container on the image's Python 3.11, standard library only. It must never
stop the worker, so every failure ends in exit 0 with nothing saved.
"""

import json
import os
import sys
import tempfile
from typing import Any, cast

RECORDS_FOLDER = "/records"
MAX_INPUT_BYTES = 1_000_000
KEPT_FIELDS = (
    "hook_event_name",
    "tool_use_id",
    "tool_name",
    "tool_input",
    "tool_response",
    "error",
    "duration_ms",
)


def read_hook_input() -> dict[str, Any] | None:
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        return None
    hook_input = json.loads(raw)
    return cast(dict[str, Any], hook_input) if isinstance(hook_input, dict) else None


def build_record(hook_input: dict[str, Any]) -> dict[str, Any]:
    return {field: hook_input[field] for field in KEPT_FIELDS if field in hook_input}


def save_record(record: dict[str, Any], records_folder: str) -> None:
    """Written under a temporary name and renamed, so a reader never sees half a record."""
    descriptor, temporary_path = tempfile.mkstemp(dir=records_folder, prefix=".partial-")
    with os.fdopen(descriptor, "w", encoding="utf-8") as record_file:
        json.dump(record, record_file, ensure_ascii=False)
    os.rename(temporary_path, temporary_path.replace(".partial-", "record-", 1) + ".json")


def main() -> int:
    try:
        hook_input = read_hook_input()
        if hook_input is not None:
            save_record(build_record(hook_input), RECORDS_FOLDER)
    except (OSError, ValueError, RecursionError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
