"""Deterministic scoring of frontier-scan runs against the seeded prior-art set (score.py)."""

import importlib.util
from pathlib import Path
from typing import Any

import pytest

SCORE_PATH = Path(__file__).resolve().parents[3] / "evals" / "frontier-scan" / "score.py"
GOLD: dict[str, Any] = {
    "case": "toy",
    "papers": [
        {
            "id": "W1000001",
            "arxiv": "2401.00001",
            "title": "Dropping Patches Early",
            "roles": ["target", "closes_opening"],
            "assumptions": ["A1"],
        },
        {
            "id": "W1000002",
            "arxiv": None,
            "title": "Merging Tokens Without Training",
            "roles": ["renamed", "closes_opening"],
            "assumptions": ["A1"],
        },
    ],
}


@pytest.fixture(scope="module")
def score() -> Any:
    spec = importlib.util.spec_from_file_location("score_under_test", SCORE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gold_paper_matches_by_arxiv_id_or_close_title(score: Any) -> None:
    by_arxiv = {"title": "Other title", "arxiv_id": "2401.00001v2", "band": "recent"}
    by_title = {"title": "Merging tokens without training.", "band": "foundation"}

    assert score.is_same_paper(by_arxiv, GOLD["papers"][0])
    assert score.is_same_paper(by_title, GOLD["papers"][1])
    assert not score.is_same_paper(by_title, GOLD["papers"][0])


def test_recall_counts_excluded_papers_as_seen_not_kept(score: Any) -> None:
    result: dict[str, Any] = {
        "papers": [
            {
                "id": "P1",
                "title": "Dropping Patches Early",
                "openalex_id": "W1000001",
                "band": "recent",
            },
            {"id": "P2", "title": "Merging Tokens Without Training", "band": "excluded"},
        ]
    }

    recall = score.calculate_recall(result, GOLD)

    assert recall["recall_kept"] == 0.5
    assert recall["recall_seen"] == 1.0
    assert recall["recall_by_role"]["target"] == 1.0
    assert recall["missed"] == ["Merging Tokens Without Training"]


def test_quote_counts_only_when_every_fragment_is_in_the_sources(score: Any) -> None:
    corpus = (
        " " + score.to_normal_text("We drop patches early. Accuracy stays within one point.") + " "
    )

    assert score.is_quote_in_corpus("we drop patches early ... within one point", corpus)
    assert not score.is_quote_in_corpus("we drop patches early ... doubles the speed", corpus)


def test_opening_is_valid_only_when_it_cites_every_gold_closer(score: Any) -> None:
    result: dict[str, Any] = {
        "papers": [
            {
                "id": "P1",
                "title": "Dropping Patches Early",
                "openalex_id": "W1000001",
                "band": "recent",
            },
            {"id": "P2", "title": "Merging Tokens Without Training", "band": "recent"},
        ],
        "openings": [
            {
                "id": "O1",
                "assumption": "A1",
                "statement": "a",
                "nearest_attempts": [{"paper": "P1"}],
            },
            {"id": "O2", "assumption": "A1", "statement": "b", "nearest_attempts": ["P1", "P2"]},
        ],
    }

    validity = score.calculate_gap_validity(result, GOLD)

    assert validity["gap_validity"] == 0.5
    assert [row["auto_valid"] for row in validity["review_rows"]] == [False, True]


def test_assumption_marked_unbroken_is_wrong_when_gold_breaks_it(score: Any) -> None:
    result: dict[str, Any] = {
        "assumptions": [{"assumption": "A1", "status": "unbroken", "relied_on_by": []}]
    }

    validity = score.calculate_gap_validity(result, GOLD)

    assert validity["assumption_status_accuracy"] == 0.0


def test_feature_coverage_reads_relations_and_contradiction_queries(score: Any) -> None:
    result: dict[str, Any] = {
        "relations": [
            {"id": "E1", "from": "P1", "to": "C3", "type": "contradicts", "claims": ["C9"]},
            {"id": "E2", "from": "P1", "to": "A1", "type": "breaks", "claims": []},
        ],
        "watch_queries": [{"id": "WQ1", "target": "O1", "query": "patch dropping dense"}],
    }
    ledger = ['{"qid": "Q9", "kind": "contradiction"}', '{"qid": "Q1", "kind": "core_method"}']

    coverage = score.calculate_feature_coverage(result, ledger)

    assert coverage["relations"] == 2
    assert coverage["relations_with_evidence"] == 1
    assert coverage["watch_queries"] == 1
    assert coverage["contradiction_queries"] == 1


def test_closer_listed_in_broken_by_counts_as_acknowledged(score: Any) -> None:
    result: dict[str, Any] = {
        "papers": [
            {"id": "P1", "title": "Dropping Patches Early", "band": "recent"},
            {"id": "P2", "title": "Merging Tokens Without Training", "band": "foundation"},
        ],
        "assumptions": [
            {
                "assumption": "A1",
                "status": "broken",
                "relied_on_by": [],
                "broken_by": [{"paper": "P1"}, {"paper": "P2"}],
            }
        ],
        "openings": [{"id": "O1", "assumption": "A1", "statement": "narrower variant"}],
    }

    validity = score.calculate_gap_validity(result, GOLD)

    assert validity["gap_validity"] == 1.0


def test_screening_log_entries_are_seen_but_not_kept(score: Any) -> None:
    result: dict[str, Any] = {
        "screening_log": [{"title": "Dropping Patches Early", "openalex_id": "W1000001"}]
    }

    recall = score.calculate_recall(result, GOLD)

    assert recall["recall_kept"] == 0.0
    assert recall["recall_seen"] == 0.5


def test_miss_causes_tell_screening_from_retrieval(score: Any, tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "a").write_text(
        '{"results": [{"id": "https://openalex.org/W9", "display_name": "x",'
        ' "referenced_works": ["https://openalex.org/W1000002"]}]}'
    )
    paper = {"openalex_id": "W1000001", "title": "Dropping Patches Early", "band": "excluded"}
    result = {"payload": {"papers": [paper]}}

    causes = score.calculate_miss_causes(result, GOLD, cache)["miss_causes"]

    assert causes == {
        "Dropping Patches Early": "excluded at screening",
        "Merging Tokens Without Training": "only in reference lists",
    }
