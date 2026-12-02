"""The folder one attempt at a task leaves behind: transcript, events and workspace."""

import os
from pathlib import Path

TRANSCRIPT_NAME = "transcript.jsonl"
EVENTS_NAME = "events.jsonl"
WORKSPACE_NAME = "workspace"
FOLDER_MODE = 0o700
FILE_MODE = 0o600


class SessionFolderError(OSError):
    """The folder cannot hold this attempt; nothing was started."""


def create_session_folder(session_folder: Path) -> Path:
    """Create `session_folder` for this process alone; raise SessionFolderError if it exists.

    A folder that already exists could hold another attempt's files or links planted in it.
    """
    try:
        session_folder.mkdir(mode=FOLDER_MODE)
    except OSError as error:
        raise SessionFolderError(f"{session_folder}: {error.strerror}") from error
    return session_folder.resolve()


def save_new_file(session_folder: Path, name: str, content: bytes) -> Path:
    """Write a file that must not exist yet; a link in its place is refused, not followed."""
    path = session_folder / name
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, FILE_MODE)
    except OSError as error:
        raise SessionFolderError(f"{path}: {error.strerror}") from error
    with os.fdopen(descriptor, "wb") as opened_file:
        opened_file.write(content)
    return path
