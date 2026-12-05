"""Writing campaign files: readable by workers in the repo, private and synced in the quarantine."""

import os
import tempfile
from pathlib import Path

READABLE_FILE_MODE = 0o644
READABLE_FOLDER_MODE = 0o755
TEMP_PREFIX = ".tmp-"


def save_readable_file(file_path: Path, content: bytes) -> None:
    """Write `content` with modes that ignore the controller's umask, creating missing folders.

    A link at `file_path` is refused, not followed.
    """
    save_readable_folder(file_path.parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    descriptor = os.open(file_path, flags, READABLE_FILE_MODE)
    try:
        os.fchmod(descriptor, READABLE_FILE_MODE)
        _write_all(descriptor, content)
    finally:
        os.close(descriptor)


def save_readable_folder(folder: Path) -> None:
    missing = [parent for parent in (folder, *folder.parents) if not parent.exists()]
    for parent in reversed(missing):
        parent.mkdir()
        parent.chmod(READABLE_FOLDER_MODE)


def save_synced_file(file_path: Path, content: bytes) -> None:
    """Write the whole file or nothing, on disk before this returns; mode 0600."""
    descriptor, temp_name = tempfile.mkstemp(dir=file_path.parent, prefix=TEMP_PREFIX)
    try:
        try:
            _write_all(descriptor, content)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.replace(temp_name, file_path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    sync_folder(file_path.parent)


def sync_folder(folder: Path) -> None:
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_all(descriptor: int, content: bytes) -> None:
    view = memoryview(content)
    while view:
        view = view[os.write(descriptor, view) :]
