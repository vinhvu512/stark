"""What both Claude Code adapters hand a session: a system prompt and one user message."""

from typing import NamedTuple


class Prompt(NamedTuple):
    system: str
    user: str
