from pathlib import Path

from arf.schemas.repo_json_schema import (
    GENERATED_FOLDER,
    build_repo_json_schemas,
    save_repo_json_schemas,
)


def test_committed_schema_files_match_the_models() -> None:
    for name, content in build_repo_json_schemas().items():
        assert (GENERATED_FOLDER / name).read_text(encoding="utf-8") == content, (
            "stale schema file; run: uv run python -m arf.schemas.repo_json_schema"
        )


def test_saved_files_hold_the_built_schemas(tmp_path: Path) -> None:
    save_repo_json_schemas(tmp_path / "new")
    for name, content in build_repo_json_schemas().items():
        assert (tmp_path / "new" / name).read_text(encoding="utf-8") == content
