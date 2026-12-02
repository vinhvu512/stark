"""The config files of each layer."""

import hashlib
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, cast

from arf.schemas.base import is_safe_path
from arf.schemas.config import ConfigLayer
from arf.schemas.toml import MAX_TOML_BYTES, Tables, to_toml_tables
from arf.schemas.violations import MAX_ERRORS, SchemaViolation, to_log_line

MAX_PATH_TEXT = 200
MAX_VENUE_FILE_BYTES = 16 * 1024 * 1024

SECTIONS_BY_LAYER: Mapping[ConfigLayer, frozenset[str]] = {
    ConfigLayer.DEFAULTS: frozenset(
        {"system", "budgets", "model_tiers", "router", "tasks", "ladder"}
    ),
    ConfigLayer.SYSTEM: frozenset({"system", "budgets", "ladder"}),
    ConfigLayer.ROLES: frozenset({"model_tiers", "router", "tasks"}),
    ConfigLayer.VENUE: frozenset({"venue"}),
    ConfigLayer.TASTE: frozenset({"taste"}),
}


class ConfigError(ValueError):
    """A config that cannot be used; each of `errors` is one printable line."""

    def __init__(self, errors: Iterable[str]) -> None:
        self.errors = tuple(errors)[:MAX_ERRORS]
        super().__init__("\n".join(self.errors))


class _UnusableFileError(Exception):
    """Why a file cannot be used."""


class ConfigFiles(NamedTuple):
    """One file per layer; only the defaults are required."""

    defaults: Path
    system: Path | None = None
    roles: Path | None = None
    venue: Path | None = None
    taste: Path | None = None
    contract: Path | None = None


class LayerTables(NamedTuple):
    """One parsed file; `sha256` is the hash of its bytes."""

    layer: ConfigLayer
    path: Path
    tables: Tables
    sha256: str


def read_layers(files: ConfigFiles) -> tuple[LayerTables, ...]:
    """Return the given layers, lowest priority first; raise ConfigError when one is unusable."""
    paths = cast("dict[str, Path | None]", files._asdict())
    return tuple(
        read_layer(ConfigLayer(name), path) for name, path in paths.items() if path is not None
    )


def read_layer(layer: ConfigLayer, path: Path) -> LayerTables:
    """Return one parsed layer; raise ConfigError when its file is unusable."""
    raw_toml = read_bounded_bytes(path, max_bytes=MAX_TOML_BYTES)
    try:
        tables = to_toml_tables(raw_toml)
    except SchemaViolation as violation:
        errors = violation.errors
    else:
        _assert_sections_allowed(layer, path, tables)
        if layer is ConfigLayer.VENUE:
            tables = _build_tables_with_hashes(path, tables)
        return LayerTables(layer, path, tables, hashlib.sha256(raw_toml).hexdigest())
    raise ConfigError(to_file_error_lines(path, errors))


def to_file_error_lines(path: Path, errors: Iterable[str]) -> tuple[str, ...]:
    """Prefix each error with its file; a long path loses its start, never its end or the error."""
    escaped_path = "".join(to_log_line(char) for char in str(path))
    return tuple(f"{escaped_path[-MAX_PATH_TEXT:]}: {to_log_line(error)}" for error in errors)


def _assert_sections_allowed(layer: ConfigLayer, path: Path, tables: Tables) -> None:
    if layer is ConfigLayer.CONTRACT:
        return
    foreign_sections = sorted(tables.keys() - SECTIONS_BY_LAYER[layer])
    if foreign_sections:
        errors = [f"{section}: a {layer} file cannot set this" for section in foreign_sections]
        raise ConfigError(to_file_error_lines(path, errors))


def _build_tables_with_hashes(path: Path, tables: Tables) -> Tables:
    venue = tables.get("venue")
    if not isinstance(venue, dict):
        return tables
    settings = cast("dict[str, Any]", venue)
    hashed = {
        name: _build_venue_file(path, name, settings[name])
        for name in ("template", "rubric")
        if name in settings
    }
    return {**tables, "venue": {**settings, **hashed}}


def _build_venue_file(venue_path: Path, name: str, raw_path: object) -> dict[str, str]:
    if not isinstance(raw_path, str) or not is_safe_path(raw_path):
        errors = [f"venue.{name}: must be a plain path next to the venue file"]
        raise ConfigError(to_file_error_lines(venue_path, errors))
    try:
        _assert_no_symlink(venue_path.parent, raw_path)
        content = _read_start(venue_path.parent / raw_path, max_bytes=MAX_VENUE_FILE_BYTES)
    except _UnusableFileError as error:
        problem = str(error)
    else:
        return {"path": raw_path, "sha256": hashlib.sha256(content).hexdigest()}
    raise ConfigError(to_file_error_lines(venue_path, [f"venue.{name}: {problem}"]))


def _assert_no_symlink(folder: Path, relative_path: str) -> None:
    target = folder / relative_path
    parts_inside = [part for part in (target, *target.parents) if part.is_relative_to(folder)]
    try:
        has_symlink = any(
            stat.S_ISLNK(part.lstat().st_mode) for part in parts_inside if part != folder
        )
    except OSError as error:
        problem = error.strerror or "unreadable"
    else:
        if not has_symlink:
            return
        problem = "is or goes through a symlink"
    raise _UnusableFileError(problem)


def read_bounded_bytes(path: Path, *, max_bytes: int) -> bytes:
    """Return the content of a regular file; raise ConfigError when it cannot be used."""
    try:
        return _read_start(path, max_bytes=max_bytes)
    except _UnusableFileError as error:
        problem = str(error)
    raise ConfigError(to_file_error_lines(path, [problem]))


def _read_start(path: Path, *, max_bytes: int) -> bytes:
    """Read one byte above the limit at most, so a huge file cannot fill memory."""
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise _UnusableFileError("not a file")
        with path.open("rb") as stream:
            content = stream.read(max_bytes + 1)
    except OSError as error:
        problem = error.strerror or "unreadable"
    except ValueError:
        problem = "not a valid path"
    else:
        if len(content) <= max_bytes:
            return content
        problem = f"longer than {max_bytes} bytes"
    raise _UnusableFileError(problem)
