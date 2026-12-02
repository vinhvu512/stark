from collections.abc import Callable, Iterator
from typing import Any

import pytest

from arf.schemas.base import SAFE_PATH_PATTERN
from arf.schemas.config import CampaignConfig, find_config_conflicts
from arf.schemas.tasks.task import ModelTier, TaskType
from arf.schemas.toml import to_validated_tables
from arf.schemas.violations import SchemaViolation

type Tables = dict[str, Any]
type Edit = Callable[[Tables, str, Any], Tables]
ESCALATION = {"after_failures": 1, "model_tier": "mid"}
SEARCH_ROUTING = {"model_tier": "mid", "effort": "low"}


def test_complete_config_is_valid(config_tables: Tables) -> None:
    config = to_validated_tables(CampaignConfig, config_tables)
    assert find_config_conflicts(config) == ()


@pytest.mark.parametrize("section", ["venue", "taste", "contract"])
def test_config_without_optional_sections_is_valid(config_tables: Tables, section: str) -> None:
    kept = {"venue": (), "taste": ("venue",), "contract": ("venue", "taste")}[section]
    for dropped in {"venue", "taste", "contract"} - {*kept}:
        del config_tables[dropped]
        del config_tables["provenance"][dropped]
    config = to_validated_tables(CampaignConfig, config_tables)
    assert getattr(config, section) is None


@pytest.mark.parametrize(
    ("path", "new_value", "problem"),
    [
        ("surprise", 1, "surprise"),
        ("schema_version", 2, "schema_version"),
        ("provenance.defaults", "x", "provenance"),
        ("provenance.defaults", ..., "missing 'defaults'"),
        ("provenance.contract", ..., "contract layer and its section"),
        ("taste", ..., "taste layer and its section"),
        ("system.ceilings.llm_tokens", 0, "llm_tokens"),
        ("system.minimum_false_kill_check_share", 0, "minimum_false_kill_check_share"),
        ("budgets.llm_usd", 0, "llm_usd"),
        ("budgets.exploration_share", 0, "exploration_share"),
        ("budgets.exploration_share", 1.1, "exploration_share"),
        ("budgets.false_kill_check_share", 0, "false_kill_check_share"),
        ("budgets.false_kill_check_share", 1.1, "false_kill_check_share"),
        ("tasks.intake.max_retries", -1, "max_retries"),
        ("tasks.search_step.escalation.after_failures", 0, "after_failures"),
        ("tasks.hyperparameter_tuning.escalation", ESCALATION, "levels, escalation: not allowed"),
        ("ladder.probe.tuning_trials", -1, "tuning_trials"),
        ("venue.page_limit", 0, "page_limit"),
        ("venue.ai_policy", " ", "ai_policy"),
        ("venue.template.sha256", "x", "sha256"),
        ("budgets.stop_share", 1.1, "stop_share"),
        ("budgets.stop_share", 0, "stop_share"),
        ("model_tiers.strong.models", [], "models"),
        ("model_tiers.strong.models", ["a", "b"], "models"),
        ("model_tiers.strong.models", ["claude opus"], "models"),
        ("model_tiers.strong.models", ["claude-opus\n"], "models"),
        ("model_tiers.mid", ..., "no models for tier"),
        ("tasks.audit", ..., "audit"),
        ("tasks.intake.routing", {"harness": "none"}, "needs an LLM|harness is 'none'"),
        ("tasks.hyperparameter_tuning.routing", {"harness": "claude_code"}, "model_tier"),
        ("tasks.intake.limits.max_tokens", ..., "max_tokens"),
        ("tasks.intake.limits.max_turns", ..., "max_turns"),
        ("tasks.intake.levels.probe", SEARCH_ROUTING, "fidelity level"),
        ("tasks.intake.escalation", {"after_failures": 1, "model_tier": "mid"}, "fidelity level"),
        ("tasks.hyperparameter_tuning.levels.probe", SEARCH_ROUTING, "harness is 'none'"),
        ("tasks.search_step.levels.probe.model_tier", "alt", "no models for tier alt"),
        ("tasks.search_step.escalation.model_tier", "alt", "no models for tier alt"),
        ("ladder.confirm", ..., "confirm"),
        ("ladder.probe.search_strategy", "tree", "search_strategy"),
        ("ladder.probe.search_strategy", ..., "search_strategy"),
        ("ladder.probe.step_budget", 0, "step_budget"),
        ("ladder.seeds.step_budget", 1, "re-runs only"),
        ("ladder.confirm.search_strategy", "sequential", "re-runs only"),
        ("ladder.probe.seeds", 1, "seeds"),
        ("ladder.probe.data_fraction", 0, "data_fraction"),
        ("ladder.probe.data_fraction", 0.5, "smaller than at probe"),
        ("ladder.full.data_fraction", 0.9, "must be 1|smaller"),
        ("venue", ..., "venue layer and its section"),
        ("venue.rubric.path", "../rubric.md", "path"),
        ("taste.venue", "other-venue", "taste.venue"),
        ("taste.name", "other-taste", "taste.profile"),
        ("contract.target.venue", "other-venue", "contract.target"),
        ("contract.target.tier", "C", "contract.target"),
        ("contract.autonomy.level", "A3", "A1 and A2"),
    ],
)
def test_broken_rule_is_a_violation(
    config_tables: Tables, edit: Edit, path: str, new_value: Any, problem: str
) -> None:
    with pytest.raises(SchemaViolation, match=problem):
        to_validated_tables(CampaignConfig, edit(config_tables, path, new_value))


