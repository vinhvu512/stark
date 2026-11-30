from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"input.parent_version_id": "v000"}, "parent_version_id"),
        ({"input.step_kind": "fix"}, "parent_version_id"),
        ({"input.step_kind": "improve"}, "parent_version_id"),
    ],
)
def test_parent_must_match_step_kind(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("search_step", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.parent_version_id": "v000"}, "parent_version_id"),
        ({"files": []}, "versions/v001"),
        ({"output.code_path": "directions/dir-01/versions/v00"}, "nothing is proposed"),
    ],
)
def test_broken_search_step_result_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("search_step", edits)
