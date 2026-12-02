from arf.control.config.layers import ConfigFiles, read_layers
from arf.control.config.merge import build_campaign_config
from arf.schemas.levels import FidelityLevel
from arf.schemas.tasks.task import Harness, ModelTier, TaskType


def test_defaults_cover_every_task_type_and_level(defaults_only: ConfigFiles) -> None:
    config = build_campaign_config(read_layers(defaults_only))
    assert set(config.tasks) == set(TaskType)
    assert set(config.ladder) == set(FidelityLevel)


def test_defaults_use_one_family_and_no_money_limit(defaults_only: ConfigFiles) -> None:
    config = build_campaign_config(read_layers(defaults_only))
    assert {tier.family for tier in config.model_tiers.values()} == {"anthropic"}
    assert set(config.model_tiers) == {ModelTier.STRONG, ModelTier.MID}
    assert config.budgets.llm_usd is None
    assert config.budgets.stop_share == 0.8


def test_default_task_without_an_llm_is_tuning(defaults_only: ConfigFiles) -> None:
    config = build_campaign_config(read_layers(defaults_only))
    harness_by_type = {name: settings.routing.harness for name, settings in config.tasks.items()}
    assert {name for name, harness in harness_by_type.items() if harness is Harness.NONE} == {
        TaskType.HYPERPARAMETER_TUNING
    }


def test_every_shipped_file_merges(shipped_files: ConfigFiles) -> None:
    config = build_campaign_config(read_layers(shipped_files))
    assert set(config.provenance) == {"defaults", "venue", "taste", "contract"}
