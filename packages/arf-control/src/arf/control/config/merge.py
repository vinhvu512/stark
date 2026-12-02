"""Merges config layers into one checked config."""

from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, cast

from arf.control.config.layers import ConfigError, LayerTables, to_file_error_lines
from arf.control.router.families import find_family_conflicts
from arf.schemas.config import (
    SCHEMA_VERSION,
    CampaignConfig,
    ConfigConflict,
    ConfigLayer,
    find_config_conflicts,
)
from arf.schemas.contract import Contract, ContractOverrides
from arf.schemas.toml import Tables, to_validated_tables
from arf.schemas.violations import SchemaViolation

# TOML cannot remove an inherited key, so these tables replace the lower one whole.
WHOLE_TABLES = frozenset({"routing", "levels"})
WHOLE_TABLE_SECTIONS = frozenset({"model_tiers"})


def build_campaign_config(layers: Sequence[LayerTables]) -> CampaignConfig:
    """Merge `layers` in the order given by `ConfigLayer`; raise ConfigError when one is wrong."""
    ordered_layers = _to_ordered(layers)
    if not ordered_layers or ordered_layers[0].layer is not ConfigLayer.DEFAULTS:
        raise ConfigError(["defaults: required"])
    tables: Tables = {"schema_version": SCHEMA_VERSION, "provenance": {}}
    return _build_checked_config(tables, ordered_layers)


def build_config_with_contract(
    config: CampaignConfig, contract: LayerTables, *, added_layers: Sequence[LayerTables] = ()
) -> CampaignConfig:
    """Add the approved contract, and a venue or taste not set before, to a saved config."""
    if config.contract is not None:
        raise ConfigError(["contract: this config already has one"])
    if contract.layer is not ConfigLayer.CONTRACT:
        raise ConfigError([f"contract: got a {contract.layer} layer"])
    for layer in added_layers:
        _assert_layer_can_be_added(config, layer)
    ordered_layers = _to_ordered(added_layers)
    return _build_checked_config(config.model_dump(mode="json"), [*ordered_layers, contract])


def find_campaign_conflicts(config: CampaignConfig) -> tuple[ConfigConflict, ...]:
    """Return every rule that spans sections, the Router's family rule included."""
    return (*find_config_conflicts(config), *find_family_conflicts(config))


def _to_ordered(layers: Sequence[LayerTables]) -> list[LayerTables]:
    for layer, count in Counter(layer.layer for layer in layers).items():
        if count > 1:
            raise ConfigError([f"{layer}: given more than once"])
    return sorted(layers, key=lambda layer: list(ConfigLayer).index(layer.layer))


def _build_merged_tables(
    lower: Tables, higher: Tables, *, should_replace_children: bool = False
) -> Tables:
    """Tables merge key by key; every other value is replaced."""
    merged = dict(lower)
    for key, new_value in higher.items():
        old_value = merged.get(key)
        has_two_tables = isinstance(old_value, dict) and isinstance(new_value, dict)
        if not has_two_tables or should_replace_children or key in WHOLE_TABLES:
            merged[key] = new_value
            continue
        merged[key] = _build_merged_tables(
            cast("Tables", old_value),
            cast("Tables", new_value),
            should_replace_children=key in WHOLE_TABLE_SECTIONS,
        )
    return merged


def _build_checked_config(base_tables: Tables, layers: Sequence[LayerTables]) -> CampaignConfig:
    tables = base_tables
    config: CampaignConfig | None = None
    for layer in layers:
        tables = _build_tables_with_layer(tables, layer)
        config = _to_config(tables, layer.path)
    if config is None:
        raise ConfigError(["contract: required"])
    final_config = _to_effective(config)
    conflicts = find_campaign_conflicts(final_config)
    if conflicts:
        raise ConfigError(_to_conflict_lines(conflicts, layers))
    return final_config


def _build_tables_with_layer(tables: Tables, layer: LayerTables) -> Tables:
    provenance = {**tables["provenance"], layer.layer.value: layer.sha256}
    tables = {**tables, "provenance": provenance}
    if layer.layer is not ConfigLayer.CONTRACT:
        return _build_merged_tables(tables, layer.tables)
    contract = _to_contract(layer)
    merged = _build_merged_tables(tables, _to_override_tables(contract.overrides))
    return {**merged, "contract": contract.model_dump(mode="json")}


def _to_override_tables(overrides: ContractOverrides) -> Tables:
    override_tables = overrides.model_dump(mode="json", exclude_none=True)
    limits_by_type = cast("dict[str, Tables]", override_tables["tasks"])
    tasks = {task_type: {"limits": limits} for task_type, limits in limits_by_type.items()}
    return {**override_tables, "tasks": tasks}


def _to_contract(layer: LayerTables) -> Contract:
    try:
        return to_validated_tables(Contract, layer.tables)
    except SchemaViolation as violation:
        errors = violation.errors
    raise ConfigError(to_file_error_lines(layer.path, errors))


def _to_config(tables: Tables, path: Path) -> CampaignConfig:
    try:
        return to_validated_tables(CampaignConfig, tables)
    except SchemaViolation as violation:
        errors = violation.errors
    raise ConfigError(to_file_error_lines(path, errors))


def _to_effective(config: CampaignConfig) -> CampaignConfig:
    """Give the contract the venue's deadline when it sets none."""
    if config.contract is None or config.venue is None:
        return config
    target = config.contract.target
    if target.deadline is not None:
        return config
    effective_target = target.model_copy(update={"deadline": config.venue.deadline})
    contract = config.contract.model_copy(update={"target": effective_target})
    return config.model_copy(update={"contract": contract})


def _assert_layer_can_be_added(config: CampaignConfig, layer: LayerTables) -> None:
    current_by_layer = {ConfigLayer.VENUE: config.venue, ConfigLayer.TASTE: config.taste}
    if layer.layer not in current_by_layer:
        raise ConfigError([f"{layer.layer}: cannot be added to a saved config"])
    if current_by_layer[layer.layer] is not None:
        raise ConfigError([f"{layer.layer}: this config already has one"])


def _to_conflict_lines(
    conflicts: Iterable[ConfigConflict], layers: Sequence[LayerTables]
) -> tuple[str, ...]:
    settables = [(layer.path, _to_settable(layer)) for layer in layers]
    lines: list[str] = []
    for conflict in conflicts:
        paths = {_find_effective_path(settables, section) for section in conflict.sections}
        named_paths = [path for path, _ in settables if path in paths] or [Path("saved config")]
        for path in named_paths:
            lines.extend(to_file_error_lines(path, [conflict.to_line()]))
    return tuple(lines)


def _find_effective_path(settables: Sequence[tuple[Path, Tables]], section: str) -> Path | None:
    """Return the last layer that set `section`: its value is the one in effect."""
    keys = section.split(".")
    setter_paths = [path for path, settable in settables if _has_set(settable, keys)]
    return setter_paths[-1] if setter_paths else None


def _to_settable(layer: LayerTables) -> Tables:
    if layer.layer is not ConfigLayer.CONTRACT:
        return layer.tables
    return {
        **_to_override_tables(_to_contract(layer).overrides),
        "contract": layer.tables,
    }


def _has_set(tables: Tables, keys: Sequence[str]) -> bool:
    node: Any = tables
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return False
        node = cast("Tables", node)[key]
    return True
