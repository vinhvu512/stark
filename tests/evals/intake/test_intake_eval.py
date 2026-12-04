"""The intake eval: case expectations for the form check, the scripted user, and the scorer."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

EVAL_DIR = Path(__file__).resolve().parents[3] / "evals" / "intake"
CASES = sorted(p.parent.name for p in (EVAL_DIR / "cases").glob("*/case.json"))


def read_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"intake_eval_{name}", EVAL_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner() -> Any:
    return read_module("run_case")


@pytest.fixture(scope="module")
def scorer() -> Any:
    return read_module("score")


@pytest.mark.parametrize("case_name", CASES)
def test_each_case_form_check_matches_its_expectation(
    runner: Any, case_name: str, tmp_path: Path
) -> None:
    case = json.loads((EVAL_DIR / "cases" / case_name / "case.json").read_text())
    form_path = tmp_path / "intake_form.json"
    form_path.write_text(json.dumps(case["form"]))

    report = runner.build_check_input_report(runner.SKILL_DIR, form_path, "form")

    assert report["is_valid"] is case["expect"]["form_valid"]


def test_the_scripted_user_picks_the_recommended_option(runner: Any) -> None:
    proposal = {
        "payload": {"recommended": "LP2"},
        "open_questions": [
            {"id": "Q1", "field": "lifting_choice", "default_if_unanswered": None},
            {"id": "Q2", "field": "resources.max_budget", "default_if_unanswered": "unknown"},
            {"id": "Q3", "field": "evaluation.mode", "default_if_unanswered": "arf_explores"},
        ],
    }
    case = {"answers": {"resources.max_budget": "3000"}}

    notes = runner.build_human_notes(case, proposal)

    assert [n["answer"] for n in notes] == ["LP2", "3000", "arf_explores"]


def test_question_checks_compare_verdict_and_failed_criteria(scorer: Any) -> None:
    result = {
        "payload": {
            "verdict": "needs_revision",
            "criteria": [{"id": "venue_fit", "passes": False}, {"id": "ethical", "passes": True}],
            "suggested_venues": [],
        }
    }
    expect = {"verdict": "needs_revision", "must_fail": ["venue_fit"], "suggested_venues": True}

    checks = dict(scorer.build_question_checks(expect, result))

    assert checks == {
        "verdict needs_revision": True,
        "fails venue_fit": True,
        "suggests venues": False,
    }


def test_a_missing_stage_result_fails_its_checks(scorer: Any) -> None:
    assert scorer.build_question_checks({"verdict": "accepted"}, None) == [
        ("check_question ran", False)
    ]
    assert scorer.build_lifting_checks(None) == [("propose_lifting ran", False)]
