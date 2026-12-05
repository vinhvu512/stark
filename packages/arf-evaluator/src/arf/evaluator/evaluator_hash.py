"""The evaluator's fingerprint: one hash over its files, its image and its command (SD §6)."""

import hashlib
import json
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from arf.schemas.base import assert_unique

HASH_FORMAT = 1


class EvaluatorFile(NamedTuple):
    """One file of the evaluator folder; `path` is relative and POSIX-style."""

    path: str
    sha256: str
    is_executable: bool


def calculate_evaluator_hash(
    *, image: str, command: Sequence[str], files: Iterable[EvaluatorFile]
) -> str:
    """Return the SHA-256 of the evaluator; any change to a file, its execute bit, the image or
    the command changes it. Raise ValueError on no files or a path listed twice.
    """
    sorted_files = sorted(files)
    if not sorted_files:
        raise ValueError("files: an evaluator has at least one file")
    assert_unique((evaluator_file.path for evaluator_file in sorted_files), field_name="files")
    canonical = {
        "format": HASH_FORMAT,
        "image": image,
        "command": list(command),
        "files": [list(evaluator_file) for evaluator_file in sorted_files],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()
