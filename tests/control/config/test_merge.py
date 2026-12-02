import shutil
from pathlib import Path

import pytest

from arf.control.config.layers import ConfigError, ConfigFiles, LayerTables, read_layer, read_layers
from arf.control.config.merge import build_campaign_config, build_config_with_contract
from arf.control.config.merged_file import to_merged_json
from arf.schemas.config import CampaignConfig, ConfigLayer
from arf.schemas.levels import FidelityLevel
from arf.schemas.tasks.task import Harness, ModelTier, TaskType


def load(files: ConfigFiles) -> CampaignConfig:
    return build_campaign_config(read_layers(files))


def write(folder: Path, name: str, content: str) -> Path:
    path = folder / name
    path.write_text(content)
    return path


def write_contract(folder: Path, files: ConfigFiles, old: str, new: str) -> Path:
    assert files.contract is not None
    sample = files.contract.read_text()
    assert old in sample
    return write(folder, "contract.toml", sample.replace(old, new))


def test_config_loads_without_a_contract(defaults_only: ConfigFiles) -> None:
    config = load(defaults_only)
    assert (config.venue, config.taste, config.contract) == (None, None, None)
    assert set(config.provenance) == {"defaults"}


def test_higher_layers_override_lower_ones(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    system = write(
        tmp_path, "system.toml", "[budgets]\ngpu_hours = 70.0\n[ladder.probe]\nseeds = 4\n"
    )
    roles = write(tmp_path, "roles.toml", "[tasks.search_step.limits]\nmax_cost_usd = 12.0\n")
    without_contract = load(shipped_files._replace(system=system, roles=roles, contract=None))
    assert without_contract.budgets.gpu_hours == 70.0
    assert without_contract.ladder[FidelityLevel.PROBE].seeds == 4
    assert without_contract.tasks[TaskType.SEARCH_STEP].limits.max_cost_usd == 12.0
    assert without_contract.budgets.llm_tokens == 50_000_000

    with_contract = load(shipped_files._replace(system=system, roles=roles))
    assert with_contract.budgets.gpu_hours == 60.0
    assert with_contract.ladder[FidelityLevel.PROBE].seeds == 3
    assert with_contract.tasks[TaskType.SEARCH_STEP].limits.max_cost_usd == 15.0
    assert with_contract.tasks[TaskType.SEARCH_STEP].limits.max_tokens == 200_000


def test_layer_order_does_not_depend_on_the_order_given(shipped_files: ConfigFiles) -> None:
    layers = read_layers(shipped_files)
    reversed_config = build_campaign_config(tuple(reversed(layers)))
    assert to_merged_json(reversed_config) == to_merged_json(build_campaign_config(layers))


def test_arrays_replace_instead_of_adding(defaults_only: ConfigFiles, tmp_path: Path) -> None:
    roles = write(tmp_path, "roles.toml", '[tasks.intake.limits]\nallowed_tools = ["Read"]\n')
    config = load(defaults_only._replace(roles=roles))
    assert config.tasks[TaskType.INTAKE].limits.allowed_tools == ("Read",)


def test_roles_can_switch_audit_to_scripts_only(defaults_only: ConfigFiles, tmp_path: Path) -> None:
    roles = write(tmp_path, "roles.toml", '[tasks.audit.routing]\nharness = "none"\n')
    config = load(defaults_only._replace(roles=roles))
    assert config.tasks[TaskType.AUDIT].routing.harness is Harness.NONE


def test_roles_can_remove_level_routing(defaults_only: ConfigFiles, tmp_path: Path) -> None:
    roles = write(tmp_path, "roles.toml", "[tasks.search_step.levels]\n")
    config = load(defaults_only._replace(roles=roles))
    assert config.tasks[TaskType.SEARCH_STEP].levels == {}


def test_model_tier_is_replaced_whole(defaults_only: ConfigFiles, tmp_path: Path) -> None:
    roles = write(tmp_path, "roles.toml", '[model_tiers.strong]\nfamily = "anthropic"\n')
    with pytest.raises(ConfigError, match=r"roles\.toml: model_tiers\.strong\.models"):
        load(defaults_only._replace(roles=roles))
    roles.write_text('[model_tiers.strong]\nfamily = "anthropic"\nmodels = ["claude-fable-5-2"]\n')
    config = load(defaults_only._replace(roles=roles))
    assert config.model_tiers[ModelTier.STRONG].models == ("claude-fable-5-2",)
    assert ModelTier.MID in config.model_tiers


def test_tier_holds_one_model(defaults_only: ConfigFiles, tmp_path: Path) -> None:
    roles = write(
        tmp_path, "roles.toml", '[model_tiers.mid]\nfamily = "anthropic"\nmodels = ["a", "b"]\n'
    )
    with pytest.raises(ConfigError, match=r"roles\.toml: model_tiers\.mid\.models"):
        load(defaults_only._replace(roles=roles))


def test_harness_that_cannot_serve_a_family_is_refused(
    defaults_only: ConfigFiles, tmp_path: Path
) -> None:
    roles = write(
        tmp_path, "roles.toml", '[model_tiers.mid]\nfamily = "openai"\nmodels = ["gpt-x"]\n'
    )
    with pytest.raises(ConfigError, match=r"roles\.toml: tasks\.tournament and "):
        load(defaults_only._replace(roles=roles))


def test_bad_value_cannot_hide_under_a_higher_layer(
    shipped_files: ConfigFiles, tmp_path: Path
) -> None:
    system = write(tmp_path, "system.toml", "[budgets]\ngpu_hours = -1.0\n")
    with pytest.raises(ConfigError, match=r"system\.toml: budgets\.gpu_hours: "):
        load(shipped_files._replace(system=system))


def test_unknown_field_names_its_file(defaults_only: ConfigFiles, tmp_path: Path) -> None:
    system = write(tmp_path, "system.toml", "[budgets]\nsurprise = 1\n")
    with pytest.raises(ConfigError, match=r"system\.toml: budgets\.surprise: "):
        load(defaults_only._replace(system=system))


def test_broken_contract_names_its_file(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    contract = write_contract(tmp_path, shipped_files, 'tier = "B"', 'tier = "D"')
    with pytest.raises(ConfigError, match=r"contract\.toml: target\.tier: "):
        load(shipped_files._replace(contract=contract))


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ("[overrides.router]\nrequire_different_family = false", "router"),
        ('[overrides.tasks.search_step.routing]\nharness = "none"', "routing"),
        ("[overrides.tasks.writing]\nallowed_tools = []", "allowed_tools"),
        ("[overrides.system.ceilings]\nllm_tokens = 1", "system"),
        ('[overrides.model_tiers.mid]\nfamily = "x"', "model_tiers"),
    ],
)
def test_contract_cannot_override_what_it_does_not_own(
    shipped_files: ConfigFiles, tmp_path: Path, override: str, field: str
) -> None:
    assert shipped_files.contract is not None
    content = f"{shipped_files.contract.read_text()}\n{override}\n"
    contract = write(tmp_path, "contract.toml", content)
    with pytest.raises(ConfigError, match=rf"contract\.toml: overrides\.[a-z_.]*{field}"):
        load(shipped_files._replace(contract=contract))


