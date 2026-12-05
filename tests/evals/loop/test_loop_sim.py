"""The loop simulation's deterministic parts: the toy design, evidence routing, leak detection."""

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
LOOP = REPO / "evals" / "loop"


def read_module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def loop() -> Any:
    sys.path.insert(0, str(LOOP))
    try:
        return read_module(LOOP / "run_loop.py", "loop_run_loop")
    finally:
        sys.path.remove(str(LOOP))


@pytest.fixture(scope="module")
def validator() -> Any:
    script = REPO / "worker-kit" / "skills" / "experiment-design" / "scripts" / "validate_result.py"
    return read_module(script, "loop_design_validator")


def test_the_toy_design_passes_every_write_design_rule(loop: Any, validator: Any) -> None:
    toy = loop.toy
    result = {"outcome": "complete", "summary": "s", "payload": toy.build_design_v1()}

    errors = validator.build_result_errors(
        result, contract=toy.build_contract_evaluation(), frontier_map=toy.build_frontier_map()
    )

    assert errors == []


def test_report_scores_go_to_the_sealed_store_only(loop: Any) -> None:
    state: dict[str, Any] = {"measurements": [], "sealed": []}
    records = [
        {"job_id": "j1", "split": "selection", "seed": 1, "evaluation": {"score": 0.3}},
        {"job_id": "j2", "split": "report", "seed": 4, "evaluation": {"score": 0.2}},
    ]

    mean = loop.save_measurements(state, records, "v2", "search")

    assert mean == 0.3
    assert [m["run_id"] for m in state["measurements"]] == ["j1"]
    assert [m["run_id"] for m in state["sealed"]] == ["j2"]


def test_a_report_measurement_in_any_worker_input_is_found_but_not_a_plan(
    loop: Any, tmp_path: Path
) -> None:
    clean = tmp_path / "steps" / "v2" / "task" / "inputs"
    leaked = tmp_path / "amend" / "v1" / "task" / "inputs"
    clean.mkdir(parents=True)
    leaked.mkdir(parents=True)
    plan = '{"cost": {"runs": [{"arm": "winner", "split": "report", "seeds": 3}]}}'
    (clean / "experiment_design.json").write_text(plan)
    (clean / "selection_evidence.json").write_text('[{"split": "selection", "value": 0.3}]')
    (leaked / "selection_evidence.json").write_text('[{"split": "report", "value": 0.2}]')

    assert loop.has_report_in_inputs(tmp_path) == ["amend/v1/task/inputs/selection_evidence.json"]


def test_an_ablation_on_the_initial_mechanism_targets_the_draft_commits(loop: Any) -> None:
    state: dict[str, Any] = {
        "design": {"mechanism_groups": []},
        "ledger": [
            {"step_id": "v1", "step_type": "reproduce", "outcome": "baseline", "commits": ["a"]},
            {"step_id": "v2", "step_type": "draft", "outcome": "improved", "commits": ["b"]},
        ],
    }

    group = loop.build_group(state, {"mechanism_target": "initial"})

    assert group["commits"] == ["b"] and group["ledger_steps"] == ["v2"]
