import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from arf.schemas.base import SAFE_PATH_PATTERN
from arf.schemas.tasks.json_schema import (
    GENERATED_FOLDER,
    build_json_schemas,
    save_json_schemas,
)


def read_contents(folder: Path) -> dict[Path, str]:
    return {
        path.relative_to(folder): path.read_text(encoding="utf-8")
        for path in folder.rglob("*.json")
    }


def test_committed_schema_files_match_the_models() -> None:
    assert read_contents(GENERATED_FOLDER) == build_json_schemas(), (
        "stale schema files; run: uv run python -m arf.schemas.tasks.json_schema"
    )


def test_saved_files_hold_the_built_schemas(tmp_path: Path) -> None:
    save_json_schemas(tmp_path)
    assert read_contents(tmp_path) == build_json_schemas()


def test_saving_removes_the_files_of_a_dropped_type(tmp_path: Path) -> None:
    stale_path = tmp_path / "dropped_type" / "task.schema.json"
    stale_path.parent.mkdir()
    stale_path.write_text("{}")
    save_json_schemas(tmp_path)
    assert not stale_path.exists()


def find_path_properties(schema: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for definition in [schema, *schema["$defs"].values()]:
        for name, field in definition.get("properties", {}).items():
            if name == "path" or name.endswith("_path"):
                yield name, field
            if name.endswith("_paths") or name == "input_files":
                yield name, field["items"]


def test_every_path_field_carries_the_safe_pattern() -> None:
    path_fields = [
        path_field
        for content in build_json_schemas().values()
        for path_field in find_path_properties(json.loads(content))
    ]
    unsafe_names = {
        name for name, field in path_fields if field.get("pattern") != SAFE_PATH_PATTERN.pattern
    }
    assert len(path_fields) > 50
    assert unsafe_names == set()
