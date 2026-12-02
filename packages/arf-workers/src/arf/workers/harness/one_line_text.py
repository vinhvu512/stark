"""Untrusted text cut down to one short printable line, for failure reasons and errors."""


def to_one_line(text: str, *, max_length: int) -> str:
    """Return `text` with unprintable characters as spaces, runs of spaces as one, then cut."""
    printable = "".join(char if char.isprintable() else " " for char in text)
    collapsed = " ".join(printable.split())
    return collapsed[:max_length].strip()
