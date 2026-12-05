"""File work on the GPU machine, run there as `python3 -I -c <this source> <operation> <args>`.

Standard library only: the machine does not install `arf`. Stdin carries a payload, never code.
"""

import datetime
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import sys
import tarfile
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from typing import cast

MISSING_FILE_EXIT_CODE = 3
REFUSED_FILE_EXIT_CODE = 4
SCORES_NAME = re.compile(r"scores-[0-9a-f]{64}\.json")
MAX_LISTED_SKIPPED = 1000
HASH_CHUNK_BYTES = 2**20


def save_new_file(path: str, payload: bytes) -> bool:
    """Write `payload` at `path` unless a file is there; return whether this call wrote it."""
    temporary = f"{path}.tmp-{uuid.uuid4().hex}"
    with open(temporary, "xb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.link(temporary, path)
    except FileExistsError:
        return False
    finally:
        os.unlink(temporary)
    return True


def save_mark(path: str) -> str:
    """Create `path` holding the current time unless it exists; return the time it holds."""
    save_new_file(path, to_utc_text(datetime.datetime.now(datetime.UTC)).encode())
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def to_utc_text(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.UTC).isoformat()


def build_hash_tree(folder: str, *, max_files: int, max_bytes: int) -> dict[str, object]:
    """Hash readable regular files under `folder`, never following a link.

    Links, other file types, unreadable entries and files past either cap are skipped; past
    `MAX_LISTED_SKIPPED` they are only counted, as `unlisted`. Once `max_files` are hashed, or
    `max_files + MAX_LISTED_SKIPPED` entries skipped, the rest are counted without being read.
    """
    files: list[dict[str, object]] = []
    skipped: list[str] = []
    skipped_count = 0
    total_bytes = 0
    for relative_path, entry in _walk_tree(folder):
        stored = None
        if len(files) < max_files and skipped_count < max_files + MAX_LISTED_SKIPPED:
            stored = _find_stored_file(folder, relative_path, entry, max_bytes - total_bytes)
        if stored is not None:
            total_bytes += cast(int, stored["size_bytes"])
            files.append(stored)
            continue
        skipped_count += 1
        if len(skipped) < MAX_LISTED_SKIPPED:
            skipped.append(relative_path)
    return {"files": files, "skipped": skipped, "unlisted": skipped_count - len(skipped)}


def _walk_tree(folder: str) -> Iterator[tuple[str, os.DirEntry[str] | None]]:
    """Every non-folder entry below `folder`, links not followed; None marks unreadable folders."""
    pending = [""]
    while pending:
        relative_folder = pending.pop()
        sub_folders, entries = _read_folder(folder, relative_folder)
        pending.extend(sub_folders)
        yield from entries


def _read_folder(
    folder: str, relative_folder: str
) -> tuple[list[str], list[tuple[str, os.DirEntry[str] | None]]]:
    """The sub-folders and other entries of one folder, sorted, with no stat of their own."""
    try:
        listed = sorted(os.scandir(os.path.join(folder, relative_folder)), key=lambda e: e.name)
    except OSError:
        return [], [(relative_folder or ".", None)]
    paths = [(os.path.join(relative_folder, entry.name), entry) for entry in listed]
    sub_folders = [path for path, entry in paths if _is_folder(entry)]
    others: list[tuple[str, os.DirEntry[str] | None]] = [
        (path, entry) for path, entry in paths if not _is_folder(entry)
    ]
    return sub_folders, others


def _is_folder(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def _find_stored_file(
    folder: str, relative_path: str, entry: os.DirEntry[str] | None, bytes_left: int
) -> dict[str, object] | None:
    """The file's hash entry, or None when it is not a readable regular file within `bytes_left`."""
    if entry is None:
        return None
    try:
        entry_stat = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(entry_stat.st_mode) or entry_stat.st_size > bytes_left:
        return None
    digest = _find_file_digest(os.path.join(folder, relative_path))
    if digest is None:
        return None
    return {"path": relative_path, "sha256": digest, "size_bytes": entry_stat.st_size}


def _find_file_digest(path: str) -> str | None:
    """SHA-256 of the file, or None when it cannot be opened without following a link."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    digest = hashlib.sha256()
    with os.fdopen(descriptor, "rb") as stream:
        while chunk := stream.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def save_job_folder(path: str, writable_mode: int) -> None:
    """The job folder for its owner alone; the folders the job writes get `writable_mode`."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    for name in ("checkpoints", "outputs"):
        subfolder = os.path.join(path, name)
        os.makedirs(subfolder, exist_ok=True)
        os.chmod(subfolder, writable_mode)


def save_code_folder(target: str, tar_bytes: bytes) -> None:
    """Unpack the tar beside `target`, then move it there; a `target` already there is kept.

    `target` is named after the code's hash, so one already there holds the same code. The `data`
    filter refuses devices and paths or links that leave the folder, and drops owners.
    """
    if os.path.isdir(target):
        return
    staged = f"{target}.tmp-{uuid.uuid4().hex}"
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
        archive.extractall(staged, filter="data")
    try:
        os.rename(staged, target)
    except OSError:
        shutil.rmtree(staged)
        if not os.path.isdir(target):
            raise


def build_evaluator_tree(folder: str, *, max_files: int, max_bytes: int) -> dict[str, object]:
    """The hash tree of an evaluator folder, each file with its execute bit, and the tree's digest.

    The digest covers the sorted `[path, sha256, is_executable]` entries; it names snapshots.
    """
    tree = build_hash_tree(folder, max_files=max_files, max_bytes=max_bytes)
    files = cast(list[dict[str, object]], tree["files"])
    for entry in files:
        mode = os.lstat(os.path.join(folder, cast(str, entry["path"]))).st_mode
        entry["is_executable"] = bool(mode & stat.S_IXUSR)
    entries = sorted([entry["path"], entry["sha256"], entry["is_executable"]] for entry in files)
    encoded = json.dumps(entries, separators=(",", ":")).encode()
    return {**tree, "tree_sha256": hashlib.sha256(encoded).hexdigest()}


def save_evaluator_snapshot(
    source: str, snapshots: str, *, max_files: int, max_bytes: int, stale_seconds: int
) -> dict[str, object]:
    """Copy `source` to `snapshots/<tree digest>`, read-only, and return the snapshot's tree.

    A snapshot already named after the source's digest is hashed again and used as it is. A tree
    with skipped files is returned with `snapshot` None and nothing published. Links and special
    files in `source` raise ValueError.
    """
    os.makedirs(snapshots, mode=0o700, exist_ok=True)
    _remove_stale_copies(snapshots, stale_seconds)
    in_place = build_evaluator_tree(source, max_files=max_files, max_bytes=max_bytes)
    if in_place["skipped"] or in_place["unlisted"]:
        return {**in_place, "snapshot": None}
    target = os.path.join(snapshots, cast(str, in_place["tree_sha256"]))
    if os.path.isdir(target):
        _save_read_only_modes(target)
        return {
            **build_evaluator_tree(target, max_files=max_files, max_bytes=max_bytes),
            "snapshot": target,
        }
    staged = os.path.join(snapshots, f".tmp-{uuid.uuid4().hex}")
    try:
        _copy_plain_tree(source, staged)
    except ValueError:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    copied = build_evaluator_tree(staged, max_files=max_files, max_bytes=max_bytes)
    target = os.path.join(snapshots, cast(str, copied["tree_sha256"]))
    try:
        os.rename(staged, target)
    except OSError:
        shutil.rmtree(staged)
        if not os.path.isdir(target):
            raise
    _save_read_only_modes(target)
    return {**copied, "snapshot": target}


def _copy_plain_tree(source: str, target: str) -> None:
    """Copy folders and regular files with their execute bits; anything else raises ValueError."""
    os.mkdir(target, 0o700)
    for root, folder_names, file_names in os.walk(source):
        relative_root = os.path.relpath(root, source)
        for name in sorted(folder_names + file_names):
            _copy_plain_entry(os.path.join(root, name), os.path.join(target, relative_root, name))


def _copy_plain_entry(source_path: str, target_path: str) -> None:
    mode = os.lstat(source_path).st_mode
    if stat.S_ISDIR(mode):
        os.mkdir(target_path, 0o700)
        return
    if not stat.S_ISREG(mode):
        raise ValueError(f"evaluator holds a link or special file: {source_path}")
    shutil.copyfile(source_path, target_path, follow_symlinks=False)
    os.chmod(target_path, 0o700 if mode & stat.S_IXUSR else 0o600)


def _save_read_only_modes(folder: str) -> None:
    """Files 0444, or 0555 when executable, and folders 0555; deepest entries first."""
    for root, folder_names, file_names in os.walk(folder, topdown=False):
        for name in file_names + folder_names:
            _save_read_only_mode(os.path.join(root, name))
    os.chmod(folder, 0o555)


def _save_read_only_mode(path: str) -> None:
    """A link is left alone: chmod would change its target, and the re-hash refuses it anyway."""
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode):
        return
    is_open_to_run = stat.S_ISDIR(mode) or bool(mode & stat.S_IXUSR)
    os.chmod(path, 0o555 if is_open_to_run else 0o444)


def _remove_stale_copies(snapshots: str, stale_seconds: int) -> None:
    """Remove copies a killed snapshot left; a copy still being made is younger than the limit."""
    now = time.time()
    for entry in os.scandir(snapshots):
        if entry.name.startswith(".tmp-") and now - _find_mtime(entry) > stale_seconds:
            shutil.rmtree(entry.path, ignore_errors=True)


def _find_mtime(entry: os.DirEntry[str]) -> float:
    """The entry's change time, or 0 when another call already removed it."""
    try:
        return entry.stat(follow_symlinks=False).st_mtime
    except FileNotFoundError:
        return 0.0


def save_attempt_folder(path: str) -> None:
    """Create a new scoring attempt folder and its `out/`; one already there raises."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    os.mkdir(path, 0o700)
    os.mkdir(os.path.join(path, "out"), 0o700)


def read_job_scores(job_folder: str) -> list[str]:
    """The content of every `scores-<hash>.json` in the job folder, sorted by name.

    Temporary files a write-once save left are not scores and are skipped."""
    names = sorted(name for name in os.listdir(job_folder) if SCORES_NAME.fullmatch(name))
    return [_read_text(os.path.join(job_folder, name)) for name in names]


def read_campaign_folders(storage_root: str, campaign_id: str) -> dict[str, object]:
    """The state files of every job of the campaign; a folder that cannot be read is named apart."""
    jobs: list[object] = []
    unreadable: list[object] = []
    jobs_folder = os.path.join(storage_root, "jobs")
    names = sorted(os.listdir(jobs_folder)) if os.path.isdir(jobs_folder) else []
    for job_id in names:
        try:
            state = _find_campaign_state(os.path.join(jobs_folder, job_id), campaign_id)
        except (OSError, ValueError):
            unreadable.append(job_id)
            continue
        if state is not None:
            jobs.append({"job_id": job_id, **state})
    return {"jobs": jobs, "unreadable": unreadable}


def _is_campaign_job(spec_file: object, campaign_id: str) -> bool:
    if not isinstance(spec_file, dict):
        return False
    spec = cast("dict[str, object]", spec_file).get("spec")
    if not isinstance(spec, dict):
        return False
    return cast("dict[str, object]", spec).get("campaign_id") == campaign_id


def _find_campaign_state(job_folder: str, campaign_id: str) -> dict[str, object] | None:
    """The job's state files, or None for another campaign's job; `listdir` raises if unreadable."""
    names = set(os.listdir(job_folder))
    spec_file = _read_json(os.path.join(job_folder, "spec.json")) if "spec.json" in names else None
    if not _is_campaign_job(spec_file, campaign_id):
        return None
    state: dict[str, object] = {"spec": spec_file}
    for name in ("started", "report"):
        path = os.path.join(job_folder, f"{name}.json")
        state[name] = _read_json(path) if f"{name}.json" in names else None
    cancel_path = os.path.join(job_folder, "cancel_requested")
    state["cancel_requested_at"] = _read_text(cancel_path) if "cancel_requested" in names else None
    state["wall_limit_killed"] = "wall_limit_killed" in names
    return state


def _read_json(path: str) -> object:
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def post_operation(arguments: Sequence[str]) -> int:
    """Run one operation and print its answer; return the exit code."""
    operation, *operands = arguments
    handlers: dict[str, Callable[[Sequence[str]], int]] = {
        "write-once": _post_new_file,
        "mark": lambda args: _print_text(save_mark(args[0])),
        "read-file": _post_read_file,
        "server-time": lambda _: _print_text(to_utc_text(datetime.datetime.now(datetime.UTC))),
        "account-ids": lambda _: _print_text(f"{os.getuid()} {os.getgid()}"),
        "hash-tree": _post_hash_tree,
        "make-job-folder": lambda args: _print_done(save_job_folder(args[0], int(args[1], 8))),
        "save-code": lambda args: _print_done(save_code_folder(args[0], sys.stdin.buffer.read())),
        "list-jobs": lambda args: _print_json(read_campaign_folders(args[0], args[1])),
        "snapshot-evaluator": _post_evaluator_snapshot,
        "make-attempt-folder": lambda args: _print_done(save_attempt_folder(args[0])),
        "read-capped-file": _post_capped_file,
        "read-job-scores": lambda args: _print_json(read_job_scores(args[0])),
    }
    handler = handlers.get(operation)
    if handler is None:
        raise ValueError(f"unknown operation {operation!r}")
    return handler(operands)


def _post_new_file(operands: Sequence[str]) -> int:
    is_created = save_new_file(operands[0], sys.stdin.buffer.read())
    return _print_text("created" if is_created else "exists")


def _post_read_file(operands: Sequence[str]) -> int:
    try:
        with open(operands[0], "rb") as stream:
            sys.stdout.buffer.write(stream.read())
    except FileNotFoundError:
        return MISSING_FILE_EXIT_CODE
    return 0


def _post_capped_file(operands: Sequence[str]) -> int:
    """Print a regular file of at most `max_bytes`, never following a link."""
    path, max_bytes = operands
    try:
        # O_NONBLOCK: opening a FIFO would otherwise wait for a writer.
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return MISSING_FILE_EXIT_CODE
    except OSError:
        return REFUSED_FILE_EXIT_CODE
    with os.fdopen(descriptor, "rb") as stream:
        file_stat = os.fstat(stream.fileno())
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size > int(max_bytes):
            return REFUSED_FILE_EXIT_CODE
        sys.stdout.buffer.write(stream.read(int(max_bytes) + 1))
    return 0


def _post_evaluator_snapshot(operands: Sequence[str]) -> int:
    source, snapshots, max_files, max_bytes, time_limit = operands
    signal.alarm(int(time_limit))
    tree = save_evaluator_snapshot(
        source,
        snapshots,
        max_files=int(max_files),
        max_bytes=int(max_bytes),
        stale_seconds=int(time_limit),
    )
    return _print_json(tree)


def _post_hash_tree(operands: Sequence[str]) -> int:
    folder, max_files, max_bytes, time_limit = operands
    # The caller's timeout only ends its ssh; this ends the hashing on the server too.
    signal.alarm(int(time_limit))
    tree = build_hash_tree(folder, max_files=int(max_files), max_bytes=int(max_bytes))
    return _print_json(tree)


def _print_text(text: str) -> int:
    sys.stdout.write(text)
    return 0


def _print_json(document: object) -> int:
    json.dump(document, sys.stdout)
    return 0


def _print_done(_: None) -> int:
    return 0


if __name__ == "__main__":
    sys.exit(post_operation(sys.argv[1:]))