def test_contract_cannot_lift_the_stop_share(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    contract = write_contract(
        tmp_path, shipped_files, "gpu_hours = 60.0", "gpu_hours = 60.0\nstop_share = 1.0"
    )
    with pytest.raises(ConfigError, match="stop_share"):
        load(shipped_files._replace(contract=contract))


def test_contract_cannot_go_above_the_ceilings(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    system = write(tmp_path, "system.toml", "[system.ceilings]\ngpu_hours = 100.0\n")
    contract = write_contract(tmp_path, shipped_files, "gpu_hours = 60.0", "gpu_hours = 101.0")
    with pytest.raises(ConfigError) as caught:
        load(shipped_files._replace(system=system, contract=contract))
    problem = "budgets.gpu_hours and system.ceilings.gpu_hours: is above the ceiling"
    assert caught.value.errors == (f"{system}: {problem}", f"{contract}: {problem}")


def test_shares_are_only_compared_once_every_layer_is_merged(
    shipped_files: ConfigFiles, tmp_path: Path
) -> None:
    system = write(tmp_path, "system.toml", "[budgets]\nfalse_kill_check_share = 0.75\n")
    contract = write_contract(
        tmp_path, shipped_files, "gpu_hours = 60.0", "gpu_hours = 60.0\nexploration_share = 0.2"
    )
    config = load(shipped_files._replace(system=system, contract=contract))
    assert config.budgets.exploration_share == 0.2
    with pytest.raises(ConfigError, match="add up to more than 1"):
        load(shipped_files._replace(system=system))


def test_contract_and_operator_values_are_both_kept(shipped_files: ConfigFiles) -> None:
    config = load(shipped_files)
    assert config.contract is not None and config.venue is not None and config.taste is not None
    assert str(config.contract.target.deadline) == "2027-02-15"
    assert str(config.venue.deadline) == "2027-03-01"
    assert config.contract.taste.ruled_out == ("Pure hyperparameter tuning",)
    assert len(config.taste.ruled_out) == 2


def test_empty_contract_list_stays_empty(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    contract = write_contract(
        tmp_path, shipped_files, 'ruled_out = ["Pure hyperparameter tuning"]\n', ""
    )
    config = load(shipped_files._replace(contract=contract))
    assert config.contract is not None and config.taste is not None
    assert (config.contract.taste.ruled_out, len(config.taste.ruled_out)) == ((), 2)


def test_contract_keeps_the_overrides_it_approved(shipped_files: ConfigFiles) -> None:
    config = load(shipped_files)
    assert config.contract is not None
    overrides = config.contract.overrides
    assert overrides.tasks[TaskType.SEARCH_STEP].max_cost_usd == 15.0
    assert overrides.ladder[FidelityLevel.PROBE].seeds == 3


def test_provenance_is_the_hash_of_every_layer(shipped_files: ConfigFiles) -> None:
    layers = read_layers(shipped_files)
    expected = {layer.layer: layer.sha256 for layer in layers}
    assert load(shipped_files).provenance == expected
    assert len(set(expected.values())) == 4


def test_contract_may_set_every_override(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    contract = write_contract(
        tmp_path,
        shipped_files,
        "gpu_hours = 60.0\n",
        "gpu_hours = 60.0\nllm_usd = 40.0\nfalse_kill_check_share = 0.1\n"
        "[overrides.tasks.writing]\nmax_wall_seconds = 60\nmax_turns = 7\nmax_tokens = 9\n"
        "[overrides.ladder.subset]\ndata_fraction = 0.5\nstep_budget = 8\n",
    )
    config = load(shipped_files._replace(contract=contract))
    limits = config.tasks[TaskType.WRITING].limits
    subset = config.ladder[FidelityLevel.SUBSET]
    assert (config.budgets.llm_usd, config.budgets.false_kill_check_share) == (40.0, 0.1)
    assert (limits.max_wall_seconds, limits.max_turns, limits.max_tokens) == (60, 7, 9)
    assert (subset.data_fraction, subset.step_budget) == (0.5, 8)


@pytest.mark.parametrize(
    ("override", "problem"),
    [
        ("[overrides.ladder.subset]\nstep_budget = 9007199254740991", "step_budget"),
        ("[overrides.ladder.subset]\nseeds = 9007199254740991", "seeds"),
        ("[overrides.tasks.writing]\nmax_turns = 9007199254740991", "max_turns"),
    ],
)
def test_contract_amounts_stay_within_the_ceilings(
    shipped_files: ConfigFiles, tmp_path: Path, override: str, problem: str
) -> None:
    assert shipped_files.contract is not None
    content = f"{shipped_files.contract.read_text()}\n{override}\n"
    contract = write(tmp_path, "contract.toml", content)
    with pytest.raises(ConfigError, match=rf"contract\.toml: .*{problem}: is above the ceiling"):
        load(shipped_files._replace(contract=contract))


def test_contract_cannot_switch_off_the_false_kill_check(
    shipped_files: ConfigFiles, tmp_path: Path
) -> None:
    contract = write_contract(
        tmp_path,
        shipped_files,
        "gpu_hours = 60.0",
        "gpu_hours = 60.0\nfalse_kill_check_share = 5e-324",
    )
    with pytest.raises(ConfigError, match="below the minimum"):
        load(shipped_files._replace(contract=contract))


def test_estimate_conflict_names_the_contract(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    contract = write_contract(tmp_path, shipped_files, "gpu_hours = 10.0", "gpu_hours = 61.0")
    with pytest.raises(ConfigError, match=r"contract\.toml: contract\.resources\.estimate"):
        load(shipped_files._replace(contract=contract))


def test_estimate_above_a_budget_of_another_file_names_both(
    shipped_files: ConfigFiles, tmp_path: Path
) -> None:
    system = write(tmp_path, "system.toml", "[budgets]\nllm_usd = 10.0\n")
    with pytest.raises(ConfigError) as caught:
        load(shipped_files._replace(system=system))
    named_files = {line.split(": contract.resources")[0] for line in caught.value.errors}
    assert named_files == {str(system), str(shipped_files.contract)}


def test_overridden_value_does_not_blame_its_file(
    shipped_files: ConfigFiles, tmp_path: Path
) -> None:
    contract = write_contract(tmp_path, shipped_files, "tokens = 600_000", "tokens = 60_000_000")
    with pytest.raises(ConfigError) as caught:
        load(shipped_files._replace(contract=contract))
    assert [line.split(": ")[0] for line in caught.value.errors] == [str(contract)]


def test_layer_is_given_once(shipped_files: ConfigFiles, defaults_only: ConfigFiles) -> None:
    layers = read_layers(shipped_files)
    with pytest.raises(ConfigError, match="venue: given more than once"):
        build_campaign_config([*layers, layers[1]])
    with pytest.raises(ConfigError, match="venue: given more than once"):
        build_config_with_contract(
            load(defaults_only), layers[3], added_layers=[layers[1], layers[1]]
        )


def test_partial_routing_is_not_mixed_with_a_lower_one(
    defaults_only: ConfigFiles, tmp_path: Path
) -> None:
    roles = write(tmp_path, "roles.toml", '[tasks.intake.routing]\neffort = "low"\n')
    with pytest.raises(ConfigError, match=r"tasks\.intake\.routing\.harness"):
        load(defaults_only._replace(roles=roles))


def test_missing_contract_deadline_comes_from_the_venue(
    shipped_files: ConfigFiles, tmp_path: Path
) -> None:
    contract = write_contract(tmp_path, shipped_files, "deadline = 2027-02-15\n", "")
    config = load(shipped_files._replace(contract=contract))
    assert config.contract is not None
    assert str(config.contract.target.deadline) == "2027-03-01"


def test_contract_needs_its_venue(shipped_files: ConfigFiles) -> None:
    with pytest.raises(ConfigError, match=r"contract\.target"):
        load(shipped_files._replace(venue=None, taste=None))


def read_contract(files: ConfigFiles) -> LayerTables:
    assert files.contract is not None
    return read_layer(ConfigLayer.CONTRACT, files.contract)


def test_contract_added_later_gives_the_same_config(shipped_files: ConfigFiles) -> None:
    saved = load(shipped_files._replace(contract=None))
    assert build_config_with_contract(saved, read_contract(shipped_files)) == load(shipped_files)


def test_venue_and_taste_may_arrive_with_the_contract(
    shipped_files: ConfigFiles, defaults_only: ConfigFiles
) -> None:
    _, *added_layers, contract = read_layers(shipped_files)
    config = build_config_with_contract(
        load(defaults_only), contract, added_layers=tuple(reversed(added_layers))
    )
    assert config == load(shipped_files)


def test_layer_edited_before_the_contract_changes_nothing(
    shipped_files: ConfigFiles, tmp_path: Path
) -> None:
    defaults = Path(shutil.copy(shipped_files.defaults, tmp_path / "defaults.toml"))
    files = shipped_files._replace(defaults=defaults)
    expected = load(files)
    saved = load(files._replace(contract=None))
    defaults.write_text("broken")
    assert build_config_with_contract(saved, read_contract(files)) == expected


def test_config_takes_one_contract(shipped_files: ConfigFiles) -> None:
    with pytest.raises(ConfigError, match="already has one"):
        build_config_with_contract(load(shipped_files), read_contract(shipped_files))


def test_only_a_missing_venue_or_taste_can_be_added(shipped_files: ConfigFiles) -> None:
    saved = load(shipped_files._replace(contract=None))
    defaults, venue, _, contract = read_layers(shipped_files)
    with pytest.raises(ConfigError, match="venue: this config already has one"):
        build_config_with_contract(saved, contract, added_layers=[venue])
    with pytest.raises(ConfigError, match="defaults: cannot be added"):
        build_config_with_contract(saved, contract, added_layers=[defaults])
    with pytest.raises(ConfigError, match="got a venue layer"):
        build_config_with_contract(saved, venue)


def test_layers_without_defaults_are_an_error(shipped_files: ConfigFiles) -> None:
    with pytest.raises(ConfigError) as caught:
        build_campaign_config(read_layers(shipped_files)[1:])
    assert caught.value.errors == ("defaults: required",)
    with pytest.raises(ConfigError, match="defaults: required"):
        build_campaign_config(())
