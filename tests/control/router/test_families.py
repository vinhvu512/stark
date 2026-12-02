import json
from pathlib import Path

import pytest

from arf.control.config.layers import ConfigError
from arf.control.config.merged_file import read_merged_config, to_merged_json
from arf.control.router.families import CHECKED_TASK_TYPES, find_family_conflicts
from arf.schemas.config import CampaignConfig
from arf.schemas.tasks.task import ModelTier, TaskType

from .conftest import SECOND_FAMILY_ROLES, LoadRoles

SWITCH_ON = "[router]\nrequire_different_family = true\n"


def test_switch_off_checks_nothing(defaults_config: CampaignConfig) -> None:
    assert not defaults_config.router.require_different_family
    assert find_family_conflicts(defaults_config) == ()


def test_switch_on_with_one_family_refuses_to_load(load_roles: LoadRoles, roles_path: Path) -> None:
    with pytest.raises(ConfigError) as raised:
        load_roles(SWITCH_ON)
    assert (
        f"{roles_path}: router.require_different_family and model_tiers: "
        "needs at least two model families, found 1"
    ) in raised.value.errors


def test_saved_config_with_switch_on_and_one_family_refuses_to_load(
    defaults_config: CampaignConfig, tmp_path: Path
) -> None:
    tables = json.loads(to_merged_json(defaults_config))
    tables["router"]["require_different_family"] = True
    path = tmp_path / "config.json"
    path.write_text(json.dumps(tables))
    with pytest.raises(ConfigError, match=r"config\.json: router\.require_different_family and "):
        read_merged_config(path)


def test_checking_roles_on_a_second_family_load(load_roles: LoadRoles) -> None:
    config = load_roles(SECOND_FAMILY_ROLES)
    assert config.router.require_different_family
    assert find_family_conflicts(config) == ()


def test_checker_on_the_family_it_checks_refuses_to_load(
    load_roles: LoadRoles, roles_path: Path
) -> None:
    holdout_on_strong = (
        '\n[tasks.holdout_review.routing]\nharness = "claude_code"\n'
        'model_tier = "strong"\neffort = "high"\n'
    )
    roles = SECOND_FAMILY_ROLES.split("[tasks.holdout_review.routing]")[0] + holdout_on_strong
    with pytest.raises(ConfigError) as raised:
        load_roles(roles)
    named_lines = [line for line in raised.value.errors if line.startswith(f"{roles_path}: ")]
    assert {line.split(": ")[-1] for line in named_lines} == {
        "holdout_review checks internal_review with the same family ['anthropic']",
        "holdout_review checks writing with the same family ['anthropic']",
    }
    # The tier is listed too, so a layer that only changed a family is named.
    assert all(" and model_tiers.strong: " in line for line in named_lines)


def test_one_model_in_two_tiers_of_one_family_loads(load_roles: LoadRoles) -> None:
    roles = (
        SECOND_FAMILY_ROLES
        + '\n[model_tiers.mid]\nfamily = "anthropic"\nmodels = ["claude-opus-5-5"]\n'
    )
    config = load_roles(roles)
    assert config.model_tiers[ModelTier.MID].models == config.model_tiers[ModelTier.STRONG].models


def test_one_model_under_two_family_names_refuses_to_load(load_roles: LoadRoles) -> None:
    roles = SECOND_FAMILY_ROLES.replace('"alt-family-model"', '"claude-opus-5-5"')
    with pytest.raises(ConfigError, match="model 'claude-opus-5-5' is listed under two families"):
        load_roles(roles)


def test_every_pair_names_task_types_that_call_an_llm() -> None:
    checked_types = {checked for pair in CHECKED_TASK_TYPES.values() for checked in pair}
    assert TaskType.HYPERPARAMETER_TUNING not in {*CHECKED_TASK_TYPES, *checked_types}
