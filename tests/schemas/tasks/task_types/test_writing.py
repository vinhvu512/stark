from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import TaskResult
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


def test_repeated_section_path_is_rejected(check_result: Callable[..., TaskResult]) -> None:
    with pytest.raises(SchemaViolation, match="section_paths"):
        check_result(
            "writing",
            {"output.section_paths": ["paper/sections/method.tex", "paper/sections/method.tex"]},
        )
