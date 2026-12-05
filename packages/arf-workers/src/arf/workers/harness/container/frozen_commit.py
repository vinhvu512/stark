"""Writes the files of one campaign commit into a folder, straight from git objects."""

import contextlib
import os
import re
import shutil
import subprocess
import threading
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, Self

from arf.schemas.base import MAX_PATH_LENGTH, SAFE_PATH_PATTERN
from arf.workers.harness.input_files import UnreadableInput
from arf.workers.harness.one_line_text import to_one_line

COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
OBJECT_ID_PATTERN = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
IS_EXECUTABLE_BY_MODE = {"100644": False, "100755": True}
GIT_TIMEOUT_SECONDS = 60
BLOB_STREAM_TIMEOUT_SECONDS = 600
CHUNK_BYTES = 1_048_576
ERROR_TEXT_LIMIT = 200
GIT_FLAGS = (
    "--no-replace-objects",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "protocol.allow=never",
)


class FrozenCommitError(UnreadableInput):
    """The tree of the commit cannot be given to the worker; nothing was spent."""


class FrozenCommitSetupError(FrozenCommitError):
    """Git or the host failed, not the commit; the task may succeed on another try."""


@dataclass(frozen=True)
class _TreeEntry:
    path: str
    object_id: str
    is_executable: bool


def save_frozen_tree(
    campaign_repo: Path,
    commit: str,
    target_folder: Path,
    *,
    max_files: int = 5000,
    max_bytes: int = 200_000_000,
) -> tuple[str, ...]:
    """Write every file of `commit` under `target_folder` (which must not exist).

    Git objects are read directly, so attributes and filters cannot hide or change a file.
    Return the paths of the files in tree order; raise FrozenCommitError on anything unsafe.
    """
    _assert_commit_id(campaign_repo, commit)
    entries = _read_tree_entries(campaign_repo, commit)
    _assert_safe_entries(entries, max_files)
    try:
        target_folder.mkdir(mode=0o755)
    except OSError as error:
        raise FrozenCommitSetupError(f"{target_folder.name}: cannot create the folder") from error
    try:
        _save_blobs(campaign_repo, entries, target_folder, max_bytes)
    except BaseException:
        shutil.rmtree(target_folder, ignore_errors=True)
        raise
    return tuple(entry.path for entry in entries)


def _assert_commit_id(campaign_repo: Path, commit: str) -> None:
    if not COMMIT_PATTERN.fullmatch(commit):
        raise FrozenCommitError("the commit must be 40 lowercase hex digits")
    output = _read_git_output(
        campaign_repo, "rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}"
    )
    if output.decode("ascii", "replace").strip() != commit:
        raise FrozenCommitError(f"{commit}: not a commit id")


def _build_git_environment() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "HOME": "/nonexistent",
    }


def _build_git_command(campaign_repo: Path, arguments: Sequence[str]) -> list[str]:
    return ["git", "-C", str(campaign_repo), *GIT_FLAGS, *arguments]


def _to_error_text(raw: bytes) -> str:
    return to_one_line(raw.decode("utf-8", "replace"), max_length=ERROR_TEXT_LIMIT)


