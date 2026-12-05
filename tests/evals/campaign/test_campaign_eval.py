"""End-to-end campaign eval: contract views, tournament staging, match records and the ranking."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

EVAL_DIR = Path(__file__).resolve().parents[3] / "evals" / "campaign"
CRITERIA: tuple[str, ...] = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)


def read_module() -> Any:
    spec = importlib.util.spec_from_file_location("campaign_run_case", EVAL_DIR / "run_case.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


campaign = read_module()


def build_contract_result() -> dict[str, Any]:
    return {
        "payload": {
            "contract": {
                "problem": {"research_question": "Q?", "lifted_problem": "L"},
                "target": {"venue": "ICIP 2027", "tier": "B", "fields": ["cv"]},
                "contribution_bar": {"minimum_contribution_level": "L2"},
                "resources": {"user_hardware": {"gpus": "1x RTX 4090"}},
                "taste": {},
            },
            "lifting_chain": [{"level": 0, "statement": "s", "why_up": "w"}],
            "resolved_sources": [{"id": "W1"}],
        }
    }


def test_views_carry_the_chain_the_papers_and_the_minimum_level():
    views = campaign.build_views(build_contract_result())

    assert set(views) == {"contract.problem", "contract.venue", "contract.resources"}
    assert views["contract.problem"]["lifting_chain"][0]["level"] == 0
    assert views["contract.problem"]["intake_papers"] == [{"id": "W1"}]
    assert views["contract.venue"]["minimum_contribution_level"] == "L2"
    assert views["contract.venue"]["tier"] == "B"


def test_refutation_keeps_only_the_tournament_fields_and_six_candidates():
    result = {
        "payload": {
            "verdict": "DELTA_THIN",
            "rerated_level": "L2",
            "search_boundary": "not shown to the judge",
            "candidates": [{"id": i} for i in range(9)],
        }
    }

    refutation = campaign.build_refutation(result)

    assert "search_boundary" not in refutation
    assert len(refutation["candidates"]) == 6


def save_match(label_dir: Path, pair: str, x: str, picks: dict[str, str], **extra: Any) -> None:
    folder = label_dir / "case" / "r1" / pair / f"{x}-first"
    (folder / "out").mkdir(parents=True)
    y = next(side for side in pair.split("-") if side != x)
    (folder / "meta.json").write_text(json.dumps({"x": x, "y": y}))
    criteria = [{"criterion": c, "verdict": picks.get(c, "tie")} for c in CRITERIA]
    result = {"outcome": extra.get("outcome", "complete"), "payload": {"criteria": criteria}}
    (folder / "out" / "result.json").write_text(json.dumps(result))


def test_records_skip_blocked_matches_and_the_ranking_selects_the_consistent_winner(
    tmp_path: Path,
):
    every_x = dict.fromkeys(CRITERIA, "X")
    every_y = dict.fromkeys(CRITERIA, "Y")
    save_match(tmp_path, "P1-P2", "P1", every_x)
    save_match(tmp_path, "P1-P2", "P2", every_y)
    save_match(tmp_path, "P1-P3", "P1", every_x)
    save_match(tmp_path, "P1-P3", "P3", every_y)
    save_match(tmp_path, "P2-P3", "P2", {}, outcome="blocked")

    records = campaign.read_match_records(tmp_path)
    ranking = campaign.build_ranking(records, ["P1", "P2", "P3"])

    assert len(records) == 4
    assert ranking["selection"]["selected"] == "P1"
    assert ranking["overall_formula"].startswith("provisional")


@pytest.mark.parametrize("case_dir", sorted(p for p in (EVAL_DIR / "cases").iterdir()))
def test_every_case_has_a_form_a_scripted_user_and_all_three_intake_stages(case_dir: Path):
    case = json.loads((case_dir / "case.json").read_text())

    assert case["case"] == case_dir.name
    assert case["form"]["research_question"].endswith("?")
    assert case["stages"] == ["check_question", "propose_lifting", "write_contract"]
    assert {"resources.user_hardware", "resources.max_budget"} <= set(case["answers"])
    assert case["idea_params"]["refute"] is True
