"""The base model and the field types every schema builds on."""

import re
import unicodedata
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints


class SchemaModel(BaseModel):
    """Base of every schema: immutable, no unknown fields, no type coercion, no NaN."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


NonEmptyText = Annotated[str, StringConstraints(pattern=r"\S")]
# Bounds keep sums of worker-reported numbers finite and exact in any JSON reader.
MAX_COUNT = 2**53 - 1
MAX_NUMBER = 1e12
NonNegativeNumber = Annotated[float, Field(ge=0, le=MAX_NUMBER)]
PositiveNumber = Annotated[float, Field(gt=0, le=MAX_NUMBER)]
NonNegativeCount = Annotated[int, Field(ge=0, le=MAX_COUNT)]
Share = Annotated[float, Field(gt=0, le=1)]
PositiveCount = Annotated[int, Field(gt=0, le=MAX_COUNT)]

# `(?![\s\S])` ends a pattern: Python's `$` would also accept a trailing newline.
Identifier = Annotated[
    str, StringConstraints(pattern=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*(?![\s\S])"))
]
# A model name reaches a command line, so it holds no space or control character.
ModelName = Annotated[
    str,
    StringConstraints(
        max_length=128, pattern=re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*(?![\s\S])")
    ),
]
Sha256 = Annotated[str, StringConstraints(pattern=re.compile(r"^[0-9a-f]{64}(?![\s\S])"))]
GitCommit = Annotated[str, StringConstraints(pattern=re.compile(r"^[0-9a-f]{40}(?![\s\S])"))]

# Rejects absolute paths, empty, ".", ".." and ".git" parts (a planted hook would run in the
# controller), backslashes and control characters. `[\s\S]`: JavaScript's `.` skips U+2028.
SAFE_PATH_PATTERN = re.compile(
    r"^(?!(?:[\s\S]*/)?(?:\.{0,2}|\.[gG][iI][tT])(?:/|$))[^\\\x00-\x1f\x7f-\x9f]+(?![\s\S])"
)
# Normalizing a path costs quadratic time in its combining marks.
MAX_PATH_LENGTH = 1024
RelativePath = Annotated[
    str, StringConstraints(max_length=MAX_PATH_LENGTH, pattern=SAFE_PATH_PATTERN)
]


def is_safe_path(raw_path: str) -> bool:
    """Return whether `raw_path` is a RelativePath, for code that must check before it reads."""
    return len(raw_path) <= MAX_PATH_LENGTH and bool(SAFE_PATH_PATTERN.match(raw_path))


ISO_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}(?![\s\S])"


def _to_iso_date(raw_date: object) -> object:
    """Pydantic alone would read "0" as a timestamp."""
    if not isinstance(raw_date, str):
        return raw_date
    if not re.match(ISO_DATE_PATTERN, raw_date, re.ASCII):
        raise ValueError("must be a date like 2026-01-31")
    return date.fromisoformat(raw_date)


IsoDate = Annotated[
    date, BeforeValidator(_to_iso_date), Field(json_schema_extra={"pattern": ISO_DATE_PATTERN})
]


UTC_TIMESTAMP_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z(?![\s\S])"


def _to_utc_timestamp(raw_timestamp: object) -> object:
    """Strict pydantic alone reads "1700000000" as epoch seconds and accepts a naive time."""
    if isinstance(raw_timestamp, datetime):
        if raw_timestamp.utcoffset() != timedelta(0):
            raise ValueError("must be in UTC")
        return raw_timestamp
    if not isinstance(raw_timestamp, str) or not re.match(
        UTC_TIMESTAMP_PATTERN, raw_timestamp, re.ASCII
    ):
        raise ValueError("must be a UTC time like 2026-01-31T12:00:00Z")
    return datetime.fromisoformat(raw_timestamp)


UtcTimestamp = Annotated[
    datetime,
    BeforeValidator(_to_utc_timestamp),
    Field(json_schema_extra={"pattern": UTC_TIMESTAMP_PATTERN}),
]


def to_disk_path(path: str) -> str:
    """Return `path` as a file system that ignores case and Unicode spelling sees it.

    Compatibility forms (full-width letters) stay distinct, as they do on disk.
    """
    folded = unicodedata.normalize("NFD", path).casefold()
    return unicodedata.normalize("NFC", folded)


def find_clashing_paths(paths: Iterable[str]) -> list[str]:
    """Return each path that is also a folder of another path in `paths`."""
    # NUL sorts below every character a path may hold, so a folder sorts right before its contents.
    sorted_paths = sorted(path.replace("/", "\0") for path in paths)
    return [
        folder.replace("\0", "/")
        for folder, next_path in pairwise(sorted_paths)
        if next_path.startswith(f"{folder}\0")
    ]


def find_respelled_paths(paths: Iterable[str], known_paths: Iterable[str] = ()) -> list[str]:
    """Return each of `paths` whose name or a folder is spelled unlike one seen before it.

    `known_paths` are seen first. Spellings `to_disk_path` folds together share one place on disk.
    """
    spelling_by_disk_prefix: dict[str, str] = {}
    for known_path in known_paths:
        spelling_by_disk_prefix.update(_build_prefix_spellings(known_path))
    respelled_paths: list[str] = []
    for path in paths:
        prefix_spellings = _build_prefix_spellings(path)
        if _has_other_spelling(prefix_spellings, spelling_by_disk_prefix):
            respelled_paths.append(path)
        else:
            spelling_by_disk_prefix.update(prefix_spellings)
    return respelled_paths


def _build_prefix_spellings(path: str) -> dict[str, str]:
    parts = path.split("/")
    prefixes = ["/".join(parts[:length]) for length in range(1, len(parts) + 1)]
    return {to_disk_path(prefix): prefix for prefix in prefixes}


def _has_other_spelling(prefix_spellings: dict[str, str], known: dict[str, str]) -> bool:
    return any(known.get(disk, spelled) != spelled for disk, spelled in prefix_spellings.items())


def assert_unique(labels: Iterable[str], *, field_name: str) -> None:
    """Raise ValueError when a label appears twice."""
    seen_labels: set[str] = set()
    for label in labels:
        if label in seen_labels:
            raise ValueError(f"{field_name}: {label!r} appears more than once")
        seen_labels.add(label)