def test_tuning_cannot_use_a_harness(config_tables: Tables, edit: Edit) -> None:
    routing = {"harness": "claude_code", "model_tier": "mid", "effort": "low"}
    edited = edit(config_tables, "tasks.hyperparameter_tuning.routing", routing)
    edited["tasks"]["hyperparameter_tuning"]["limits"]["max_tokens"] = 1
    edited["tasks"]["hyperparameter_tuning"]["limits"]["max_turns"] = 1
    with pytest.raises(SchemaViolation, match="must be 'none'"):
        to_validated_tables(CampaignConfig, edited)


def test_llm_task_cannot_skip_its_llm(config_tables: Tables, edit: Edit) -> None:
    edited = edit(config_tables, "tasks.intake.routing", {"harness": "none"})
    with pytest.raises(SchemaViolation, match="needs an LLM"):
        to_validated_tables(CampaignConfig, edited)


def test_scripted_audit_is_allowed(config_tables: Tables, edit: Edit) -> None:
    edited = edit(config_tables, "tasks.audit.routing", {"harness": "none"})
    config = to_validated_tables(CampaignConfig, edited)
    assert config.tasks[TaskType.AUDIT].routing.model_tier is None


def test_different_family_switch_is_valid_on_its_own(config_tables: Tables, edit: Edit) -> None:
    edited = edit(config_tables, "router.require_different_family", True)
    assert to_validated_tables(CampaignConfig, edited).router.require_different_family


def test_tier_gives_its_one_model(config_tables: Tables) -> None:
    config = to_validated_tables(CampaignConfig, config_tables)
    model_choice = config.model_tiers[ModelTier.STRONG].to_model_choice()
    assert (model_choice.family, model_choice.model) == ("anthropic", "claude-opus-5-5")


def test_harness_must_serve_the_family_of_its_tier(config_tables: Tables, edit: Edit) -> None:
    config = to_validated_tables(
        CampaignConfig, edit(config_tables, "model_tiers.mid.family", "other")
    )
    conflicts = find_config_conflicts(config)
    mid_task_types = {"tournament", "resource_estimation", "search_step", "audit"}
    assert {conflict.sections for conflict in conflicts} == {
        (f"tasks.{task_type}", "model_tiers.mid") for task_type in mid_task_types
    }
    assert {conflict.problem for conflict in conflicts} == {
        "claude_code cannot serve family 'other'"
    }


