from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"files": []}, "contract/contract.toml"),
        ({"output.underlying_problem": " "}, "underlying_problem"),
        ({"output.questions_for_user": ["Again?"]}, "questions_for_user"),
    ],
)
def test_broken_intake_result_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("intake", edits)


def test_first_pass_may_ask_questions(check_result: Callable[..., TaskResult]) -> None:
    accepted = check_result(
        "intake",
        {"output.questions_for_user": ["Which GPU?"]},
        task_edits={"input.user_answers": []},
    ).model_dump(mode="json")
    assert accepted["output"]["questions_for_user"] == ["Which GPU?"]
