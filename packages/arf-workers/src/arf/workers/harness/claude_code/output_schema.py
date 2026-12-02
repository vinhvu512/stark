"""The JSON Schema Claude Code is given for a task's structured answer."""

from typing import Any, cast, get_args

from pydantic import create_model

from arf.schemas.base import SchemaModel
from arf.schemas.references import EvidenceRef
from arf.schemas.tasks.catalog import MODELS_BY_TASK_TYPE
from arf.schemas.tasks.task import TaskType

# Claude Code checks schemas in Ajv's strict mode, which refuses `discriminator`; the `oneOf`
# around it still says the same.
REFUSED_KEYWORDS = frozenset({"discriminator"})
NAMED_SUBSCHEMAS = frozenset({"properties", "$defs", "patternProperties"})


def build_output_schema(task_type: TaskType, *, has_evidence: bool = False) -> dict[str, Any]:
    """Return the schema of `output`, or of `{output, evidence}` when `has_evidence` is set."""
    output_model = _get_output_model(task_type)
    if not has_evidence:
        return _to_strict_schema(output_model.model_json_schema())
    answer_model = create_model(
        f"{output_model.__name__}Answer",
        __base__=SchemaModel,
        output=(output_model, ...),
        evidence=(tuple[EvidenceRef, ...], ...),
    )
    return _to_strict_schema(answer_model.model_json_schema())


def _get_output_model(task_type: TaskType) -> type[SchemaModel]:
    output_field = MODELS_BY_TASK_TYPE[task_type].task_result.model_fields["output"]
    output_model, _ = get_args(output_field.annotation)
    return output_model


def _to_strict_schema(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_to_strict_schema(subschema) for subschema in cast(list[Any], schema)]
    if not isinstance(schema, dict):
        return schema
    return {
        keyword: _to_strict_named(subschema)
        if keyword in NAMED_SUBSCHEMAS
        else _to_strict_schema(subschema)
        for keyword, subschema in cast(dict[str, Any], schema).items()
        if keyword not in REFUSED_KEYWORDS
    }


def _to_strict_named(subschemas: dict[str, Any]) -> dict[str, Any]:
    """Keys here are field or definition names, which may be anything, even "discriminator"."""
    return {name: _to_strict_schema(subschema) for name, subschema in subschemas.items()}
