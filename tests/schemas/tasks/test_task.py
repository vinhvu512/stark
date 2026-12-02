from collections.abc import Callable
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.task import TaskType
from arf.schemas.tasks.validation import SchemaViolation


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"campaign_id": ...}, "campaign_id"),
        ({"surprise": 1}, "surprise"),
        ({"limits.max_wall_seconds": "60"}, "limits.max_wall_seconds"),
        ({"limits.max_cost_usd": 0}, "limits.max_cost_usd"),
        ({"limits.max_turns": -1}, "limits.max_turns"),
        ({"task_id": "../other"}, "task_id"),
        ({"role": "boss"}, "role"),
        ({"role": "execution"}, "role"),
        ({"input_files": ["/etc/passwd"]}, "input_files"),
        ({"input_files": ["../other-campaign/contract.toml"]}, "input_files"),
        ({"fidelity_level": "huge"}, "fidelity_level"),
        ({"input_files": ["a", "a"]}, "input_files"),
        ({"limits.allowed_tools": ["Read", "Read"]}, "allowed_tools"),
    ],
)
def test_task_with_a_broken_field_is_rejected(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("kill_review", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"routing.harness": "none"}, "model_tier"),
        ({"routing.model_tier": None}, "model_tier"),
        ({"routing.effort": None}, "effort"),
    ],
)
def test_model_settings_must_match_the_harness(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("kill_review", edits)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"model_choice": ...}, "model_choice: required"),
        ({"model_choice.model": "claude opus"}, "model_choice.model"),
        ({"model_choice.model": "-x"}, "model_choice.model"),
        ({"model_choice.model": "a\u0000b"}, "model_choice.model"),
        ({"model_choice.model": "m" * 129}, "model_choice.model"),
        ({"model_choice.family": "an thropic"}, "model_choice.family"),
    ],
)
def test_model_choice_must_name_one_usable_model(
    check_task: Callable[..., Task], edits: dict[str, Any], broken_field: str
) -> None:
    with pytest.raises(SchemaViolation, match=broken_field):
        check_task("kill_review", edits)


def test_task_without_llm_names_no_model(check_task: Callable[..., Task]) -> None:
    model_choice = {"family": "anthropic", "model": "claude-opus-5-5"}
    with pytest.raises(SchemaViolation, match="model_choice: required .* then not allowed"):
        check_task("hyperparameter_tuning", {"model_choice": model_choice})


def test_empty_tool_list_means_no_tools(check_task: Callable[..., Task]) -> None:
    accepted = check_task("kill_review", {"limits.allowed_tools": []})
    assert accepted.model_dump(mode="json")["limits"]["allowed_tools"] == []


@pytest.mark.parametrize(
    "task_type",
    [
        "search_step",
        "hyperparameter_tuning",
        "kill_review",
        "contribution_scoring",
        "writing",
        "internal_review",
        "holdout_review",
        "audit",
    ],
)
def test_task_about_a_direction_needs_one(check_task: Callable[..., Task], task_type: str) -> None:
    with pytest.raises(SchemaViolation, match="direction_id"):
        check_task(task_type, {"direction_id": None})


@pytest.mark.parametrize("task_type", ["search_step", "hyperparameter_tuning"])
def test_ladder_task_needs_a_fidelity_level(
    check_task: Callable[..., Task], task_type: str
) -> None:
    with pytest.raises(SchemaViolation, match="fidelity_level"):
        check_task(task_type, {"fidelity_level": None})


@pytest.mark.parametrize(
    "task_type", ["resource_estimation", "writing", "internal_review", "holdout_review"]
)
def test_input_paths_must_be_readable(check_task: Callable[..., Task], task_type: str) -> None:
    with pytest.raises(SchemaViolation, match="input_files"):
        check_task(task_type, {"input_files": []})


@pytest.mark.parametrize("task_type", sorted(set(TaskType) - {"hyperparameter_tuning", "audit"}))
def test_task_that_needs_an_llm_cannot_be_routed_to_none(
    check_task: Callable[..., Task], task_type: str
) -> None:
    no_llm = {"harness": "none", "model_tier": None, "effort": None}
    with pytest.raises(SchemaViolation, match="needs an LLM"):
        check_task(task_type, {"routing": no_llm})
