"""The different-family rule: a checking role uses another model family than the work it checks."""

from collections.abc import Iterable, Iterator, Mapping
from types import MappingProxyType

from arf.schemas.config import CampaignConfig, ConfigConflict
from arf.schemas.tasks.task import ModelTier, TaskType

SWITCH_SECTION = "router.require_different_family"
CHECKED_TASK_TYPES: Mapping[TaskType, tuple[TaskType, ...]] = MappingProxyType(
    {
        TaskType.REFUTATION_SCAN: (TaskType.IDEA_GENERATION,),
        TaskType.CONTRIBUTION_SCORING: (TaskType.IDEA_GENERATION,),
        TaskType.HOLDOUT_REVIEW: (TaskType.INTERNAL_REVIEW, TaskType.WRITING),
    }
)


def find_family_conflicts(config: CampaignConfig) -> tuple[ConfigConflict, ...]:
    """Return what breaks the rule; nothing while `router.require_different_family` is off."""
    if not config.router.require_different_family:
        return ()
    families = {settings.family for settings in config.model_tiers.values()}
    if len(families) < 2:
        problem = f"needs at least two model families, found {len(families)}"
        return (ConfigConflict((SWITCH_SECTION, "model_tiers"), problem),)
    return (*_find_shared_models(config), *_find_shared_families(config))


def _find_shared_models(config: CampaignConfig) -> Iterator[ConfigConflict]:
    """One model under two family names would pass the rule while checking itself."""
    tiers_by_model: dict[str, list[ModelTier]] = {}
    for model_tier, settings in config.model_tiers.items():
        tiers_by_model.setdefault(settings.models[0], []).append(model_tier)
    for model, model_tiers in tiers_by_model.items():
        if len(_build_families(config, model_tiers)) > 1:
            sections = (
                SWITCH_SECTION,
                *(f"model_tiers.{model_tier}" for model_tier in model_tiers),
            )
            yield ConfigConflict(sections, f"model {model!r} is listed under two families")


def _find_shared_families(config: CampaignConfig) -> Iterator[ConfigConflict]:
    pairs = (
        (checker, checked)
        for checker, checked_types in CHECKED_TASK_TYPES.items()
        for checked in checked_types
    )
    for checker, checked in pairs:
        checker_tiers = _build_tiers(config, checker)
        checked_tiers = _build_tiers(config, checked)
        shared = _build_families(config, checker_tiers) & _build_families(config, checked_tiers)
        if shared:
            tier_sections = (
                f"model_tiers.{tier}" for tier in sorted(checker_tiers | checked_tiers)
            )
            sections = (SWITCH_SECTION, f"tasks.{checker}.routing", f"tasks.{checked}.routing")
            problem = f"{checker} checks {checked} with the same family {sorted(shared)}"
            yield ConfigConflict((*sections, *tier_sections), problem)


def _build_tiers(config: CampaignConfig, task_type: TaskType) -> frozenset[ModelTier]:
    routings = config.tasks[task_type].build_routings()
    return frozenset(routing.model_tier for routing in routings if routing.model_tier is not None)


def _build_families(config: CampaignConfig, model_tiers: Iterable[ModelTier]) -> frozenset[str]:
    return frozenset(config.model_tiers[model_tier].family for model_tier in model_tiers)
