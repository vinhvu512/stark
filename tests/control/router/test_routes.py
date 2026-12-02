import pytest

from arf.control.router.routes import resolve_route
from arf.schemas.config import CampaignConfig
from arf.schemas.levels import FidelityLevel
from arf.schemas.tasks.task import Effort, Harness, ModelTier, TaskType

LLM_TASK_TYPES = sorted(set(TaskType) - {TaskType.HYPERPARAMETER_TUNING})


@pytest.mark.parametrize("task_type", LLM_TASK_TYPES)
def test_every_llm_role_resolves_to_a_tier_and_its_model(
    defaults_config: CampaignConfig, task_type: TaskType
) -> None:
    route = resolve_route(defaults_config, task_type, fidelity_level=FidelityLevel.FULL)
    assert route.routing.model_tier is not None
    tier = defaults_config.model_tiers[route.routing.model_tier]
    assert route.model_choice is not None
    assert (route.model_choice.family, route.model_choice.model) == (tier.family, tier.models[0])
    assert route.limits == defaults_config.tasks[task_type].limits


def test_role_without_llm_gets_no_tier_and_no_model(defaults_config: CampaignConfig) -> None:
    route = resolve_route(defaults_config, TaskType.HYPERPARAMETER_TUNING)
    assert route.routing.harness is Harness.NONE
    assert (route.routing.model_tier, route.model_choice) == (None, None)


@pytest.mark.parametrize(
    ("fidelity_level", "failed_attempts", "model_tier", "effort"),
    [
        (FidelityLevel.PROBE, 0, ModelTier.MID, Effort.MEDIUM),
        (FidelityLevel.PROBE, 1, ModelTier.MID, Effort.MEDIUM),
        (FidelityLevel.PROBE, 2, ModelTier.STRONG, Effort.MEDIUM),
        (FidelityLevel.FULL, 0, ModelTier.STRONG, Effort.HIGH),
    ],
)
def test_search_step_follows_its_level_and_escalates_after_two_failures(
    defaults_config: CampaignConfig,
    fidelity_level: FidelityLevel,
    failed_attempts: int,
    model_tier: ModelTier,
    effort: Effort,
) -> None:
    route = resolve_route(
        defaults_config,
        TaskType.SEARCH_STEP,
        fidelity_level=fidelity_level,
        failed_attempts=failed_attempts,
    )
    assert (route.routing.model_tier, route.routing.effort) == (model_tier, effort)
    assert route.model_choice == defaults_config.model_tiers[model_tier].to_model_choice()


@pytest.mark.parametrize("task_type", TaskType)
@pytest.mark.parametrize("fidelity_level", FidelityLevel)
@pytest.mark.parametrize("failed_attempts", [0, 5])
def test_every_route_is_one_the_settings_allow(
    defaults_config: CampaignConfig,
    task_type: TaskType,
    fidelity_level: FidelityLevel,
    failed_attempts: int,
) -> None:
    route = resolve_route(
        defaults_config, task_type, fidelity_level=fidelity_level, failed_attempts=failed_attempts
    )
    assert route.routing in defaults_config.tasks[task_type].build_routings()


def test_level_routed_type_without_a_level_is_refused(defaults_config: CampaignConfig) -> None:
    with pytest.raises(ValueError, match="search_step routes by level"):
        resolve_route(defaults_config, TaskType.SEARCH_STEP)


def test_type_without_levels_needs_no_level(defaults_config: CampaignConfig) -> None:
    without_level = resolve_route(defaults_config, TaskType.TOURNAMENT)
    with_level = resolve_route(
        defaults_config, TaskType.TOURNAMENT, fidelity_level=FidelityLevel.PROBE
    )
    assert without_level == with_level


def test_negative_failure_count_is_refused(defaults_config: CampaignConfig) -> None:
    with pytest.raises(ValueError, match="failed_attempts"):
        resolve_route(
            defaults_config,
            TaskType.SEARCH_STEP,
            fidelity_level=FidelityLevel.PROBE,
            failed_attempts=-1,
        )
