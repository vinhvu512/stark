from typing import Any

import pytest

from arf.control.ledger.rules import LedgerRuleError, assert_ledger_rules
from arf.schemas.ledger import LedgerEntry

from .conftest import build_entry, build_opened, build_recorded, build_verdict

DUPLICATE = {"cause": "duplicate", "reason": "Same idea."}


def build_dropped(**fields: Any) -> LedgerEntry:
    idea = {"source_task_id": "task-003", "idea_id": "idea-01"}
    return build_entry("idea_dropped", **{"idea": idea, **DUPLICATE, **fields})


def test_entries_that_keep_every_rule_pass() -> None:
    assert_ledger_rules(
        [build_recorded(), build_recorded("task-004")],
        [build_opened(), build_verdict("keep"), build_verdict("kill")],
    )


def test_the_same_idea_id_from_two_tasks_is_two_ideas() -> None:
    assert_ledger_rules([build_recorded("task-003")], [build_recorded("task-004")])


@pytest.mark.parametrize(
    ("saved", "new", "problem"),
    [
        ([build_recorded()], [build_recorded()], "already recorded"),
        ([], [build_opened()], "idea not recorded"),
        ([build_recorded(), build_opened()], [build_opened()], "already opened"),
        ([build_recorded()], [build_verdict("kill")], "never opened"),
        (
            [build_recorded(), build_opened(), build_verdict("kill")],
            [build_verdict("keep")],
            "a kill is final",
        ),
    ],
)
def test_each_broken_rule_is_named(
    saved: list[LedgerEntry], new: list[LedgerEntry], problem: str
) -> None:
    with pytest.raises(LedgerRuleError, match=problem):
        assert_ledger_rules(saved, new)


def test_a_drop_names_recorded_ideas_only() -> None:
    other = {"source_task_id": "task-004", "idea_id": "idea-01"}
    with pytest.raises(LedgerRuleError, match="task-004"):
        assert_ledger_rules([build_recorded()], [build_dropped(duplicate_of=other)])
    assert_ledger_rules(
        [build_recorded(), build_recorded("task-004")], [build_dropped(duplicate_of=other)]
    )


def test_rules_see_earlier_entries_of_the_same_step() -> None:
    assert_ledger_rules([], [build_recorded(), build_opened(), build_verdict("kill")])
