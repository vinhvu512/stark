from typing import Any, cast

import pytest

from arf.schemas.tasks.task import TaskType
from arf.workers.harness.claude_code.output_schema import build_output_schema

# Keywords Ajv's strict mode accepts; a new one must be tried on Claude Code before it is added.
ALLOWED_KEYWORDS = frozenset(
    {
        "$defs",
        "$ref",
        "additionalProperties",
        "anyOf",
        "const",
        "default",
        "description",
        "enum",
        "exclusiveMaximum",
        "exclusiveMinimum",
        "items",
        "maxItems",
        "maxLength",
        "maximum",
        "minItems",
        "minLength",
        "minimum",
        "oneOf",
        "pattern",
        "properties",
        "required",
        "title",
        "type",
        "uniqueItems",
    }
)
NAMED_SUBSCHEMAS = frozenset({"properties", "$defs"})
VALUE_KEYWORDS = frozenset({"const", "default", "enum"})


def find_keywords(schema: Any) -> set[str]:
    if isinstance(schema, list):
        subschemas = cast(list[Any], schema)
        return set[str]().union(*(find_keywords(subschema) for subschema in subschemas))
    if not isinstance(schema, dict):
        return set()
    keywords_by_name = cast(dict[str, Any], schema)
    keywords = set(keywords_by_name)
    for keyword, subschema in keywords_by_name.items():
        if keyword in NAMED_SUBSCHEMAS:
            keywords |= find_keywords(list(cast(dict[str, Any], subschema).values()))
        elif keyword not in VALUE_KEYWORDS:
            keywords |= find_keywords(subschema)
    return keywords


@pytest.mark.parametrize("has_evidence", [False, True])
@pytest.mark.parametrize("task_type", TaskType)
def test_schema_uses_only_keywords_claude_code_accepts(
    task_type: TaskType, has_evidence: bool
) -> None:
    schema = build_output_schema(task_type, has_evidence=has_evidence)
    assert find_keywords(schema) <= ALLOWED_KEYWORDS


@pytest.mark.parametrize("task_type", TaskType)
def test_output_schema_describes_the_output_alone(task_type: TaskType) -> None:
    schema = build_output_schema(task_type)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert "task_id" not in schema["properties"]


def test_tournament_schema_asks_for_the_winner() -> None:
    assert build_output_schema(TaskType.TOURNAMENT)["required"] == ["winner_id", "rationale"]


def test_evidence_variant_keeps_every_definition_at_the_root() -> None:
    schema = build_output_schema(TaskType.WRITING, has_evidence=True)
    assert schema["required"] == ["output", "evidence"]
    assert "$defs" not in schema["properties"]["output"]
    references = {part for part in str(schema).split("'") if part.startswith("#/$defs/")}
    assert references
    assert {reference.removeprefix("#/$defs/") for reference in references} <= set(schema["$defs"])


def test_discriminator_is_removed_and_its_choice_kept() -> None:
    schema = build_output_schema(TaskType.WRITING, has_evidence=True)
    assert "discriminator" not in str(schema)
    assert "oneOf" in str(schema)
