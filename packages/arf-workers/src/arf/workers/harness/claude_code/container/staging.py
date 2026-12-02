"""Copies what a worker may read into its session folder, once, before the container starts.

Mounting the live repo would let a file change mid-session; the staged copy is what was checked.
"""

import os
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from arf.workers.harness.claude_code.container.frozen_commit import save_frozen_tree
from arf.workers.harness.input_files import MAX_INPUT_BYTES, UnreadableInput, get_plain_file
from arf.workers.harness.kit import get_claude_code_folder

MANAGED_FILES = ("managed-settings.json", "hooks/record_tool_call.py")
SYSTEM_PROMPT_NAME = "system-prompt.md"
FILE_MODE = 0o644
FOLDER_MODE = 0o755


class StagedFolders(NamedTuple):
    campaign: Path
    kit: Path
    managed: Path
    workspace: Path
    records: Path


def save_staged_folders(
    session_folder: Path,
    *,
    campaign_repo: Path,
    input_files: Sequence[str],
    frozen_commit: str | None = None,
) -> StagedFolders:
    """Create the worker's folders; raise UnreadableInput when an input cannot be given to it.

    With `frozen_commit`, `/campaign` is that commit's whole tree and every input must be in it.
    """
    staged = session_folder / "staged"
    folders = StagedFolders(
        campaign=staged / "campaign",
        kit=staged / "kit",
        managed=staged / "managed",
        workspace=session_folder / "workspace",
        records=session_folder / "records",
    )
    staged.mkdir(mode=FOLDER_MODE)
    if frozen_commit is None:
        folders.campaign.mkdir(mode=FOLDER_MODE)
        _save_input_files(campaign_repo, input_files, folders.campaign)
    else:
        tree_paths = save_frozen_tree(campaign_repo, frozen_commit, folders.campaign)
        _assert_inputs_in_tree(input_files, frozen_paths=frozenset(tree_paths))
    for folder in (folders.kit, folders.managed, folders.workspace, folders.records):
        folder.mkdir(mode=FOLDER_MODE)
    _save_managed_files(folders.managed)
    return folders


def save_system_prompt(folders: StagedFolders, system_prompt: str) -> str:
    """Write the system prompt; return its path inside the container."""
    _save_new_file(folders.kit / SYSTEM_PROMPT_NAME, system_prompt.encode("utf-8"))
    return f"/kit/{SYSTEM_PROMPT_NAME}"


def _save_input_files(campaign_repo: Path, input_files: Sequence[str], target: Path) -> None:
    remaining_bytes = MAX_INPUT_BYTES
    for input_file in input_files:
        source = get_plain_file(campaign_repo, input_file)
        content = _read_bounded(source, remaining_bytes, name=input_file)
        remaining_bytes -= len(content)
        _save_new_file(target / input_file, content)


def _read_bounded(path: Path, max_bytes: int, *, name: str) -> bytes:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as opened_file:
            content = opened_file.read(max_bytes + 1)
    except OSError as error:
        raise UnreadableInput(f"{name}: {error.strerror}") from error
    if len(content) > max_bytes:
        raise UnreadableInput(f"{name}: the inputs are over {MAX_INPUT_BYTES} bytes")
    return content


def _assert_inputs_in_tree(input_files: Sequence[str], *, frozen_paths: frozenset[str]) -> None:
    missing = [input_file for input_file in input_files if input_file not in frozen_paths]
    if missing:
        raise UnreadableInput(f"not in the frozen commit: {', '.join(missing[:5])}")


def _save_managed_files(target: Path) -> None:
    source_folder = get_claude_code_folder()
    for name in MANAGED_FILES:
        source = get_plain_file(source_folder, name)
        (target / name).parent.mkdir(mode=FOLDER_MODE, exist_ok=True)
        shutil.copyfile(source, target / name, follow_symlinks=False)
        (target / name).chmod(FILE_MODE)


def _save_new_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, FILE_MODE), "wb") as opened_file:
        opened_file.write(content)
