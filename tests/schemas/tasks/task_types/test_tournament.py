from collections.abc import Callable

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


def test_an_idea_cannot_meet_itself(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation, match="idea_b_id"):
        check_task("tournament", {"input.idea_b_id": "idea-01"})


def test_winner_must_be_a_compared_idea(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="winner_id"):
        check_result("tournament", {"output.winner_id": "idea-99"})


def test_either_idea_may_win(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result("tournament", {"output.winner_id": "idea-02"}).model_dump(mode="json")
    assert accepted["output"]["winner_id"] == "idea-02"