def test_routings_cover_levels_and_escalation(config_tables: Tables) -> None:
    config = to_validated_tables(CampaignConfig, config_tables)
    routings = config.tasks[TaskType.SEARCH_STEP].build_routings()
    described = {(routing.model_tier, routing.effort) for routing in routings}
    assert described == {("strong", "high"), ("mid", "medium"), ("strong", "medium")}


@pytest.mark.parametrize(
    ("path", "new_value", "sections"),
    [
        (
            "budgets.false_kill_check_share",
            0.75,
            ("budgets.exploration_share", "budgets.false_kill_check_share"),
        ),
        (
            "tasks.writing.limits.max_wall_seconds",
            86_401,
            ("tasks.writing.limits.max_wall_seconds", "system.ceilings.max_wall_seconds"),
        ),
        (
            "tasks.writing.limits.max_cost_usd",
            51,
            ("tasks.writing.limits.max_cost_usd", "system.ceilings.max_cost_usd"),
        ),
        (
            "tasks.writing.limits.max_tokens",
            5_000_001,
            ("tasks.writing.limits.max_tokens", "system.ceilings.max_tokens"),
        ),
        (
            "system.ceilings.llm_tokens",
            19_999_999,
            ("budgets.llm_tokens", "system.ceilings.llm_tokens"),
        ),
        ("system.ceilings.gpu_hours", 59.9, ("budgets.gpu_hours", "system.ceilings.gpu_hours")),
        (
            "tasks.writing.limits.max_turns",
            501,
            ("tasks.writing.limits.max_turns", "system.ceilings.max_turns"),
        ),
        (
            "ladder.full.step_budget",
            101,
            ("ladder.full.step_budget", "system.ceilings.step_budget"),
        ),
        ("ladder.full.seeds", 51, ("ladder.full.seeds", "system.ceilings.seeds")),
        (
            "budgets.false_kill_check_share",
            0.009,
            ("budgets.false_kill_check_share", "system.minimum_false_kill_check_share"),
        ),
    ],
)
def test_values_that_do_not_fit_together_conflict(
    config_tables: Tables, edit: Edit, path: str, new_value: Any, sections: tuple[str, ...]
) -> None:
    config = to_validated_tables(CampaignConfig, edit(config_tables, path, new_value))
    assert [conflict.sections for conflict in find_config_conflicts(config)] == [sections]


@pytest.mark.parametrize(
    ("path", "new_value"),
    [
        ("budgets.false_kill_check_share", 0.7),
        ("budgets.false_kill_check_share", 0.01),
        ("system.ceilings.llm_tokens", 20_000_000),
        ("system.ceilings.gpu_hours", 60),
        ("tasks.writing.limits.max_wall_seconds", 86_400),
        ("tasks.writing.limits.max_cost_usd", 50),
        ("tasks.writing.limits.max_tokens", 5_000_000),
        ("tasks.writing.limits.max_turns", 500),
        ("ladder.full.step_budget", 100),
        ("ladder.full.seeds", 50),
    ],
)
def test_amount_at_its_limit_fits(
    config_tables: Tables, edit: Edit, path: str, new_value: Any
) -> None:
    config = to_validated_tables(CampaignConfig, edit(config_tables, path, new_value))
    assert find_config_conflicts(config) == ()


def build_with_budget(tables: Tables, edit: Edit, name: str, amount: float) -> CampaignConfig:
    """Set a budget and the approved amount together."""
    edited = edit(tables, f"budgets.{name}", amount)
    edited = edit(edited, f"contract.overrides.budgets.{name}", amount)
    return to_validated_tables(CampaignConfig, edited)


