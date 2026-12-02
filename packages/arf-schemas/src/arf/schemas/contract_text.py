"""Text an LLM writes and a person approves, so nothing in it may be invisible to that person."""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, Field

MAX_TEXT_LENGTH = 4000
MAX_STACKED_MARKS = 4
LAYOUT_CHARACTERS = frozenset("\n\t")
# Control, format, surrogate, private, unassigned, line and paragraph separator.
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
# These render as nothing or as a blank, though their category says letter, mark or symbol.
BLANK_RANGES = (
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x2800, 0x2800),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFFA0, 0xFFA0),
    (0x13441, 0x13442),
    (0x16FE4, 0x16FE4),
    (0x1D159, 0x1D159),
    (0xE0100, 0xE01EF),
)


def _assert_text_visible(text: str) -> str:
    if any(_is_hidden(char) for char in text):
        raise ValueError("has a character that cannot be seen")
    if not any(unicodedata.category(char)[0] in "LNPS" for char in text):
        raise ValueError("has no visible character")
    if _has_stacked_marks(text):
        raise ValueError(f"has more than {MAX_STACKED_MARKS} marks on one character")
    return text


def _is_hidden(char: str) -> bool:
    if char in LAYOUT_CHARACTERS:
        return False
    is_blank = any(first <= ord(char) <= last for first, last in BLANK_RANGES)
    return is_blank or unicodedata.category(char) in HIDDEN_CATEGORIES


def _has_stacked_marks(text: str) -> bool:
    run_length = 0
    for char in text:
        run_length = run_length + 1 if unicodedata.category(char)[0] == "M" else 0
        if run_length > MAX_STACKED_MARKS:
            return True
    return False


ContractText = Annotated[
    str,
    Field(max_length=MAX_TEXT_LENGTH, description="No invisible characters."),
    AfterValidator(_assert_text_visible),
]
