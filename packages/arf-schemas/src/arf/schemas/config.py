"""The merged config of one campaign."""

import math
from collections.abc import Iterator
from enum import StrEnum
from itertools import pairwise, product
from typing import Annotated, Literal, NamedTuple, Self

from pydantic import Field, model_validator

from arf.schemas.base import (
    Identifier,
    IsoDate,
    ModelName,
    NonEmptyText,
    NonNegativeCount,
    PositiveCount,
    PositiveNumber,
    RelativePath,
    SchemaModel,
    Sha256,
    Share,
)
from arf.schemas.contract import Contract
from arf.schemas.levels import AutonomyLevel, FidelityLevel, VenueTier
from arf.schemas.references import PaperRef
from arf.schemas.tasks.catalog import MODELS_BY_TASK_TYPE
from arf.schemas.tasks.task import (
    HARNESS_FAMILIES,
    Effort,
    Harness,
    LadderTaskEnvelope,
    Limits,
    ModelChoice,
    ModelTier,
    Routing,
    TaskEnvelope,
    TaskType,
)

SCHEMA_VERSION = 1
# These levels re-run the best version, so they search nothing.
RERUN_LEVELS = (FidelityLevel.SEEDS, FidelityLevel.CONFIRM)
MINIMUM_SEEDS = 2
SUPPORTED_AUTONOMY_LEVELS = (AutonomyLevel.A1, AutonomyLevel.A2)


class ConfigLayer(StrEnum):
    """Where a setting comes from, lowest priority first."""

    DEFAULTS = "defaults"
    SYSTEM = "system"
    ROLES = "roles"
    VENUE = "venue"
    TASTE = "taste"
    CONTRACT = "contract"


class SearchStrategy(StrEnum):
    """How the next version to build on is chosen; only strategies that exist are listed."""

    SEQUENTIAL = "sequential"


class Ceilings(SchemaModel):
    """What no layer may go above; a missing `llm_usd` means no ceiling on money."""

    llm_tokens: PositiveCount
    llm_usd: PositiveNumber | None = None
    gpu_hours: PositiveNumber
    max_wall_seconds: PositiveCount
    max_cost_usd: PositiveNumber
    max_tokens: PositiveCount
    max_turns: PositiveCount
    step_budget: PositiveCount
    seeds: PositiveCount


class SystemSettings(SchemaModel):
    ceilings: Ceilings
    minimum_false_kill_check_share: Share


class Budgets(SchemaModel):
    """The campaign's amounts; `stop_share` applies to each, and none is converted to another.

    `llm_tokens` counts input and output, without input read from a cache. `llm_usd` is at list
    price; a missing one means no limit on money.
    """

    llm_tokens: PositiveCount
    llm_usd: PositiveNumber | None = None
    gpu_hours: PositiveNumber
    exploration_share: Share
    false_kill_check_share: Share
    stop_share: Share


class ModelTierSettings(SchemaModel):
    """The one model of a tier and its family; there is no fallback model.

    `models` stays a list so that configs saved before it held one model keep loading.
    """

    family: Identifier
    models: Annotated[tuple[ModelName, ...], Field(min_length=1, max_length=1)]

    def to_model_choice(self) -> ModelChoice:
        return ModelChoice(family=self.family, model=self.models[0])


class RouterSettings(SchemaModel):
    """`require_different_family`: a checking role uses another family than the role it checks."""

    require_different_family: bool


class LevelRouting(SchemaModel):
    model_tier: ModelTier
    effort: Effort


class Escalation(SchemaModel):
    """The tier to use once a task has failed this many times."""

    after_failures: PositiveCount
    model_tier: ModelTier


