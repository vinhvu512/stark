"""The job's code as one tar in memory, and the hash that says whether two uploads are the same."""

import hashlib
import io
import os
import stat
import tarfile
from pathlib import Path
from typing import NamedTuple, NoReturn

from arf.schemas.job_runner import JobStartError

MAX_CODE_BYTES = 100 * 2**20


class CodeArchive(NamedTuple):
    tar_bytes: bytes
    sha256: str


class CodeEntry(NamedTuple):
    """`content` None marks a folder."""

    path: str
    content: bytes | None
    is_executable: bool


def build_code_archive(code_folder: Path, *, max_bytes: int = MAX_CODE_BYTES) -> CodeArchive:
    """Raise JobStartError for a link, a special file or more than `max_bytes` of files."""
    if not code_folder.is_dir():
        raise JobStartError(f"code folder {code_folder} is not a folder")
    code_paths = _read_code_paths(code_folder)
    total_bytes = sum(
        found_stat.st_size for _, found_stat in code_paths if stat.S_ISREG(found_stat.st_mode)
    )
    if total_bytes > max_bytes:
        raise JobStartError(f"code folder holds {total_bytes} bytes, more than {max_bytes}")
    entries = [_read_entry(code_folder, path, found_stat) for path, found_stat in code_paths]
    return CodeArchive(tar_bytes=_build_tar(entries), sha256=_calculate_code_hash(entries))


def _read_code_paths(code_folder: Path) -> list[tuple[str, os.stat_result]]:
    """Sorted relative paths with their own stat; links, special files, unreadable folders raise."""
    found: list[tuple[str, os.stat_result]] = []
    for folder, folder_names, file_names in os.walk(code_folder, onerror=_raise_unreadable):
        for name in [*folder_names, *file_names]:
            path = Path(folder, name)
            found.append((path.relative_to(code_folder).as_posix(), _read_kind(path)))
    return sorted(found, key=lambda item: item[0])


def _raise_unreadable(error: OSError) -> NoReturn:
    raise JobStartError(f"code folder entry {error.filename} cannot be read") from None


def _read_kind(path: Path) -> os.stat_result:
    try:
        found_stat = path.lstat()
    except OSError as error:
        _raise_unreadable(error)
    if not (stat.S_ISDIR(found_stat.st_mode) or stat.S_ISREG(found_stat.st_mode)):
        raise JobStartError(f"code folder entry {path} is not a regular file or folder")
    return found_stat


def _read_entry(code_folder: Path, path: str, found_stat: os.stat_result) -> CodeEntry:
    if stat.S_ISDIR(found_stat.st_mode):
        return CodeEntry(path, None, is_executable=True)
    is_executable = bool(found_stat.st_mode & stat.S_IXUSR)
    try:
        file_bytes = (code_folder / path).read_bytes()
    except OSError as error:
        _raise_unreadable(error)
    return CodeEntry(path, file_bytes, is_executable=is_executable)


def _build_tar(entries: list[CodeEntry]) -> bytes:
    """Fixed owner and time, so the archive depends only on paths, bytes and the exec bit."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for entry in entries:
            archive.addfile(_build_member(entry), _to_stream(entry.content))
    return buffer.getvalue()


def _build_member(entry: CodeEntry) -> tarfile.TarInfo:
    member = tarfile.TarInfo(entry.path)
    member.mode = 0o755 if entry.is_executable else 0o644
    if entry.content is None:
        member.type = tarfile.DIRTYPE
        return member
    member.size = len(entry.content)
    return member


def _to_stream(content: bytes | None) -> io.BytesIO | None:
    return None if content is None else io.BytesIO(content)


def _calculate_code_hash(entries: list[CodeEntry]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(_to_kind_tag(entry) + entry.path.encode() + b"\0")
        if entry.content is not None:
            digest.update(hashlib.sha256(entry.content).digest())
    return digest.hexdigest()


def _to_kind_tag(entry: CodeEntry) -> bytes:
    if entry.content is None:
        return b"d"
    return b"x" if entry.is_executable else b"f"
