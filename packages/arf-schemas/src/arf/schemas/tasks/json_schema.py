"""The JSON Schema files, for readers that do not install `arf`.

Regenerate them with `uv run python -m arf.schemas.tasks.json_schema`.
"""

import json
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from arf.schemas.base import SchemaModel
from arf.schemas.tasks.catalog import MODELS_BY_TASK_TYPE

GENERATED_FOLDER = Path(__file__).parent / "generated"


def build_json_schemas() -> dict[Path, str]:
    """Return each schema file's content by its path inside the generated folder."""
    contents_by_path: dict[Path, str] = {}
    for task_type, models in MODELS_BY_TASK_TYPE.items():
        folder = Path(task_type)
        contents_by_path[folder / "task.schema.json"] = to_json_schema(models.task)
        contents_by_path[folder / "result.schema.json"] = to_json_schema(models.task_result)
    return contents_by_path


def save_json_schemas(target_folder: Path) -> None:
    """Write every schema file under `target_folder` and remove the ones no type has anymore."""
    json_schemas = build_json_schemas()
    for existing_path in target_folder.rglob("*.schema.json"):
        if existing_path.relative_to(target_folder) not in json_schemas:
            existing_path.unlink()
    for relative_path, content in json_schemas.items():
        file_path = target_folder / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")


def to_json_schema(model: type[SchemaModel]) -> str:
    """Return the content of the schema file of `model`."""
    return to_adapter_json_schema(TypeAdapter(model))


def to_adapter_json_schema(adapter: TypeAdapter[Any]) -> str:
    """Return the content of the schema file of any type, such as a union of models."""
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **adapter.json_schema(),
    }
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    save_json_schemas(GENERATED_FOLDER)