class TaskSettings(SchemaModel):
    routing: Routing
    limits: Limits
    max_retries: NonNegativeCount
    levels: dict[FidelityLevel, LevelRouting] = Field(
        default_factory=dict[FidelityLevel, LevelRouting]
    )
    escalation: Escalation | None = None

    @model_validator(mode="after")
    def assert_llm_settings_fit_harness(self) -> Self:
        if self.routing.harness is Harness.NONE:
            if self.levels or self.escalation is not None:
                raise ValueError("levels, escalation: not allowed when harness is 'none'")
            return self
        for name in ("max_tokens", "max_turns"):
            if getattr(self.limits, name) is None:
                raise ValueError(f"limits.{name}: required unless harness is 'none'")
        return self

    def build_routings(self) -> tuple[Routing, ...]:
        """Return every routing a task with these settings can get."""
        by_level = [
            Routing(
                harness=self.routing.harness,
                model_tier=level_routing.model_tier,
                effort=level_routing.effort,
            )
            for level_routing in self.levels.values()
        ]
        routings = [self.routing, *by_level]
        if self.escalation is None:
            return tuple(routings)
        escalated = [
            Routing(
                harness=routing.harness,
                model_tier=self.escalation.model_tier,
                effort=routing.effort,
            )
            for routing in routings
        ]
        return (*routings, *escalated)


class LevelSettings(SchemaModel):
    """How experiments run at one fidelity level; every direction and the baseline get the same."""

    data_fraction: Share
    step_budget: NonNegativeCount
    seeds: Annotated[PositiveCount, Field(ge=MINIMUM_SEEDS)]
    tuning_trials: NonNegativeCount
    search_strategy: SearchStrategy | None = None


class VenueFile(SchemaModel):
    """A file next to the venue config, fixed by its hash."""

    path: RelativePath
    sha256: Sha256


class VenueSettings(SchemaModel):
    """The venue's own deadline; a campaign works towards `contract.target.deadline`."""

    name: Identifier
    tier: VenueTier
    deadline: IsoDate | None = None
    page_limit: PositiveCount
    template: VenueFile
    rubric: VenueFile
    ai_policy: NonEmptyText


class TasteSettings(SchemaModel):
    """The shipped taste; a campaign with a contract follows `contract.taste`."""

    name: Identifier
    venue: Identifier
    ruled_out: tuple[NonEmptyText, ...] = ()
    preferred: tuple[NonEmptyText, ...] = ()
    exemplars: tuple[PaperRef, ...] = ()


class CampaignConfig(SchemaModel):
    """What one campaign runs with; `provenance` is the hash of each layer it was built from."""

    schema_version: Literal[1]
    provenance: dict[ConfigLayer, Sha256]
    system: SystemSettings
    budgets: Budgets
    model_tiers: dict[ModelTier, ModelTierSettings]
    router: RouterSettings
    tasks: dict[TaskType, TaskSettings]
    ladder: dict[FidelityLevel, LevelSettings]
    venue: VenueSettings | None = None
    taste: TasteSettings | None = None
    contract: Contract | None = None

    @model_validator(mode="after")
    def assert_provenance_complete(self) -> Self:
        if ConfigLayer.DEFAULTS not in self.provenance:
            raise ValueError("provenance: missing 'defaults'")
        for layer in (ConfigLayer.VENUE, ConfigLayer.TASTE, ConfigLayer.CONTRACT):
            has_section = getattr(self, layer.value) is not None
            if has_section != (layer in self.provenance):
                raise ValueError(f"{layer}: a {layer} layer and its section go together")
        return self

    @model_validator(mode="after")
    def assert_every_task_type_set(self) -> Self:
        missing_types = [task_type.value for task_type in TaskType if task_type not in self.tasks]
        if missing_types:
            raise ValueError(f"tasks: missing {missing_types}")
        for task_type, settings in self.tasks.items():
            _assert_settings_fit_task_type(task_type, settings)
        return self

    @model_validator(mode="after")
    def assert_used_tiers_have_models(self) -> Self:
        used_tiers = (
            (task_type, routing.model_tier)
            for task_type, settings in self.tasks.items()
            for routing in settings.build_routings()
        )
        for task_type, model_tier in used_tiers:
            if model_tier is not None and model_tier not in self.model_tiers:
                raise ValueError(f"tasks.{task_type}: no models for tier {model_tier}")
        return self

    @model_validator(mode="after")
    def assert_ladder_valid(self) -> Self:
        missing_levels = [level.value for level in FidelityLevel if level not in self.ladder]
        if missing_levels:
            raise ValueError(f"ladder: missing {missing_levels}")
        for level in FidelityLevel:
            _assert_search_fits_level(level, self.ladder[level])
        return self

    @model_validator(mode="after")
    def assert_data_fractions_climb(self) -> Self:
        for lower, higher in pairwise(level for level in FidelityLevel if level in self.ladder):
            if self.ladder[higher].data_fraction < self.ladder[lower].data_fraction:
                raise ValueError(f"ladder.{higher}.data_fraction: smaller than at {lower}")
        for level in (FidelityLevel.FULL, *RERUN_LEVELS):
            if level in self.ladder and self.ladder[level].data_fraction != 1:
                raise ValueError(f"ladder.{level}.data_fraction: must be 1")
        return self

    @model_validator(mode="after")
    def assert_taste_fits_venue(self) -> Self:
        if self.taste is None:
            return self
        if self.venue is None or self.taste.venue != self.venue.name:
            raise ValueError("taste.venue: differs from venue.name")
        return self

    @model_validator(mode="after")
    def assert_contract_fits(self) -> Self:
        if self.contract is None:
            return self
        target = self.contract.target
        if self.venue is None or (target.venue, target.tier) != (self.venue.name, self.venue.tier):
            raise ValueError("contract.target: venue or tier differs from the venue config")
        if self.taste is not None and self.contract.taste.profile != self.taste.name:
            raise ValueError("contract.taste.profile: differs from taste.name")
        if self.contract.autonomy.level not in SUPPORTED_AUTONOMY_LEVELS:
            raise ValueError("contract.autonomy.level: only A1 and A2 are supported")
        return self


