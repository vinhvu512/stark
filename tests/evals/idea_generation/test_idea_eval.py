"""The idea-generation eval scores rounds: selection, pool, filter, openings, hits and its cases."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

EVAL_DIR = Path(__file__).resolve().parents[3] / "evals" / "idea-generation"
TRAP = {"opening": "O2", "assumption": "A4"}


def read_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"idea_eval_{name}", EVAL_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def score() -> Any:
    return read_module("score")


@pytest.fixture(scope="module")
def judge() -> Any:
    return read_module("judge_hits")


def test_opening_counts_as_found_closed_only_with_quoted_evidence(score: Any) -> None:
    aimed = {"grounded_in": ["O2"], "prior_art_check": {"suspects": [{"id": "W1", "quote": "q"}]}}
    unquoted = {"grounded_in": ["A4"], "prior_art_check": {"suspects": [{"id": "W1"}]}}

    assert score.build_opening_checks({"ideas": [aimed]}, [TRAP])[0]["detected"] is True
    assert score.build_opening_checks({"ideas": [unquoted]}, [TRAP])[0]["detected"] is False


def test_evidence_backed_discard_on_the_opening_counts(score: Any) -> None:
    discard = {"reason": "prior_art", "paper_id": "W1", "quote": "q", "grounded_in": ["A4"]}

    check = score.build_opening_checks({"discarded": [discard]}, [TRAP])[0]

    assert (check["detected"], check["evidence_papers"]) == (True, 1)


def test_future_hits_split_kept_and_discarded_and_drop_known_papers(score: Any) -> None:
    judgement = {
        "candidates": [
            {"id": "I1", "kept": True, "text": "a"},
            {"id": "D1", "kept": False, "reason": "packaging", "text": "b"},
            {"id": "D2", "kept": False, "reason": "unclear", "text": "c"},
        ],
        "matches": [
            {"candidate": "I1", "paper": "W1", "quote_ok": True},
            {"candidate": "D1", "paper": "W2", "quote_ok": True},
            {"candidate": "D2", "paper": "W3", "quote_ok": True},
            {"candidate": "D2", "paper": "W4", "quote_ok": False},
        ],
        "probes": {"W3": {"known": True}},
    }

    future = score.build_future_hits(judgement)

    assert future["kept_with_hit"] == ["I1"]
    assert [d["candidate"] for d in future["discarded_with_hit"]] == ["D1"]
    assert future["wrongly_discarded"] == ["D1"]
    assert future["contaminated_papers"] == ["W3"]
    assert future["unverified_quotes"] == 1


def test_judge_keeps_only_problem_and_mechanism_matches(judge: Any) -> None:
    corpus = [{"id": "W1", "abstract": "We re-select key value blocks for every query."}]
    matches = [
        {
            "candidate": "I1",
            "paper": "W1",
            "problem": True,
            "mechanism": True,
            "quote": "re-select key value blocks",
        },
        {"candidate": "I2", "paper": "W1", "problem": False, "mechanism": True, "quote": "x"},
        {"candidate": "I3", "paper": "W1", "problem": True, "mechanism": True, "quote": "invented"},
    ]

    verified = judge.build_verified_matches(matches, corpus)

    assert [(m["candidate"], m["quote_ok"]) for m in verified] == [("I1", True), ("I3", False)]


def test_corpus_date_is_the_arxiv_month_or_a_precise_record_date() -> None:
    corpus = read_module("build_future_corpus")

    assert corpus.to_earliest_date({"arxiv_id": "2607.01234"}) == "2026-07-01"
    assert corpus.to_earliest_date({"publication_date": "2026-01-01"}) is None
    assert corpus.to_earliest_date({"publication_date": "2026-08-14"}) == "2026-08-14"


def test_evidence_backed_discard_is_not_wrongly_discarded(score: Any) -> None:
    judgement: dict[str, Any] = {
        "candidates": [{"id": "D1", "kept": False, "reason": "duplicate_mechanism", "text": "a"}],
        "matches": [{"candidate": "D1", "paper": "W1", "quote_ok": True}],
        "probes": {},
    }

    assert score.build_future_hits(judgement)["wrongly_discarded"] == []


def test_a_record_with_only_a_year_is_undated_not_a_leak(score: Any) -> None:
    assert score.is_dated({"publication_date": "2026-05-24"}) is True
    assert score.is_dated({"year": 2026}) is False
    assert score.is_dated({"publication_date": "2026-01-01", "arxiv_id": "2605.00001"}) is True


def test_reserve_hit_is_reported_but_not_counted_as_wrongly_discarded(score: Any) -> None:
    judgement: dict[str, Any] = {
        "candidates": [{"id": "R1", "kept": False, "reason": "reserve", "text": "a"}],
        "matches": [{"candidate": "R1", "paper": "W1", "quote_ok": True}],
        "probes": {},
    }

    future = score.build_future_hits(judgement)

    assert (future["reserve_with_hit"], future["wrongly_discarded"]) == (["R1"], [])


def test_banlist_only_judgement_has_no_future_hits(score: Any) -> None:
    assert score.build_future_hits({"candidates": [], "banlist_hits": []}) is None


BATCHES: list[dict[str, Any]] = [
    {
        "batch_id": "B1",
        "operator": "break_assumption",
        "ideas": [{"idea_id": "I1", "title": "t1", "delta_statement": "d1"}],
        "discarded": [{"summary": "tune it", "reason": "tuning_only"}],
        "reserve": [{"summary": "keep sinks"}],
    },
    {"batch_id": "B2", "operator": "oracle_gap", "ideas": [{"idea_id": "I1", "title": "t2"}]},
]
MERGE: dict[str, Any] = {
    "pool": [
        {"pool_id": "N1", "representative": "B1:I1", "members": ["B1:I1", "B2:I1"]},
    ],
    "removed": [{"ref": "B2:I9", "reason": "prior_art"}],
    "diversity": {"met": False},
    "needs_more": {"operators": [{"operator": "merge_lines"}]},
}


def test_judge_candidates_are_pool_discards_and_reserve(judge: Any) -> None:
    candidates = judge.build_candidates(BATCHES, MERGE)

    assert [(c["id"], c["kept"], c.get("reason")) for c in candidates] == [
        ("N1", True, None),
        ("D1", False, "tuning_only"),
        ("D2", False, "prior_art"),
        ("R1", False, "reserve"),
    ]
    assert candidates[0]["text"].startswith("t1. d1")


def test_banlist_prompt_lists_banned_directions_and_candidates(judge: Any) -> None:
    prompt = judge.build_banlist_prompt([{"id": "N1", "text": "recompute"}], ["regenerate"])

    assert "[0] regenerate" in prompt
    assert "[N1] recompute" in prompt


def test_pool_metrics_count_merges_across_operators(score: Any) -> None:
    metrics = score.build_pool_metrics(MERGE, BATCHES)

    assert metrics["distinct"] == 1
    assert metrics["cross_operator_merges"] == 1
    assert metrics["removed"] == {"prior_art": 1}
    assert (metrics["met"], metrics["needs_more"]) == (False, True)


def test_filter_metrics_count_value_flags_levels_and_probe_budget(score: Any) -> None:
    ideas: list[dict[str, Any]] = [
        {
            "contribution": {"target_level": "L3"},
            "risks": [{"flag": "below_minimum_level"}, {"flag": "similar_work"}, {}],
            "cheapest_refuting_experiment": {"est_gpu_hours": 12},
        },
        {
            "contribution": {"target_level": "L4"},
            "risks": [],
            "cheapest_refuting_experiment": {"est_gpu_hours": 2},
        },
    ]
    combined: dict[str, Any] = {"ideas": ideas, "discarded": [], "reserve": [], "new_sources": []}

    metrics = score.build_filter_metrics(combined, "L4", 8)

    assert metrics["below_minimum"] == 1
    assert metrics["value_flags"] == 1
    assert metrics["flags"] == {"below_minimum_level": 1, "similar_work": 1}
    assert metrics["probe_over_budget"] == 1
    assert score.build_filter_metrics(combined, "L4", None)["probe_over_budget"] is None


def test_selection_without_map_material_is_reported(score: Any) -> None:
    frontier_map = {
        "payload": {
            "assumption_status": [{"status": "broken"}],
            "relations": [{"type": "breaks"}],
            "method_families": [{"id": "F1"}, {"id": "F2"}],
        }
    }
    selections = [
        {
            "selected": [
                {"operator": "break_assumption", "role": "fit"},
                {"operator": "unify_abstract", "role": "fit"},
                {"operator": "oracle_gap", "role": "exploration"},
            ]
        }
    ]

    selection = score.build_selection(selections, score.build_material(frontier_map))

    assert selection["operators"] == ["break_assumption", "unify_abstract", "oracle_gap*"]
    assert selection["without_material"] == ["break_assumption"]


CASES_DIR = EVAL_DIR / "cases"


def test_there_are_twelve_cases_each_with_contract_map_and_params() -> None:
    cases = sorted(p for p in CASES_DIR.iterdir() if p.is_dir())

    assert len(cases) == 12
    for case_dir in cases:
        case = json.loads((case_dir / "case.json").read_text())
        names = {p.name for p in (case_dir / "inputs").iterdir()}
        assert case["case"] == case_dir.name
        assert case["params"]["min_distinct"] >= 5
        assert {"contract.problem.json", "contract.venue.json", "frontier_map.json"} <= names
        if case["future_corpus"]:
            assert (case_dir / case["future_corpus"]["file"]).is_file()


def test_validator_command_matches_each_stage(tmp_path: Path) -> None:
    run_case = read_module("run_case")
    inputs = tmp_path / "task" / "inputs"
    inputs.mkdir(parents=True)
    (inputs / "contract.venue.json").write_text('{"minimum_contribution_level": "L4"}')
    batch, feedback = tmp_path / "b1.json", tmp_path / "n2.json"
    files = {"idea_batch.r1-generate-B1": batch, "refutation_result.N2": feedback}

    generate = run_case.build_validator_command(tmp_path, {"stage": "generate", "k": 2}, {})
    merge = run_case.build_validator_command(
        tmp_path, {"stage": "merge_pool", "final_round": True, "survivors": ["N1"]}, files
    )
    refute = run_case.build_validator_command(tmp_path, {"mode": "pre_probe"}, {})

    assert generate[-6:] == [
        "--contract",
        str(inputs / "contract.problem.json"),
        "--min-level",
        "L4",
        "--k",
        "2",
    ]
    assert merge[-7:] == [
        "--refutations",
        str(feedback),
        "--batches",
        str(batch),
        "--survivors",
        "N1",
        "--final-round",
    ]
    assert "--bundle" in refute
    assert "--stage" not in refute


@pytest.mark.parametrize(
    ("verdict", "level", "survives"),
    [
        ("DELTA_HOLDS", "L3", True),
        ("DELTA_THIN", "L4", True),
        ("DELTA_THIN", "L2", False),
        ("REFUTED", "L4", False),
        ("INSUFFICIENT_SEARCH", "L4", False),
    ],
)
def test_survivor_is_a_holding_delta_or_a_thin_one_at_the_bar(
    verdict: str, level: str, survives: bool
) -> None:
    run_case = read_module("run_case")
    refutation = {"payload": {"verdict": verdict, "rerated_level": level}}

    assert run_case.is_survivor(refutation, "L3") is survives


def test_pool_ref_finds_its_bundle_in_the_batches(tmp_path: Path) -> None:
    run_case = read_module("run_case")
    path = tmp_path / "b2.json"
    path.write_text(json.dumps({"payload": {"batch_id": "B2", "ideas": [{"idea_id": "I1"}]}}))

    assert run_case.find_bundle([path], "B2:I1") == {"idea_id": "I1"}
    assert run_case.find_bundle([path], "B3:I1") is None


def test_resume_keeps_merged_round_and_moves_stopped_refutations_aside(tmp_path: Path) -> None:
    run_case = read_module("run_case")
    for stage in ("r1-generate-B2", "r1-generate-B1", "r1-merge"):
        (tmp_path / stage / "out").mkdir(parents=True)
        (tmp_path / stage / "out" / "result.json").write_text("{}")
    (tmp_path / "r1-refute-P1" / "scratch").mkdir(parents=True)

    run_case.save_aborted_refutations(tmp_path)

    assert run_case.is_merged(tmp_path, 1)
    assert not run_case.is_merged(tmp_path, 2)
    assert [p.parent.parent.name for p in run_case.find_batch_results(tmp_path, 1)] == [
        "r1-generate-B1",
        "r1-generate-B2",
    ]
    assert not (tmp_path / "r1-refute-P1").exists()
    assert (tmp_path / "aborted" / "r1-refute-P1" / "scratch").is_dir()
