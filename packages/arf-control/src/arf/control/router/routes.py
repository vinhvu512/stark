"""Picks what a task runs with; no other component picks a model."""

from typing import NamedTuple

from arf.schemas.config import CampaignConfig, TaskSettings
from arf.schemas.levels import FidelityLevel
from arf.schemas.tasks.task import Limits, ModelChoice, Routing, TaskType


class Route(NamedTuple):
    """What a task of one type gets; `model_choice` is None when it calls no LLM."""

    routing: Routing
    limits: Limits
    model_choice: ModelChoice | None


def resolve_route(
    config: CampaignConfig,
    task_type: TaskType,
    *,
    fidelity_level: FidelityLevel | None = None,
    failed_attempts: int = 0,
) -> Route:
    """Return the route of a task: its level's routing, escalated once it has failed often enough.

    Raises ValueError when `failed_attempts` is negative, or when its settings route by level and no
    `fidelity_level` is given.
    """
    if failed_attempts < 0:
        raise ValueError(f"failed_attempts: {failed_attempts} is negative")
    settings = config.tasks[task_type]
    if settings.levels and fidelity_level is None:
        raise ValueError(f"fidelity_level: required, {task_type} routes by level")
    routing = _resolve_routing(settings, fidelity_level, failed_attempts)
    if routing.model_tier is None:
        return Route(routing, settings.limits, None)
    model_choice = config.model_tiers[routing.model_tier].to_model_choice()
    return Route(routing, settings.limits, model_choice)


def _resolve_routing(
    settings: TaskSettings, fidelity_level: FidelityLevel | None, failed_attempts: int
) -> Routing:
    level_routing = settings.levels.get(fidelity_level) if fidelity_level is not None else None
    model_tier = level_routing.model_tier if level_routing else settings.routing.model_tier
    effort = level_routing.effort if level_routing else settings.routing.effort
    escalation = settings.escalation
    if escalation is not None and failed_attempts >= escalation.after_failures:
        model_tier = escalation.model_tier
    return Routing(harness=settings.routing.harness, model_tier=model_tier, effort=effort)
