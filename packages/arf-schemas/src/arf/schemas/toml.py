"""The check at the file boundary: raw TOML in, a valid model out."""

import json
import tomllib
from datetime import date, datetime, time
from typing import Any, cast

from arf.schemas.base import SchemaModel
from arf.schemas.violations import SchemaViolation, to_validated_model

MAX_TOML_BYTES = 64 * 1024
# Parsing takes quadratic time in the parts of a dotted key, and a key cannot span lines.
MAX_TOML_LINE_BYTES = 4 * 1024
MAX_TOML_DEPTH = 20
# Every line below a table header pays for the header's parts again.
MAX_TOML_HEADER_DOTS = 64
MAX_TOML_INTEGER = 2**63 - 1

type Tables = dict[str, Any]


def to_toml_tables(raw_toml: bytes) -> Tables:
    """Return the tables `raw_toml` holds, as JSON values; raise SchemaViolation otherwise."""
    if len(raw_toml) > MAX_TOML_BYTES:
        raise SchemaViolation((f"file: longer than {MAX_TOML_BYTES} bytes",))
    for line_number, line in enumerate(raw_toml.split(b"\n"), start=1):
        if len(line) > MAX_TOML_LINE_BYTES:
            raise SchemaViolation((f"line {line_number}: longer than {MAX_TOML_LINE_BYTES} bytes",))
        if line.lstrip().startswith(b"[") and line.count(b".") > MAX_TOML_HEADER_DOTS:
            raise SchemaViolation((f"line {line_number}: starts with '[' and has too many dots",))
    try:
        return _to_json_tables(tomllib.loads(raw_toml.decode("utf-8")), depth=1)
    except UnicodeDecodeError:
        problem = "not UTF-8"
    except RecursionError:
        problem = "nested too deeply"
    except ValueError as error:
        problem = str(error)
    raise SchemaViolation((f"file: {problem}",))


def to_validated_tables[ModelT: SchemaModel](model: type[ModelT], tables: Tables) -> ModelT:
    """Return the model `tables` hold; raise SchemaViolation when they break its schema.

    Validation goes through JSON: strict models take no Python list or plain string for a
    tuple or an enum.
    """
    return to_validated_model(model, json.dumps(tables))


def _to_json_tables(tables: Tables, *, depth: int) -> Tables:
    return {key: _to_json_node(node, depth=depth) for key, node in tables.items()}


def _to_json_node(node: object, *, depth: int) -> Any:
    if depth > MAX_TOML_DEPTH:
        raise ValueError(f"nested deeper than {MAX_TOML_DEPTH} levels")
    match node:
        case dict():
            return _to_json_tables(cast("Tables", node), depth=depth + 1)
        case list():
            return [_to_json_node(part, depth=depth + 1) for part in cast("list[object]", node)]
        case datetime() | time():
            raise ValueError("a time is not allowed, only a date like 2026-01-31")
        case date():
            return node.isoformat()
        case int() if abs(node) > MAX_TOML_INTEGER:
            raise ValueError("a whole number is too large")
        case _:
            return node
