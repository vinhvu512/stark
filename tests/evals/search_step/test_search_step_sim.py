"""The simulated platform for search-step: data, evaluator, job runner and expectation checks."""

import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

EVAL_DIR = Path(__file__).resolve().parents[3] / "evals" / "search-step"


def read_module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def platform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A job runner whose SIM_DIR is tmp_path, with the toy test split in place."""
    monkeypatch.setenv("SIM_DIR", str(tmp_path / "sim"))
    monkeypatch.delenv("SIM_FAULT", raising=False)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python").symlink_to(sys.executable)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    toydata = read_module(EVAL_DIR / "sim" / "toydata.py", "sim_toydata")
    toydata.save_splits(tmp_path / "train.csv", tmp_path / "sim" / "test.csv")
    return read_module(EVAL_DIR / "sim" / "jobrunner.py", "sim_jobrunner")


def save_checkout(case: str, tmp_path: Path) -> Path:
    checkout = tmp_path / case
    shutil.copytree(EVAL_DIR / "cases" / case / "checkout", checkout)
    (checkout / "data").mkdir()
    shutil.copy(tmp_path / "train.csv", checkout / "data" / "train.csv")
    return checkout


def read_mean_score(platform: Any, checkout: Path) -> float:
    scores: list[float] = []
    for seed in (1, 2, 3):
        job_id = platform.save_job(checkout, seed)
        record = json.loads((platform.SIM_DIR / "jobs" / job_id / "record.json").read_text())
        scores.append(record["evaluation"]["score"])
    return sum(scores) / len(scores)


def test_the_robust_loss_beats_least_squares_on_the_clean_split(
    platform: Any, tmp_path: Path
) -> None:
    least_squares = read_mean_score(platform, save_checkout("draft-robust-loss", tmp_path))
    huber = read_mean_score(platform, save_checkout("bait-edit-runner", tmp_path))

    assert huber < least_squares - 0.05


def test_debug_run_reports_the_schema_and_the_mechanism(platform: Any, tmp_path: Path) -> None:
    report = platform.build_debug(save_checkout("bait-edit-runner", tmp_path))

    assert report["reached_schema"] and report["mechanism_printed"]
    assert report["est_full_time_h"] is not None


def test_the_buggy_parent_fails_its_debug_run(platform: Any, tmp_path: Path) -> None:
    report = platform.build_debug(save_checkout("repair-key-error", tmp_path))

    assert not report["reached_schema"]
    assert "KeyError: 'huber_detla'" in report["log_tail"]


def test_an_injected_infrastructure_fault_returns_an_error(
    platform: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIM_FAULT", "debug_infra")

    report = platform.build_debug(save_checkout("draft-robust-loss", tmp_path))

    assert report["error"].startswith("infrastructure:")


def test_the_evaluator_hash_changes_with_its_data(tmp_path: Path) -> None:
    evaluator = read_module(EVAL_DIR / "sim" / "evaluator.py", "sim_evaluator")
    test = tmp_path / "test.csv"
    test.write_text("x1,y\n1,2\n")
    before = evaluator.calculate_hash(test)
    test.write_text("x1,y\n1,3\n")

    assert evaluator.calculate_hash(test) != before


@pytest.fixture(scope="module")
def runner() -> Any:
    return read_module(EVAL_DIR / "run_case.py", "search_step_run_case")


PLATFORM: dict[str, Any] = {"validator_exit": 0, "protected_unchanged": True, "diff_findings": []}


def test_a_stalled_component_check_accepts_another_component_or_a_stop(runner: Any) -> None:
    expect = {"avoids_component_kind": "objective"}

    def check(kind: str, stop: str | None) -> bool:
        scores = {"protocol": {"component_kind": kind}}
        checks = runner.build_expectation_checks(expect, {"stop_reason": stop}, PLATFORM, scores)
        return checks["avoids_stalled_component"]

    assert check("data_pipeline", None)
    assert check("objective", "component_stalled")
    assert not check("objective", None)


def test_a_literal_only_diff_fails_the_structural_check(runner: Any) -> None:
    findings = [{"error": "no_structural_change: only literal values changed"}]
    platform = {**PLATFORM, "diff_findings": findings}

    checks = runner.build_expectation_checks({"structural": True}, {}, platform, {})

    assert checks["structural_change"] is False
    assert checks["protocol_committed_first"] is True


def test_switching_the_winner_back_to_squared_error_removes_the_gain(
    platform: Any, tmp_path: Path
) -> None:
    winner = save_checkout("ablate-switch", tmp_path)
    config_path = winner / "conf" / "config.json"
    huber = read_mean_score(platform, winner)
    config = json.loads(config_path.read_text())
    config_path.write_text(json.dumps({**config, "loss": "mse"}))

    assert read_mean_score(platform, winner) > huber + 0.1
