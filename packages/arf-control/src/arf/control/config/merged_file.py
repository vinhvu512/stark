"""The one file that holds a campaign's merged config."""

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, cast

from arf.control.config.layers import ConfigError, read_bounded_bytes, to_file_error_lines
from arf.control.config.merge import find_campaign_conflicts
from arf.schemas.config import SCHEMA_VERSION, CampaignConfig
from arf.schemas.violations import SchemaViolation, to_validated_model

FILE_MODE = 0o644
MAX_MERGED_BYTES = 16 * 1024 * 1024


def to_merged_json(config: CampaignConfig) -> str:
    """Return the file content; the same config always gives the same text."""
    tables = config.model_dump(mode="json")
    return json.dumps(tables, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def save_merged_config(config: CampaignConfig, path: Path) -> None:
    """Write `path` whole or not at all; raise OSError when it cannot be written."""
    content = to_merged_json(config).encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), FILE_MODE)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        Path(temporary_name).replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary_name)
        raise
    _sync_folder(path.parent)


def read_merged_config(path: Path) -> CampaignConfig:
    """Return the saved config; raise ConfigError when it cannot be used."""
    raw_json = read_bounded_bytes(path, max_bytes=MAX_MERGED_BYTES)
    try:
        return _to_checked_config(raw_json)
    except SchemaViolation as violation:
        errors = violation.errors
    raise ConfigError(to_file_error_lines(path, errors))


def _to_checked_config(raw_json: bytes) -> CampaignConfig:
    version = _find_schema_version(raw_json)
    # True and 1.0 equal 1 in Python.
    if type(version) is not int or version != SCHEMA_VERSION:
        raise SchemaViolation((f"schema_version: {version!r}, this code reads {SCHEMA_VERSION}",))
    config = to_validated_model(CampaignConfig, raw_json)
    conflict_lines = tuple(conflict.to_line() for conflict in find_campaign_conflicts(config))
    if conflict_lines:
        raise SchemaViolation(conflict_lines)
    return config


def _find_schema_version(raw_json: bytes) -> object:
    try:
        tables = json.loads(raw_json)
    except (ValueError, RecursionError):
        problem = "not valid JSON"
    else:
        return (
            cast("dict[str, Any]", tables).get("schema_version")
            if isinstance(tables, dict)
            else None
        )
    raise SchemaViolation((f"file: {problem}",))


def _sync_folder(folder: Path) -> None:
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
