import pytest
from pydantic import TypeAdapter, ValidationError

from arf.schemas.contract_text import MAX_STACKED_MARKS, MAX_TEXT_LENGTH, ContractText

ADAPTER: TypeAdapter[str] = TypeAdapter(ContractText)
HIDDEN_CODE_POINTS = [
    0x00, 0x0D, 0x1B, 0x7F, 0x85, 0x9F, 0xAD, 0x34F, 0x61C, 0x115F, 0x1160, 0x17B4, 0x180B, 0x180E,
    0x200B, 0x200D, 0x200F, 0x2028, 0x2029, 0x202A, 0x202E, 0x2060, 0x2066, 0x2069, 0x206A, 0x206F,
    0x2800, 0x3164, 0xE000, 0xFE00, 0xFE0F, 0xFEFF, 0xFFA0, 0xFFF9, 0xFFFF, 0x1D159, 0x1D173,
    0x13441, 0x13442, 0x16FE4, 0xE0001, 0xE0041, 0xE0100, 0xE01EF,
]  # fmt: skip


@pytest.mark.parametrize("code_point", HIDDEN_CODE_POINTS)
def test_character_that_cannot_be_seen_is_rejected(code_point: int) -> None:
    with pytest.raises(ValidationError, match="cannot be seen"):
        ADAPTER.validate_python(f"Kill it.{chr(code_point)}")


@pytest.mark.parametrize("text", ["", " ", "\n\t", "\u00a0\u3000", "\u0301"])
def test_text_needs_a_visible_character(text: str) -> None:
    with pytest.raises(ValidationError, match="no visible character"):
        ADAPTER.validate_python(text)


@pytest.mark.parametrize(
    "text",
    [
        "plain",
        "two\nlines\tand a tab",
        "Ti\u1ebfng Vi\u1ec7t",
        "Vie\u0323\u0302t",
        "\u4e2d\u6587",
        "\u2264 5%",
    ],
)
def test_ordinary_text_is_kept(text: str) -> None:
    assert ADAPTER.validate_python(text) == text


def test_marks_may_not_pile_up() -> None:
    assert ADAPTER.validate_python("a" + "\u0301" * MAX_STACKED_MARKS)
    with pytest.raises(ValidationError, match="marks"):
        ADAPTER.validate_python("a" + "\u0301" * (MAX_STACKED_MARKS + 1))


def test_text_length_is_bounded() -> None:
    assert ADAPTER.validate_python("a" * MAX_TEXT_LENGTH)
    with pytest.raises(ValidationError, match="at most"):
        ADAPTER.validate_python("a" * (MAX_TEXT_LENGTH + 1))
