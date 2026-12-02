from collections.abc import Callable, Iterator
from importlib import resources
from typing import Any, cast, get_args

import pytest
from pydantic import BaseModel

from arf.schemas.contract import Contract, to_contract
from arf.schemas.contract_text import MAX_TEXT_LENGTH
from arf.schemas.levels import FidelityLevel, VenueTier
from arf.schemas.tasks.task import TaskType
from arf.schemas.toml import to_validated_tables
from arf.schemas.violations import SchemaViolation

type Tables = dict[str, Any]
type Edit = Callable[[Tables, str, Any], Tables]
PAPER = {"title": "A paper", "year": 2026, "identifier": "https://example.org/a"}


def test_sample_contract_passes_the_check() -> None:
    sample = resources.files("arf.schemas") / "contract_samples" / "contract.toml"
    contract = to_contract(sample.read_bytes())
    assert contract.overrides.tasks[TaskType.SEARCH_STEP].max_cost_usd == 15.0
    assert contract.overrides.ladder[FidelityLevel.PROBE].seeds == 3


def test_rung_without_a_gpu_can_be_written(contract_tables: Tables) -> None:
    contract = to_validated_tables(Contract, contract_tables)
    assert contract.resources.estimate.rungs[0].minimum_gpu_type is None


@pytest.mark.parametrize(
    ("path", "new_value", "problem"),
    [
        ("surprise", 1, "surprise"),
        ("problem", ..., "problem"),
        ("problem.question", " ", "question"),
        ("problem.question", "a" * (MAX_TEXT_LENGTH + 1), "question"),
        ("problem.question", "a\u202eb", "question"),
        ("problem.question", "a\u200bb", "question"),
        ("problem.question", "a\x1bb", "question"),
        ("problem.hidden_assumptions", ["a", "a"], "hidden_assumptions"),
        ("target.tier", "D", "tier"),
        ("target.deadline", "soon", "deadline"),
        ("target.tier", "A", "minimum_level"),
        ("contribution_bar.minimum_level", "L1", "minimum_level"),
        ("contribution_bar.minimum_level", "L0", "minimum_level"),
        ("taste.exemplars", [PAPER, PAPER], "exemplars"),
        ("overrides.budgets.llm_usd", 0, "llm_usd"),
        ("overrides.budgets.exploration_share", 1.1, "exploration_share"),
        ("overrides.budgets.false_kill_check_share", 0, "false_kill_check_share"),
        ("overrides.budgets.false_kill_check_share", 1.1, "false_kill_check_share"),
        ("overrides.ladder.probe.data_fraction", 0, "data_fraction"),
        ("overrides.ladder.probe.data_fraction", 1.1, "data_fraction"),
        ("overrides.ladder.probe.seeds", 0, "seeds"),
        ("overrides.ladder.probe.step_budget", -1, "step_budget"),
        ("overrides.tasks.writing.max_wall_seconds", 0, "max_wall_seconds"),
        ("overrides.tasks.writing.max_turns", 0, "max_turns"),
        ("overrides.tasks.writing.max_tokens", 0, "max_tokens"),
        ("overrides.tasks.writing.max_cost_usd", 0, "max_cost_usd"),
        ("taste.exemplars.0.title", "\u2066x", "title"),
        ("evaluation.benchmarks", [], "fixed_by_user"),
        ("evaluation.main_metric", ..., "should_maximize"),
        ("evaluation.should_maximize", ..., "should_maximize"),
        ("resources.gpus.0.count", 0, "count"),
        ("resources.estimate", ..., "estimate"),
        ("resources.estimate.rungs", [], "rungs"),
        ("resources.estimate.rungs.1.minimum_gpu_type", ..., "required when gpu_hours"),
        ("resources.estimate.rungs.1.fidelity_level", "probe", "rungs"),
        ("autonomy.can_submit", True, "can_submit"),
        ("autonomy.stop_at_critical", ["resources", "resources"], "stop_at_critical"),
        ("stop_rules.end_project", ..., "end_project"),
        ("overrides", ..., "overrides"),
        ("overrides.budgets.llm_tokens", ..., "llm_tokens"),
        ("overrides.budgets.gpu_hours", ..., "gpu_hours"),
        ("overrides.budgets.stop_share", 1.0, "stop_share"),
        ("overrides.budgets.exploration_share", 0, "exploration_share"),
        ("overrides.router.require_different_family", False, "router"),
        ("overrides.system.ceilings.llm_tokens", 1, "system"),
        ("overrides.tasks.search_step.routing.harness", "none", "routing"),
        ("overrides.tasks.search_step.allowed_tools", ["Bash"], "allowed_tools"),
        ("overrides.tasks.surprise.max_tokens", 1, "surprise"),
        ("overrides.ladder.probe.search_strategy", "sequential", "search_strategy"),
    ],
)
def test_broken_rule_is_a_violation(
    contract_tables: Tables, edit: Edit, path: str, new_value: Any, problem: str
) -> None:
    with pytest.raises(SchemaViolation, match=problem):
        to_validated_tables(Contract, edit(contract_tables, path, new_value))


def test_contract_text_may_span_lines(contract_tables: Tables, edit: Edit) -> None:
    contract = to_validated_tables(Contract, edit(contract_tables, "problem.question", "a\n\tb\n"))
    assert contract.problem.question == "a\n\tb\n"


@pytest.mark.parametrize(
    "absent", ["benchmarks", "datasets", "holdout_benchmark", "main_metric", "should_maximize"]
)
def test_arf_explores_needs_no_evaluation_details(
    contract_tables: Tables, edit: Edit, absent: str
) -> None:
    edited = edit(contract_tables, "evaluation", {"mode": "arf_explores"})
    contract = to_validated_tables(Contract, edited)
    assert not getattr(contract.evaluation, absent)


