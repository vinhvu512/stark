import pytest
from pydantic import TypeAdapter, model_validator

from arf.schemas.base import NonNegativeCount, SchemaModel
from arf.schemas.tasks import validation
from arf.schemas.violations import (
    MAX_ERROR_LENGTH,
    MAX_ERRORS,
    SchemaViolation,
    to_validated_json,
)


class Counted(SchemaModel):
    count: NonNegativeCount


def test_error_lines_are_bounded_and_printable() -> None:
    violation = SchemaViolation(("\x1b" + "a" * 1000,) * (MAX_ERRORS + 1))
    assert len(violation.errors) == MAX_ERRORS
    assert all(len(line) == MAX_ERROR_LENGTH and line.isprintable() for line in violation.errors)


def test_invalid_json_names_the_field_without_quoting_the_input() -> None:
    with pytest.raises(SchemaViolation) as caught:
        to_validated_json(TypeAdapter(Counted), '{"count": "secret-input"}')
    assert caught.value.errors[0].startswith("count: ")
    assert "secret-input" not in str(caught.value)
    assert caught.value.__context__ is None


def test_rule_on_a_whole_model_leads_with_its_field() -> None:
    class Checked(SchemaModel):
        count: NonNegativeCount

        @model_validator(mode="after")
        def assert_even(self) -> "Checked":
            if self.count % 2:
                raise ValueError("count: must be even")
            return self

    with pytest.raises(SchemaViolation) as caught:
        to_validated_json(TypeAdapter(Checked), '{"count": 1}')
    assert caught.value.errors == ("count: must be even",)


def test_task_boundary_raises_the_same_violation_class() -> None:
    assert validation.SchemaViolation is SchemaViolation
