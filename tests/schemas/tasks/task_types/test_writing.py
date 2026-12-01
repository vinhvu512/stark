from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"output.claims.0.evidence": []}, "evidence"),
        (
            {
                "output.claims": [
                    {
                        "claim_id": "claim-01",
                        "text": "t",
                        "evidence": [{"kind": "run", "run_id": "r"}],
                    },
                    {
                        "claim_id": "claim-01",
                        "text": "t",
                        "evidence": [{"kind": "run", "run_id": "r"}],
                    },
                ]
            },
            "claims",
        ),
        ({"files": []}, "method.tex"),
        ({"output.claims.0.evidence.1.path": "../x"}, "path"),
    ],
)
def test_broken_writing_result_is_rejected(
    check_result: Callable[..., TaskResult], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_result("writing", edits)


@pytest.mark.parametrize(
    ("repeated", "other"),
    [
        ({"section": "method", "path": "paper/sections/method.tex"}, {"section": "results"}),
        ({"section": "method", "path": "paper/sections/method.tex"}, {"path": "paper/b.tex"}),
    ],
)
def test_repeated_section_or_path_is_rejected(
    check_result: Callable[..., TaskResult], repeated: dict[str, str], other: dict[str, str]
) -> None:
    with pytest.raises(SchemaViolation, match="written_sections: .* more than once"):
        check_result("writing", {"output.written_sections": [repeated, {**repeated, **other}]})


def test_requested_section_that_is_missing_is_rejected(
    check_result: Callable[..., TaskResult],
) -> None:
    with pytest.raises(SchemaViolation, match="written_sections: differs"):
        check_result("writing", {}, task_edits={"input.sections": ["method", "results"]})


def test_section_not_requested_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="written_sections: differs"):
        check_result("writing", {"output.written_sections.0.section": "results"})


def test_empty_section_list_is_rejected(
    check_task: Callable[..., Task], check_result: Callable[..., TaskResult]
) -> None:
    with pytest.raises(SchemaViolation, match="sections"):
        check_task("writing", {"input.sections": []})
    with pytest.raises(SchemaViolation, match="written_sections: .* at least 1"):
        check_result("writing", {"output.written_sections": []})


def test_repeated_requested_section_is_rejected(check_task: Callable[..., Task]) -> None:
    with pytest.raises(SchemaViolation, match="sections"):
        check_task("writing", {"input.sections": ["method", "method"]})