class ConfigConflict(NamedTuple):
    """Sections whose values are each valid but do not fit together."""

    sections: tuple[str, ...]
    problem: str

    def to_line(self) -> str:
        return f"{' and '.join(self.sections)}: {self.problem}"


def find_config_conflicts(config: CampaignConfig) -> tuple[ConfigConflict, ...]:
    """Check the rules that span layers, so they hold for the whole config only."""
    return (
        *_find_share_conflicts(config),
        *_find_ceiling_conflicts(config),
        *_find_estimate_conflicts(config),
        *_find_override_conflicts(config),
        *_find_harness_conflicts(config),
    )


def _assert_settings_fit_task_type(task_type: TaskType, settings: TaskSettings) -> None:
    task_model = MODELS_BY_TASK_TYPE[task_type].task
    has_harness = settings.routing.harness is not Harness.NONE
    can_skip_llm = issubclass(task_model, TaskEnvelope) and task_model.can_skip_llm
    if not has_harness and not can_skip_llm:
        raise ValueError(f"tasks.{task_type}.routing.harness: this task type needs an LLM")
    if has_harness and task_type is TaskType.HYPERPARAMETER_TUNING:
        raise ValueError(f"tasks.{task_type}.routing.harness: must be 'none'")
    has_level_settings = bool(settings.levels) or settings.escalation is not None
    if has_level_settings and not issubclass(task_model, LadderTaskEnvelope):
        raise ValueError(f"tasks.{task_type}: levels and escalation need a fidelity level")


def _assert_search_fits_level(level: FidelityLevel, settings: LevelSettings) -> None:
    has_search = settings.step_budget > 0 and settings.search_strategy is not None
    has_none = settings.step_budget == 0 and settings.search_strategy is None
    if level in RERUN_LEVELS and not has_none:
        raise ValueError(f"ladder.{level}: re-runs only, so no step_budget or search_strategy")
    if level not in RERUN_LEVELS and not has_search:
        raise ValueError(f"ladder.{level}: needs a step_budget and a search_strategy")


def _find_share_conflicts(config: CampaignConfig) -> Iterator[ConfigConflict]:
    budgets = config.budgets
    if _is_above(budgets.exploration_share + budgets.false_kill_check_share, 1):
        yield ConfigConflict(
            ("budgets.exploration_share", "budgets.false_kill_check_share"),
            "add up to more than 1",
        )
    if _is_above(config.system.minimum_false_kill_check_share, budgets.false_kill_check_share):
        yield ConfigConflict(
            ("budgets.false_kill_check_share", "system.minimum_false_kill_check_share"),
            "is below the minimum",
        )


