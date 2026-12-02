"""Looks for a session's secrets in everything it left, before any of it is trusted."""

import base64
import os
import stat
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

MIN_SECRET_LENGTH = 20
MAX_SCANNED_BYTES = 2 * 2**30
MAX_SCANNED_ENTRIES = 100_000
CHUNK_BYTES = 1_048_576


class ScanIncomplete(Exception):
    """The scan could not look at everything, so it cannot say the output is clean."""


def assert_scannable_secrets(secrets: Sequence[str]) -> None:
    """Raise ValueError for a secret so short that matching it would hit by chance."""
    if any(len(secret) < MIN_SECRET_LENGTH for secret in secrets):
        raise ValueError(f"a session secret is shorter than {MIN_SECRET_LENGTH} characters")


def build_secret_patterns(secrets: Sequence[str]) -> frozenset[bytes]:
    """Return each secret as written, URL-encoded, and base64-encoded at all three offsets."""
    patterns: set[bytes] = set()
    for secret in secrets:
        raw = secret.encode("utf-8")
        patterns |= {raw, quote(secret, safe="").encode("ascii")}
        patterns |= _build_base64_patterns(raw)
    return frozenset(pattern for pattern in patterns if pattern)


def has_secret(patterns: frozenset[bytes], *, texts: Iterable[str], paths: Iterable[Path]) -> bool:
    """Return True on a hit, or when a file or folder could not be scanned whole."""
    if any(_has_pattern(patterns, text.encode("utf-8", errors="replace")) for text in texts):
        return True
    try:
        return any(_has_secret_in_path(patterns, path) for path in paths)
    except (OSError, ScanIncomplete):
        return True


def _build_base64_patterns(raw: bytes) -> set[bytes]:
    patterns: set[bytes] = set()
    for offset in range(3):
        start = -(-offset // 3) * 4
        end = ((offset + len(raw)) // 3) * 4
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            patterns.add(encode(b"\0" * offset + raw)[start:end])
    return patterns


def _has_pattern(patterns: frozenset[bytes], content: bytes) -> bool:
    return any(pattern in content for pattern in patterns)


def _has_secret_in_path(patterns: frozenset[bytes], path: Path) -> bool:
    if not path.exists(follow_symlinks=False):
        return False
    budget = _ScanBudget()
    pending = [path]
    while pending:
        current = pending.pop()
        details = current.lstat()
        budget.count_entry()
        if stat.S_ISDIR(details.st_mode):
            pending += sorted(current.iterdir())
        elif stat.S_ISREG(details.st_mode) and _has_secret_in_file(patterns, current, budget):
            return True
    return False


def _has_secret_in_file(patterns: frozenset[bytes], path: Path, budget: "_ScanBudget") -> bool:
    overlap = max(len(pattern) for pattern in patterns) - 1
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as opened_file:
        return _has_secret_in_stream(patterns, opened_file, budget, overlap=overlap)


def _has_secret_in_stream(
    patterns: frozenset[bytes], opened_file: BinaryIO, budget: "_ScanBudget", *, overlap: int
) -> bool:
    tail = b""
    while chunk := opened_file.read(CHUNK_BYTES):
        budget.count_bytes(len(chunk))
        window = tail + chunk
        if _has_pattern(patterns, window):
            return True
        tail = window[-overlap:] if overlap else b""
    return False


class _ScanBudget:
    def __init__(self) -> None:
        self.entries = 0
        self.scanned_bytes = 0

    def count_entry(self) -> None:
        self.entries += 1
        if self.entries > MAX_SCANNED_ENTRIES:
            raise ScanIncomplete(f"more than {MAX_SCANNED_ENTRIES} entries")

    def count_bytes(self, size: int) -> None:
        self.scanned_bytes += size
        if self.scanned_bytes > MAX_SCANNED_BYTES:
            raise ScanIncomplete(f"more than {MAX_SCANNED_BYTES} bytes")
