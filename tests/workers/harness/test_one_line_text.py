import pytest

from arf.workers.harness.one_line_text import to_one_line


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("plain words", "plain words"),
        ("one\ntwo\r\n\tthree", "one two three"),
        ("bell\x07and\x1b[31mcolour", "bell and [31mcolour"),
        ("  padded  ", "padded"),
        ("", ""),
    ],
)
def test_text_becomes_one_printable_line(text: str, line: str) -> None:
    assert to_one_line(text, max_length=100) == line


def test_line_is_cut_after_spaces_collapse_and_never_ends_in_a_space() -> None:
    assert to_one_line("ab    cd ef", max_length=6) == "ab cd"
