from collections.abc import Callable

import pytest

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    "input_files",
    [["paper/main.tex"], ["paper/main.tex", "venue/rubric.md", "ledger/ledger.json"]],
)
def test_reviewer_reads_exactly_the_paper_and_the_rubric(
    check_task: Callable[..., Task], input_files: list[str]
) -> None:
    with pytest.raises(SchemaViolation, match="exactly the paper and the rubric"):
        check_task("holdout_review", {"input_files": input_files})
