"""Files a worker proposes, read from its workspace after the container is gone.

The workspace is the worker's: any entry may be a link, a device or a trap, so nothing is followed
and the adapter, not the worker, states each path and hash.
"""

import hashlib
import itertools
import os
import stat
from pathlib import Path
from typing import BinaryIO, NamedTuple

from arf.schemas.base import MAX_PATH_LENGTH, SAFE_PATH_PATTERN

FILES_FOLDER_NAME = "files"
MAX_FILES = 200
MAX_TOTAL_BYTES = 50 * 2**20
CHUNK_BYTES = 1_048_576


class UnsafeWorkspace(ValueError):
    """The workspace holds something that cannot become a proposed file."""


class CollectedFile(NamedTuple):
    repo_path: str
    workspace_path: str
    sha256: str


def read_workspace_files(workspace: Path) -> list[CollectedFile]:
    """Return every file under `workspace/files`, sorted; raise UnsafeWorkspace for a bad entry."""
    root = workspace / FILES_FOLDER_NAME
    if not root.exists(follow_symlinks=False):
        return []
    if root.is_symlink() or not root.is_dir():
        raise UnsafeWorkspace(f"{FILES_FOLDER_NAME} is not a folder")
    collected: list[CollectedFile] = []
    remaining_bytes = MAX_TOTAL_BYTES
    for relative_path in _find_file_paths(root):
        digest, size = _read_digest(root / relative_path, relative_path, remaining_bytes)
        remaining_bytes -= size
        workspace_path = f"{FILES_FOLDER_NAME}/{relative_path}"
        collected.append(CollectedFile(relative_path, workspace_path, digest))
    return sorted(collected)


def _find_file_paths(root: Path) -> list[str]:
    paths: list[str] = []
    pending = [""]
    while pending:
        prefix = pending.pop()
        for entry in _list_entries(root / prefix):
            _add_entry(entry, f"{prefix}{entry.name}", paths=paths, pending=pending)
    return paths


def _list_entries(folder: Path) -> list[os.DirEntry[str]]:
    with os.scandir(folder) as scanned:
        return list(itertools.islice(scanned, MAX_FILES + 1))


def _add_entry(
    entry: os.DirEntry[str], relative_path: str, *, paths: list[str], pending: list[str]
) -> None:
    _assert_safe_path(relative_path)
    if entry.is_dir(follow_symlinks=False):
        pending.append(f"{relative_path}/")
    elif entry.is_file(follow_symlinks=False):
        paths.append(relative_path)
    else:
        raise UnsafeWorkspace(f"{relative_path}: not a plain file or folder")
    if len(paths) + len(pending) > MAX_FILES:
        raise UnsafeWorkspace(f"more than {MAX_FILES} files or folders")


def _assert_safe_path(relative_path: str) -> None:
    if len(relative_path) > MAX_PATH_LENGTH or not SAFE_PATH_PATTERN.match(relative_path):
        raise UnsafeWorkspace(f"{relative_path!r}: not a path the repo accepts")


def _read_digest(path: Path, relative_path: str, max_bytes: int) -> tuple[str, int]:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise UnsafeWorkspace(f"{relative_path}: {error.strerror}") from None
    with os.fdopen(descriptor, "rb") as opened_file:
        details = os.fstat(opened_file.fileno())
        if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
            raise UnsafeWorkspace(f"{relative_path}: not a plain file with one name")
        return _read_stream_digest(opened_file, max_bytes)


def _read_stream_digest(opened_file: BinaryIO, max_bytes: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while chunk := opened_file.read(CHUNK_BYTES):
        size += len(chunk)
        if size > max_bytes:
            raise UnsafeWorkspace(f"the files are over {MAX_TOTAL_BYTES} bytes")
        digest.update(chunk)
    return digest.hexdigest(), size
