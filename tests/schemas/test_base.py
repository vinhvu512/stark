from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from arf.schemas.base import (
    MAX_PATH_LENGTH,
    SAFE_PATH_PATTERN,
    Identifier,
    IsoDate,
    NonNegativeCount,
    NonNegativeNumber,
    PositiveCount,
    PositiveNumber,
    RelativePath,
    SchemaModel,
    Sha256,
    UtcTimestamp,
    find_clashing_paths,
    find_respelled_paths,
    to_disk_path,
)

PATH_ADAPTER: TypeAdapter[str] = TypeAdapter(RelativePath)


class Sample(SchemaModel):
    count: NonNegativeCount


@pytest.mark.parametrize("path", ["a", "a/b.py", ".gitignore", "a/.gitkeep", "a..b", "..a", "é/b"])
def test_relative_path_accepts_paths_inside_its_root(path: str) -> None:
    assert PATH_ADAPTER.validate_python(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/a",
        "..",
        "../a",
        "a/../b",
        "a/..",
        ".",
        "./a",
        "a//b",
        "a/",
        "a\\b",
        "a\n",
        "a\x00b",
        "a\x7fb",
        "a\x85b",
        "a\u2028/../b",
        "a\u2029/../b",
    ],
)
def test_relative_path_rejects_paths_that_escape_or_are_ambiguous(path: str) -> None:
    with pytest.raises(ValidationError):
        PATH_ADAPTER.validate_python(path)


@pytest.mark.parametrize(
    "path",
    [".git", ".git/hooks/post-commit", "a/.git/config", "a\u2028/.git/config", ".GIT/config"],
)
def test_relative_path_rejects_git_internals(path: str) -> None:
    with pytest.raises(ValidationError):
        PATH_ADAPTER.validate_python(path)


def test_path_length_is_bounded() -> None:
    longest_path = "a" * MAX_PATH_LENGTH
    assert PATH_ADAPTER.validate_python(longest_path) == longest_path
    with pytest.raises(ValidationError, match="at most 1024"):
        PATH_ADAPTER.validate_python(longest_path + "a")


def test_path_pattern_reads_the_same_in_javascript() -> None:
    assert "." not in SAFE_PATH_PATTERN.pattern.replace("\\.", "")


@pytest.mark.parametrize("identifier", ["task-1\n", "a/b", "-a", "a b", ""])
def test_identifier_rejects_anything_but_one_plain_word(identifier: str) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(Identifier).validate_python(identifier)


def test_hash_rejects_a_trailing_newline() -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(Sha256).validate_python("0" * 64 + "\n")


@pytest.mark.parametrize("raw_date", ["0", "86400", "2026-13-01", "20260131", "2026-01-31\n", 5])
def test_date_rejects_anything_but_an_iso_date(raw_date: object) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(IsoDate).validate_python(raw_date)


TIMESTAMP_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcTimestamp)


@pytest.mark.parametrize(
    ("raw_timestamp", "expected"),
    [
        ('"2026-12-02T05:00:00Z"', datetime(2026, 12, 2, 5, tzinfo=UTC)),
        ('"2026-12-02T05:00:00.5Z"', datetime(2026, 12, 2, 5, 0, 0, 500_000, tzinfo=UTC)),
    ],
)
def test_timestamp_reads_utc_times(raw_timestamp: str, expected: datetime) -> None:
    assert TIMESTAMP_ADAPTER.validate_json(raw_timestamp) == expected


@pytest.mark.parametrize(
    "raw_timestamp",
    [
        "0",
        '"1700000000"',
        '"2026-12-02T05:00:00"',
        '"2026-12-02T05:00:00+07:00"',
        '"2026-12-02T05:00:00+00:00"',
        '"2026-12-02 05:00:00Z"',
        '"2026-13-02T05:00:00Z"',
        '"2026-12-02T05:00:00Z\\n"',
    ],
)
def test_timestamp_rejects_anything_but_a_utc_iso_time(raw_timestamp: str) -> None:
    with pytest.raises(ValidationError):
        TIMESTAMP_ADAPTER.validate_json(raw_timestamp)


def test_timestamp_rejects_a_python_time_outside_utc() -> None:
    with pytest.raises(ValidationError):
        TIMESTAMP_ADAPTER.validate_python(
            datetime(2026, 12, 2, tzinfo=timezone(timedelta(hours=7)))
        )


def test_timestamp_writes_what_it_reads() -> None:
    raw_timestamp = b'"2026-12-02T05:00:00.000123Z"'
    assert (
        TIMESTAMP_ADAPTER.dump_json(TIMESTAMP_ADAPTER.validate_json(raw_timestamp)) == raw_timestamp
    )


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Events.JSONL", "events.jsonl"),
        ("cafe\u0301.md", "caf\u00e9.md"),
        ("ARCHIVE/x", "archive/x"),
    ],
)
def test_disk_path_matches_spellings_a_file_system_treats_as_one(first: str, second: str) -> None:
    assert to_disk_path(first) == to_disk_path(second)


def test_disk_path_keeps_compatibility_forms_apart() -> None:
    assert to_disk_path("\uff32EJECTED/x") != to_disk_path("rejected/x")


def test_respelled_paths_finds_a_folder_spelled_unlike_an_earlier_one() -> None:
    paths = ["paper/a.tex", "Paper/b.tex", "paper/sections/c.tex", "PAPER/sections/d.tex"]
    assert find_respelled_paths(paths) == ["Paper/b.tex", "PAPER/sections/d.tex"]


def test_respelled_paths_compares_with_known_paths_first() -> None:
    known_paths = ["paper/sections/method.tex"]
    paths = ["paper/notes.md", "Paper/notes.md", "paper/Sections/x.tex", "paper/sections.md"]
    assert find_respelled_paths(paths, known_paths) == ["Paper/notes.md", "paper/Sections/x.tex"]


def test_clashing_paths_finds_a_file_that_is_also_a_folder() -> None:
    assert find_clashing_paths(["paper/fig", "paper/fig/a.png", "paper/figure.png"]) == [
        "paper/fig"
    ]


def test_numbers_are_bounded() -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(NonNegativeCount).validate_python(2**53)
    with pytest.raises(ValidationError):
        TypeAdapter(NonNegativeNumber).validate_python(1.7e308)
    with pytest.raises(ValidationError):
        TypeAdapter(PositiveNumber).validate_python(1.7e308)
    with pytest.raises(ValidationError):
        TypeAdapter(PositiveCount).validate_python(2**53)
    with pytest.raises(ValidationError):
        TypeAdapter(NonNegativeCount).validate_python(-1)


def test_models_cannot_be_changed() -> None:
    sample = Sample(count=1)
    with pytest.raises(ValidationError, match="frozen"):
        setattr(sample, "count", 2)  # noqa: B010
