"""Rules a new Ledger entry must keep against the entries before it."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import assert_never

from arf.schemas.ledger import (
    DirectionOpened,
    IdeaDropped,
    IdeaKey,
    IdeaRecorded,
    KillVerdictRecorded,
    LedgerEntry,
)
from arf.schemas.tasks.task_types.kill_review import KillVerdict


class LedgerRuleError(ValueError):
    """Controller code built an entry the Ledger refuses: a bug, never worker input."""


@dataclass
class _LedgerState:
    recorded_ideas: set[IdeaKey] = field(default_factory=set[IdeaKey])
    opened_directions: set[str] = field(default_factory=set[str])
    killed_directions: set[str] = field(default_factory=set[str])

    def add_entry(self, entry: LedgerEntry) -> None:
        if isinstance(entry, IdeaRecorded):
            self.recorded_ideas.add(entry.to_key())
        elif isinstance(entry, DirectionOpened):
            self.opened_directions.add(entry.direction_id)
        elif isinstance(entry, KillVerdictRecorded) and entry.verdict is KillVerdict.KILL:
            self.killed_directions.add(entry.direction_id)


def assert_ledger_rules(saved: Sequence[LedgerEntry], new: Sequence[LedgerEntry]) -> None:
    """Raise LedgerRuleError naming the first `new` entry that breaks a rule, in order."""
    state = _LedgerState()
    for entry in saved:
        state.add_entry(entry)
    for number, entry in enumerate(new, start=1):
        problem = _find_rule_problem(state, entry)
        if problem is not None:
            raise LedgerRuleError(f"new entry {number} ({entry.kind}): {problem}")
        state.add_entry(entry)


def _find_rule_problem(state: _LedgerState, entry: LedgerEntry) -> str | None:
    match entry:
        case IdeaRecorded():
            return "idea already recorded" if entry.to_key() in state.recorded_ideas else None
        case IdeaDropped():
            unknown = [key for key in (entry.idea, entry.duplicate_of) if key is not None]
            missing = [key for key in unknown if key not in state.recorded_ideas]
            return f"idea not recorded: {missing[0]}" if missing else None
        case DirectionOpened():
            if entry.idea not in state.recorded_ideas:
                return f"idea not recorded: {entry.idea}"
            is_opened = entry.direction_id in state.opened_directions
            return "direction already opened" if is_opened else None
        case KillVerdictRecorded():
            if entry.direction_id not in state.opened_directions:
                return "direction never opened"
            is_killed = entry.direction_id in state.killed_directions
            return "direction already killed; a kill is final" if is_killed else None
        case _:
            assert_never(entry)