@pytest.mark.parametrize(
    ("name", "needed", "too_little"),
    [("llm_tokens", 1_000_000, 999_999), ("llm_usd", 15.0, 14.9), ("gpu_hours", 0.3, 0.29)],
)
def test_estimate_must_fit_the_approved_amount(
    config_tables: Tables, edit: Edit, name: str, needed: float, too_little: float
) -> None:
    rungs = "contract.resources.estimate.rungs"
    edited = edit(config_tables, f"{rungs}.0.gpu_hours", 0.1)
    edited = edit(edited, f"{rungs}.0.minimum_gpu_type", "RTX 3090")
    edited = edit(edited, f"{rungs}.1.gpu_hours", 0.2)
    assert find_config_conflicts(build_with_budget(edited, edit, name, needed)) == ()
    conflicts = find_config_conflicts(build_with_budget(edited, edit, name, too_little))
    assert [conflict.sections for conflict in conflicts] == [
        ("contract.resources.estimate", f"budgets.{name}")
    ]


def test_money_ceiling_needs_a_budget_below_it(config_tables: Tables, edit: Edit) -> None:
    edited = edit(config_tables, "system.ceilings.llm_usd", 100)
    without_budget = find_config_conflicts(to_validated_tables(CampaignConfig, edited))
    assert [conflict.problem for conflict in without_budget] == ["a ceiling needs a budget"]
    assert find_config_conflicts(build_with_budget(edited, edit, "llm_usd", 100)) == ()
    above = find_config_conflicts(build_with_budget(edited, edit, "llm_usd", 101))
    assert [conflict.sections for conflict in above] == [
        ("budgets.llm_usd", "system.ceilings.llm_usd")
    ]


def test_count_one_above_its_ceiling_is_rejected(config_tables: Tables, edit: Edit) -> None:
    edited = edit(config_tables, "system.ceilings.llm_tokens", 9_000_000_000_000_000)
    config = build_with_budget(edited, edit, "llm_tokens", 9_000_000_000_000_001)
    assert [conflict.problem for conflict in find_config_conflicts(config)] == [
        "is above the ceiling"
    ]


def test_money_budget_needs_no_ceiling(config_tables: Tables, edit: Edit) -> None:
    assert find_config_conflicts(build_with_budget(config_tables, edit, "llm_usd", 1e9)) == ()


@pytest.mark.parametrize(
    ("path", "new_value"),
    [
        ("budgets.gpu_hours", 61.0),
        ("tasks.search_step.limits.max_cost_usd", 16.0),
        ("ladder.probe.seeds", 4),
    ],
)
def test_settings_must_match_what_the_contract_approved(
    config_tables: Tables, edit: Edit, path: str, new_value: float
) -> None:
    config = to_validated_tables(CampaignConfig, edit(config_tables, path, new_value))
    assert [conflict.to_line() for conflict in find_config_conflicts(config)] == [
        f"{path} and contract.overrides: differs from the contract"
    ]


def test_taste_needs_its_venue(config_tables: Tables) -> None:
    for dropped in ("venue", "contract"):
        del config_tables[dropped]
        del config_tables["provenance"][dropped]
    with pytest.raises(SchemaViolation, match="taste.venue"):
        to_validated_tables(CampaignConfig, config_tables)


@pytest.mark.parametrize("level", ["A1", "A2"])
def test_supported_autonomy_levels_load(config_tables: Tables, edit: Edit, level: str) -> None:
    config = to_validated_tables(
        CampaignConfig, edit(config_tables, "contract.autonomy.level", level)
    )
    assert config.contract is not None and config.contract.autonomy.level == level


def find_path_fields(node: Any) -> Iterator[dict[str, Any]]:
    for definition in node["$defs"].values():
        for name, field in definition.get("properties", {}).items():
            if name == "path":
                yield field


def test_every_config_path_carries_the_safe_pattern() -> None:
    patterns = [
        field.get("pattern") for field in find_path_fields(CampaignConfig.model_json_schema())
    ]
    assert patterns == [SAFE_PATH_PATTERN.pattern]