def _find_ceiling_conflicts(config: CampaignConfig) -> Iterator[ConfigConflict]:
    if config.system.ceilings.llm_usd is not None and config.budgets.llm_usd is None:
        yield ConfigConflict(
            ("budgets.llm_usd", "system.ceilings.llm_usd"), "a ceiling needs a budget"
        )
    for section, name, amount in _find_limited_amounts(config):
        ceiling = getattr(config.system.ceilings, name)
        if amount is not None and ceiling is not None and _is_above(amount, ceiling):
            yield ConfigConflict((section, f"system.ceilings.{name}"), "is above the ceiling")


def _find_limited_amounts(config: CampaignConfig) -> Iterator[tuple[str, str, float | None]]:
    for name in ("llm_tokens", "llm_usd", "gpu_hours"):
        yield f"budgets.{name}", name, getattr(config.budgets, name)
    limit_names = ("max_wall_seconds", "max_cost_usd", "max_tokens", "max_turns")
    for task_type, name in product(config.tasks, limit_names):
        yield (
            f"tasks.{task_type}.limits.{name}",
            name,
            getattr(config.tasks[task_type].limits, name),
        )
    for level, name in product(config.ladder, ("step_budget", "seeds")):
        yield f"ladder.{level}.{name}", name, getattr(config.ladder[level], name)


def _find_estimate_conflicts(config: CampaignConfig) -> Iterator[ConfigConflict]:
    if config.contract is None:
        return
    rungs = config.contract.resources.estimate.rungs
    needs = (
        ("llm_tokens", sum(rung.tokens for rung in rungs)),
        ("llm_usd", sum(rung.usd for rung in rungs)),
        ("gpu_hours", sum(rung.gpu_hours for rung in rungs)),
    )
    for name, need in needs:
        budget = getattr(config.budgets, name)
        if budget is not None and _is_above(need, budget):
            yield ConfigConflict(
                ("contract.resources.estimate", f"budgets.{name}"), "estimate is above the budget"
            )


def _find_override_conflicts(config: CampaignConfig) -> Iterator[ConfigConflict]:
    """Catch an amount the contract approved that was edited in the saved file."""
    if config.contract is None:
        return
    overrides = config.contract.overrides
    targets = [
        ("budgets", overrides.budgets, config.budgets),
        *(
            (f"tasks.{task_type}.limits", override, config.tasks[task_type].limits)
            for task_type, override in overrides.tasks.items()
        ),
        *(
            (f"ladder.{level}", override, config.ladder[level])
            for level, override in overrides.ladder.items()
        ),
    ]
    for section, override, settings in targets:
        approved = override.model_dump(exclude_none=True)
        for name in _find_changed_names(approved, settings):
            yield ConfigConflict(
                (f"{section}.{name}", "contract.overrides"), "differs from the contract"
            )


def _find_harness_conflicts(config: CampaignConfig) -> Iterator[ConfigConflict]:
    """Catch at load a route that would fail every task: a harness that cannot run its family.

    The tier may come from `routing`, `levels` or `escalation`, so the whole task section is named.
    """
    routes = {
        (task_type, routing.harness, routing.model_tier)
        for task_type, settings in config.tasks.items()
        for routing in settings.build_routings()
        if routing.model_tier is not None and routing.harness in HARNESS_FAMILIES
    }
    for task_type, harness, model_tier in sorted(routes):
        family = config.model_tiers[model_tier].family
        if family not in HARNESS_FAMILIES[harness]:
            yield ConfigConflict(
                (f"tasks.{task_type}", f"model_tiers.{model_tier}"),
                f"{harness} cannot serve family {family!r}",
            )


def _find_changed_names(approved: dict[str, float], settings: SchemaModel) -> list[str]:
    return [name for name, amount in approved.items() if getattr(settings, name) != amount]


def _is_above(amount: float, limit: float) -> bool:
    """Counts compare exactly; floats ignore rounding: 0.1 + 0.2 is not above 0.3."""
    if isinstance(amount, int) and isinstance(limit, int):
        return amount > limit
    return amount > limit and not math.isclose(amount, limit)
