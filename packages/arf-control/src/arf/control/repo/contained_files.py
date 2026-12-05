"""Reading files a worker left, without following its links or blocking on its pipes."""

import os
import stat
from pathlib import Path

from arf.schemas.base import is_safe_path

READ_CHUNK_BYTES = 1024 * 1024
FOLDER_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class UnsafeFileError(ValueError):
    """The path is missing, a link, not a regular file, or cannot be read."""


def read_contained_file(folder: Path, relative_path: str, *, max_bytes: int) -> bytes:
    """Return at most `max_bytes + 1` bytes of the file, so a caller can tell one over the cap.

    No part of `relative_path`, nor `folder` itself, may be a link, `.` or `..`. Raise
    UnsafeFileError, whose message never names `folder`: it may reach a committed reason.
    """
    if not is_safe_path(relative_path):
        raise UnsafeFileError(f"{relative_path!r}: not a plain relative path")
    file_fd = _open_contained_file(folder, relative_path)
    try:
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise UnsafeFileError(f"{relative_path}: not a regular file")
        return _read_up_to(file_fd, max_bytes + 1)
    except OSError as error:
        raise UnsafeFileError(f"{relative_path}: {error.strerror}") from error
    finally:
        os.close(file_fd)


def _open_contained_file(folder: Path, relative_path: str) -> int:
    *folder_names, file_name = relative_path.split("/")
    try:
        folder_fd = os.open(folder, FOLDER_FLAGS)
    except OSError as error:
        raise UnsafeFileError(f"{relative_path}: its folder: {error.strerror}") from error
    try:
        for folder_name in folder_names:
            folder_fd = _open_next_folder(folder_fd, folder_name)
        return os.open(file_name, FILE_FLAGS, dir_fd=folder_fd)
    except OSError as error:
        raise UnsafeFileError(f"{relative_path}: {error.strerror}") from error
    finally:
        os.close(folder_fd)


def _open_next_folder(folder_fd: int, folder_name: str) -> int:
    """Close `folder_fd` and return its child's; on failure the caller still closes `folder_fd`."""
    next_fd = os.open(folder_name, FOLDER_FLAGS, dir_fd=folder_fd)
    os.close(folder_fd)
    return next_fd


def _read_up_to(file_fd: int, limit: int) -> bytes:
    chunks: list[bytes] = []
    remaining = limit
    while remaining > 0:
        chunk = os.read(file_fd, min(READ_CHUNK_BYTES, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)