def _read_git_output(campaign_repo: Path, *arguments: str) -> bytes:
    try:
        completed = subprocess.run(
            _build_git_command(campaign_repo, arguments),
            env=_build_git_environment(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise FrozenCommitSetupError(
            f"git {arguments[0]} did not run: {type(error).__name__}"
        ) from error
    if completed.returncode != 0:
        reason = _to_error_text(completed.stderr)
        raise FrozenCommitError(f"git {arguments[0]} failed: {reason}")
    return completed.stdout


def _read_tree_entries(campaign_repo: Path, commit: str) -> list[_TreeEntry]:
    output = _read_git_output(campaign_repo, "ls-tree", "-r", "-z", "--full-tree", commit)
    return [_to_tree_entry(raw) for raw in output.split(b"\0") if raw]


def _to_tree_entry(raw: bytes) -> _TreeEntry:
    try:
        fields, path = raw.decode("utf-8").split("\t", 1)
        mode, object_type, object_id = fields.split(" ")
    except ValueError as error:
        raise FrozenCommitError("git listed a tree entry that cannot be read") from error
    if mode not in IS_EXECUTABLE_BY_MODE or object_type != "blob":
        raise FrozenCommitError(f"{path!r}: not a plain file (mode {mode}, type {object_type})")
    if not OBJECT_ID_PATTERN.fullmatch(object_id):
        raise FrozenCommitError(f"{path!r}: git listed an invalid object id")
    return _TreeEntry(path=path, object_id=object_id, is_executable=IS_EXECUTABLE_BY_MODE[mode])


def _assert_safe_entries(entries: Sequence[_TreeEntry], max_files: int) -> None:
    if len(entries) > max_files:
        raise FrozenCommitError(f"the tree has more than {max_files} files")
    for entry in entries:
        if len(entry.path) > MAX_PATH_LENGTH or not SAFE_PATH_PATTERN.fullmatch(entry.path):
            raise FrozenCommitError(f"{entry.path!r}: not a safe path")
    _assert_no_path_clash([entry.path for entry in entries])


def _to_folded_path(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def _assert_no_path_clash(paths: Sequence[str]) -> None:
    folded_files: set[str] = set()
    folded_folders: set[str] = set()
    for path in paths:
        folded_path = _to_folded_path(path)
        if folded_path in folded_files or folded_path in folded_folders:
            raise FrozenCommitError(f"{path!r}: clashes with another path on some filesystems")
        folded_files.add(folded_path)
        parent_folders = _to_parent_folders(folded_path)
        if not folded_files.isdisjoint(parent_folders):
            raise FrozenCommitError(f"{path!r}: clashes with a file of the same name")
        folded_folders.update(parent_folders)


def _to_parent_folders(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:length]) for length in range(1, len(parts))]


def _close_quietly(stream: IO[bytes] | None) -> None:
    # git is killed by now; closing still flushes a request it never read, which fails with EPIPE.
    if stream is None:
        return
    with contextlib.suppress(BrokenPipeError):
        stream.close()


class _BlobReader:
    """One `git cat-file --batch` process that returns blobs one at a time."""

    def __init__(self, campaign_repo: Path) -> None:
        self._campaign_repo = campaign_repo
        self._process: subprocess.Popen[bytes] | None = None
        self._timer: threading.Timer | None = None

    def __enter__(self) -> Self:
        try:
            self._process = subprocess.Popen(
                _build_git_command(self._campaign_repo, ("cat-file", "--batch")),
                env=_build_git_environment(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError as error:
            raise FrozenCommitSetupError(
                f"git cat-file did not run: {type(error).__name__}"
            ) from error
        self._timer = threading.Timer(BLOB_STREAM_TIMEOUT_SECONDS, self._process.kill)
        self._timer.daemon = True
        self._timer.start()
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._timer is not None:
            self._timer.cancel()
        if self._process is None:
            return
        self._process.kill()
        _close_quietly(self._process.stdin)
        _close_quietly(self._process.stdout)
        self._process.wait()

    def read_size(self, object_id: str) -> int:
        """Ask for a blob; return its size and leave its bytes to `read_body`."""
        stdin, stdout = self._get_streams()
        try:
            stdin.write(f"{object_id}\n".encode("ascii"))
            stdin.flush()
            header = stdout.readline().decode("ascii", "replace").split()
        except BrokenPipeError as error:
            raise FrozenCommitSetupError(f"{object_id}: git ended before answering") from error
        except OSError as error:
            raise FrozenCommitSetupError(f"{object_id}: git stopped answering") from error
        if not header:
            raise FrozenCommitSetupError(f"{object_id}: git ended before answering")
        if len(header) != 3 or header[0] != object_id or header[1] != "blob":
            raise FrozenCommitError(f"{object_id}: not a readable blob")
        if not header[2].isdigit():
            raise FrozenCommitError(f"{object_id}: git gave an invalid size")
        return int(header[2])

    def read_body(self, size: int) -> Iterator[bytes]:
        """Yield the `size` bytes of the blob just asked for, then consume the newline."""
        _, stdout = self._get_streams()
        remaining = size
        while remaining > 0:
            chunk = stdout.read(min(CHUNK_BYTES, remaining))
            if not chunk:
                raise FrozenCommitSetupError("git ended in the middle of a blob")
            remaining -= len(chunk)
            yield chunk
        if stdout.read(1) != b"\n":
            raise FrozenCommitError("git sent a blob of the wrong size")

    def _get_streams(self) -> tuple[IO[bytes], IO[bytes]]:
        if self._process is None or self._process.stdin is None or self._process.stdout is None:
            raise FrozenCommitSetupError("git cat-file is not running")
        return self._process.stdin, self._process.stdout


def _save_blobs(
    campaign_repo: Path, entries: Sequence[_TreeEntry], target_folder: Path, max_bytes: int
) -> None:
    with _BlobReader(campaign_repo) as reader:
        _save_entries(reader, entries, target_folder, max_bytes)


def _save_entries(
    reader: _BlobReader, entries: Sequence[_TreeEntry], target_folder: Path, max_bytes: int
) -> None:
    made_folders: set[Path] = {target_folder}
    total_bytes = 0
    for entry in entries:
        size = reader.read_size(entry.object_id)
        total_bytes += size
        if total_bytes > max_bytes:
            raise FrozenCommitError(f"the tree is over {max_bytes} bytes")
        file_path = target_folder / entry.path
        _save_folders(file_path.parent, made_folders)
        _save_file(file_path, reader.read_body(size), is_executable=entry.is_executable)


def _save_folders(folder: Path, made_folders: set[Path]) -> None:
    if folder in made_folders:
        return
    _save_folders(folder.parent, made_folders)
    try:
        folder.mkdir(mode=0o755)
        folder.chmod(0o755)
    except OSError as error:
        raise FrozenCommitSetupError(f"{folder.name}: cannot create the folder") from error
    made_folders.add(folder)


def _save_file(file_path: Path, chunks: Iterator[bytes], *, is_executable: bool) -> None:
    mode = 0o755 if is_executable else 0o644
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        file_descriptor = os.open(file_path, flags, mode)
        with os.fdopen(file_descriptor, "wb") as saved_file:
            os.fchmod(saved_file.fileno(), mode)
            saved_file.writelines(chunks)
    except OSError as error:
        raise FrozenCommitSetupError(f"{file_path.name}: cannot write the file") from error
