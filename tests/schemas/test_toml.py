import pytest

from arf.schemas.base import IsoDate, SchemaModel
from arf.schemas.toml import (
    MAX_TOML_BYTES,
    MAX_TOML_DEPTH,
    MAX_TOML_HEADER_DOTS,
    MAX_TOML_LINE_BYTES,
    to_toml_tables,
    to_validated_tables,
)
from arf.schemas.violations import SchemaViolation


class Dated(SchemaModel):
    names: tuple[str, ...]
    deadline: IsoDate


def test_tables_become_a_strict_model() -> None:
    tables = to_toml_tables(b'names = ["a"]\ndeadline = 2027-01-31\n')
    dated = to_validated_tables(Dated, tables)
    assert dated.names == ("a",)
    assert dated.deadline.isoformat() == "2027-01-31"


@pytest.mark.parametrize(
    ("raw_toml", "problem"),
    [
        (b"a = 1\na = 2\n", "file"),
        (b"a = ", "file"),
        (b"\xff", "UTF-8"),
        (b"a = 1" + b"1" * 4095, "longer"),
        (b"a = 1" + b"1" * 4090, "too large|limit"),
        (b"a = 0x" + b"f" * 4080, "too large"),
        (b"a = 9223372036854775808", "too large"),
        (b"a = 2027-01-31T00:00:00", "time"),
        (b"a = 10:00:00", "time"),
        (b"a = " + b"[" * 2000 + b"]" * 2000, "nested"),
        (b".".join([b"a"] * (MAX_TOML_DEPTH + 2)) + b" = 1", "deeper"),
        (b".".join([b"a"] * 20_000) + b" = 1", "longer"),
        (b"a = -9223372036854775808", "too large"),
        (b"a = " + b"[" * (MAX_TOML_DEPTH + 1) + b"]" * (MAX_TOML_DEPTH + 1), "deeper"),
        (b" [[" + b".".join([b"a"] * 2000) + b"]]\n" + b"b = 1\n" * 5000, "too many dots"),
        (b"[" + b".".join([b"a"] * 2000) + b"]\n", "too many dots"),
        (b"#" * (MAX_TOML_LINE_BYTES + 1), "line 1"),
        (b"#\n" * MAX_TOML_BYTES, "longer"),
    ],
)
def test_bad_toml_is_a_violation(raw_toml: bytes, problem: str) -> None:
    with pytest.raises(SchemaViolation, match=problem) as caught:
        to_toml_tables(raw_toml)
    assert caught.value.__context__ is None


@pytest.mark.parametrize("number", ["inf", "nan"])
def test_infinite_numbers_fail_validation(number: str) -> None:
    tables = to_toml_tables(f"names = [{number}]\ndeadline = 2027-01-31".encode())
    with pytest.raises(SchemaViolation, match="names"):
        to_validated_tables(Dated, tables)


def test_table_name_dots_are_limited() -> None:
    comment = b"." * (MAX_TOML_HEADER_DOTS - 1)
    assert to_toml_tables(b"[a.b] # " + comment) == {"a": {"b": {}}}
    with pytest.raises(SchemaViolation, match="too many dots"):
        to_toml_tables(b"[a.b] # ." + comment)


def test_array_row_of_ordinary_numbers_is_no_table_name() -> None:
    raw_toml = b"a = [\n[" + b"0.5, " * 60 + b"],\n]\n"
    assert len(to_toml_tables(raw_toml)["a"][0]) == 60


def test_nesting_up_to_the_limit_is_accepted() -> None:
    raw_toml = b".".join([b"a"] * MAX_TOML_DEPTH) + b" = 1"
    assert to_toml_tables(raw_toml)["a"]
