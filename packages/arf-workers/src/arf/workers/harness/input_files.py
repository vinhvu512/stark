"""Reads the files and the skill a session may see."""

from collections.abc import Sequence
from pathlib import Path

from arf.schemas.tasks.task import TaskType

MAX_INPUT_BYTES = 1_000_000


class UnreadableInput(ValueError):
    """A file the session needs cannot be given to it."""


def read_input_files(campaign_repo: Path, input_files: Sequence[str]) -> dict[str, str]:
    """Return the text of each file by its path; raise UnreadableInput for an unsafe one."""
    texts_by_path: dict[str, str] = {}
    remaining_bytes = MAX_INPUT_BYTES
    for input_file in input_files:
        content = _read_bounded(get_plain_file(campaign_repo, input_file), remaining_bytes)
        remaining_bytes -= len(content)
        texts_by_path[input_file] = _to_text(content, input_file)
    return texts_by_path


def read_skill(skills_folder: Path, task_type: TaskType) -> str:
    """Return the one skill of `task_type`; a session never sees another task's skill."""
    skill_name = f"{task_type.replace('_', '-')}/SKILL.md"
    content = _read_bounded(get_plain_file(skills_folder, skill_name), MAX_INPUT_BYTES)
    return _to_text(content, skill_name)


def get_plain_file(root: Path, relative_path: str) -> Path:
    """Return the file at `relative_path` under `root`; raise UnreadableInput if it is not one."""
    try:
        path = root.resolve() / relative_path
        # A symlink could expose a file the task does not name, inside the repo or outside it.
        is_plain_file = path.resolve() == path and path.is_file()
    except (OSError, RuntimeError) as error:
        raise UnreadableInput(f"{relative_path}: not a readable path") from error
    if not is_plain_file:
        raise UnreadableInput(f"{relative_path}: not a plain file")
    return path


def _read_bounded(path: Path, max_bytes: int) -> bytes:
    try:
        with path.open("rb") as opened_file:
            content = opened_file.read(max_bytes + 1)
    except OSError as error:
        raise UnreadableInput(f"{path.name}: {error.strerror}") from error
    if len(content) > max_bytes:
        raise UnreadableInput(f"{path.name}: the input is over {MAX_INPUT_BYTES} bytes")
    return content


def _to_text(content: bytes, name: str) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UnreadableInput(f"{name}: not UTF-8 text") from error