NO_EVALUATION = {"mode": "arf_explores"}
EDITS_BY_INPUT_TYPE: dict[str, dict[str, Any]] = {
    "broad topic": {"evaluation": NO_EVALUATION, "target.deadline": ...},
    "narrow question": {"problem.assumptions_to_break": ...},
    "odd observation": {"evaluation": NO_EVALUATION, "problem.hidden_assumptions": ...},
    "sota paper": {"evaluation.holdout_benchmark": "example-holdout"},
    "codebase": {"resources.gpus": ..., "taste.exemplars": ...},
    "dataset": {"evaluation": {**NO_EVALUATION, "datasets": ["example-dataset"]}},
    "rejected paper": {"stop_rules.kill_guidance": ["The review's main objection stands."]},
    "venue and deadline": {
        "evaluation": NO_EVALUATION,
        "overrides.tasks": ...,
        "overrides.ladder": ...,
    },
    "mixed": {
        "evaluation": NO_EVALUATION,
        "problem.intake_assumptions": ["Classified as a topic."],
    },
}


@pytest.mark.parametrize("input_type", EDITS_BY_INPUT_TYPE)
def test_contract_fits_every_input_type(
    contract_tables: Tables, edit: Edit, input_type: str
) -> None:
    edited = contract_tables
    for path, new_value in EDITS_BY_INPUT_TYPE[input_type].items():
        edited = edit(edited, path, new_value)
    contract = to_validated_tables(Contract, edited)
    assert contract.overrides.budgets.llm_tokens == 20_000_000


@pytest.mark.parametrize(
    ("tier", "lowest", "too_low"),
    [
        (VenueTier.C, "L1", None),
        (VenueTier.B, "L2", "L1"),
        (VenueTier.A, "L3", "L2"),
        (VenueTier.A_STAR, "L3", "L2"),
    ],
)
def test_bar_is_at_least_the_level_of_the_tier(
    contract_tables: Tables, edit: Edit, tier: str, lowest: str, too_low: str | None
) -> None:
    edited = edit(contract_tables, "target.tier", tier)
    edited = edit(edited, "contribution_bar.minimum_level", lowest)
    assert to_validated_tables(Contract, edited).contribution_bar.minimum_level == lowest
    if too_low is not None:
        edited = edit(edited, "contribution_bar.minimum_level", too_low)
        with pytest.raises(SchemaViolation, match="minimum_level"):
            to_validated_tables(Contract, edited)


def test_fixed_evaluation_needs_a_metric(contract_tables: Tables, edit: Edit) -> None:
    edited = edit(contract_tables, "evaluation.main_metric", ...)
    edited = edit(edited, "evaluation.should_maximize", ...)
    with pytest.raises(SchemaViolation, match="needs benchmarks and main_metric"):
        to_validated_tables(Contract, edited)


NOT_FREE_TEXT = {
    *("venue", "tier", "deadline", "minimum_level", "profile", "mode", "level"),
    *("fidelity_level", "stop_at_critical"),
}


def find_leaves(node: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Yield every list of texts and every text of a contract, with its dotted path."""
    if isinstance(node, str) or (isinstance(node, list) and isinstance(node[0], str)):
        yield path, cast("Any", node)
    elif isinstance(node, dict | list):
        keys = cast("Any", node if isinstance(node, dict) else range(len(cast("Any", node))))
        for key in keys:
            yield from find_leaves(cast("Any", node)[key], f"{path}.{key}".lstrip("."))


def test_no_contract_text_may_hide_characters(contract_tables: Tables, edit: Edit) -> None:
    filled = edit(contract_tables, "evaluation.holdout_benchmark", "example-holdout")
    free_texts = [
        (path, leaf)
        for path, leaf in find_leaves(filled)
        if path.rsplit(".", 1)[-1] not in NOT_FREE_TEXT
    ]
    assert len(free_texts) == 20
    for path, leaf in free_texts:
        hidden = "x\u202ey"
        with pytest.raises(SchemaViolation, match="cannot be seen"):
            to_validated_tables(
                Contract, edit(filled, path, [hidden] if isinstance(leaf, list) else hidden)
            )


def test_no_contract_list_may_repeat_an_entry(contract_tables: Tables, edit: Edit) -> None:
    lists: list[tuple[str, Any]] = [
        (path, leaf) for path, leaf in find_leaves(contract_tables) if isinstance(leaf, list)
    ]
    assert len(lists) == 11
    for path, leaf in lists:
        with pytest.raises(SchemaViolation, match="list|stop_at_critical"):
            to_validated_tables(Contract, edit(contract_tables, path, [leaf[0], leaf[0]]))


def find_models(model: type[BaseModel]) -> set[type[BaseModel]]:
    found = {model}
    for field in model.model_fields.values():
        pending: list[Any] = [field.annotation]
        while pending:
            annotation = pending.pop()
            pending.extend(get_args(annotation))
            if isinstance(annotation, type) and issubclass(annotation, BaseModel):
                found |= find_models(annotation)
    return found


def test_every_nullable_contract_field_has_a_default() -> None:
    nullable_fields = [
        (model.__name__, name, field.is_required())
        for model in find_models(Contract)
        for name, field in model.model_fields.items()
        if type(None) in get_args(field.annotation)
    ]
    assert len(nullable_fields) > 10
    assert [field for field in nullable_fields if field[2]] == []
