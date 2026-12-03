"""Request budget, circuit breaker and arXiv fallback of the frontier-scan literature client."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

LIT_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "frontier-scan"
    / "scripts"
    / "lit.py"
)


def skip_sleep(seconds: float) -> None:
    del seconds


def find_no_papers(args: object) -> list[dict[str, object]]:
    del args
    return []


@pytest.fixture
def lit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A fresh lit.py module with scratch in tmp_path and no real sleeping."""
    monkeypatch.setenv("ARF_SCRATCH", str(tmp_path))
    monkeypatch.setenv("LIT_HOST_DIR", str(tmp_path / "host"))
    monkeypatch.delenv("LIT_MAX_REQUESTS", raising=False)
    spec = importlib.util.spec_from_file_location("lit_under_test", LIT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.time, "sleep", skip_sleep)
    return module


def build_counting_reader(calls: list[str], *, error: Exception | None = None) -> Any:
    def read_once(url: str, headers: dict[str, str]) -> bytes:
        calls.append(url)
        if error is not None:
            raise error
        return b'{"ok": true}'

    return read_once


def test_budget_refuses_requests_once_spent(lit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setenv("LIT_MAX_REQUESTS", "2")
    monkeypatch.setattr(lit, "read_once", build_counting_reader(calls))

    lit.read_url("openalex", "https://example.org/a")
    lit.read_url("openalex", "https://example.org/b")
    with pytest.raises(lit.BudgetError):
        lit.read_url("openalex", "https://example.org/c")

    assert len(calls) == 2


def test_cache_hits_do_not_spend_the_budget(lit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setenv("LIT_MAX_REQUESTS", "1")
    monkeypatch.setattr(lit, "read_once", build_counting_reader(calls))

    first = lit.read_url("openalex", "https://example.org/a")
    second = lit.read_url("openalex", "https://example.org/a")

    assert first == second
    assert len(calls) == 1
    assert lit.read_usage()["cache_hits"] == {"openalex": 1}


def test_breaker_skips_a_source_after_three_outages(
    lit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    outage = lit.RetryableError("HTTP 503", 0.0)
    monkeypatch.setattr(lit, "read_once", build_counting_reader(calls, error=outage))

    for index in range(3):
        with pytest.raises(lit.OutageError):
            lit.read_url("arxiv", f"https://example.org/{index}")
    with pytest.raises(lit.CircuitOpenError):
        lit.read_url("arxiv", "https://example.org/next")

    assert len(calls) == 6  # one retry per outage, nothing after the breaker opened


def test_breaker_is_per_source(lit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    outage = lit.RetryableError("HTTP 503", 0.0)
    monkeypatch.setattr(lit, "read_once", build_counting_reader([], error=outage))
    for index in range(3):
        with pytest.raises(lit.OutageError):
            lit.read_url("arxiv", f"https://example.org/{index}")

    monkeypatch.setattr(lit, "read_once", build_counting_reader([]))

    assert lit.read_url("openalex", "https://example.org/other") == b'{"ok": true}'


def test_not_found_answers_never_open_the_breaker(
    lit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    not_found = lit.SourceError("HTTP 404")
    monkeypatch.setattr(lit, "read_once", build_counting_reader(calls, error=not_found))

    for index in range(5):
        with pytest.raises(lit.SourceError) as raised:
            lit.read_url("openalex", f"https://example.org/{index}")
        assert not isinstance(raised.value, lit.CircuitOpenError)

    assert len(calls) == 5


def test_usage_reports_the_budget_left(
    lit: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIT_MAX_REQUESTS", "10")
    monkeypatch.setattr(lit, "read_once", build_counting_reader([]))
    lit.read_url("openalex", "https://example.org/a")
    lit.read_url("arxiv", "https://example.org/b")

    assert lit.main(["usage"]) == 0
    usage = json.loads(capsys.readouterr().out)

    assert usage["spent"] == 2
    assert usage["left"] == 8
    assert usage["open_breakers"] == []


def test_search_records_the_query_kind_in_the_ledger(
    lit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(lit, "read_once", build_counting_reader([]))
    monkeypatch.setattr(lit, "read_openalex_search", find_no_papers)

    lit.main(["search", "--query", "token pruning fails", "--qid", "Q9", "--kind", "contradiction"])

    ledger = (tmp_path / "lit" / "ledger.jsonl").read_text().splitlines()
    assert json.loads(ledger[-1])["kind"] == "contradiction"


def find_arxiv_only_papers(args: Any) -> list[dict[str, object]]:
    assert args.arxiv_only is True
    return []


def test_blocked_api_is_skipped_after_one_request(
    lit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    blocked = lit.BlockedError("HTTP 403")
    monkeypatch.setattr(lit, "read_once", build_counting_reader(calls, error=blocked))

    with pytest.raises(lit.BlockedError):
        lit.read_url("arxiv", "https://export.arxiv.org/api/query?a")
    with pytest.raises(lit.CircuitOpenError, match="blocked this machine"):
        lit.read_url("arxiv", "https://export.arxiv.org/api/query?b")

    assert len(calls) == 1
    assert lit.read_usage()["blocked"] == {"arxiv": True}


def test_refused_web_page_does_not_block_the_web(lit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    refused = lit.BlockedError("HTTP 403")
    monkeypatch.setattr(lit, "read_once", build_counting_reader(calls, error=refused))

    for index in range(4):
        with pytest.raises(lit.BlockedError):
            lit.read_url("web", f"https://example.org/{index}")

    assert len(calls) == 4


def test_blocked_arxiv_search_falls_back_to_openalex_arxiv_copies(
    lit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(lit, "read_once", build_counting_reader([], error=lit.BlockedError("403")))
    monkeypatch.setattr(lit, "read_openalex_search", find_arxiv_only_papers)

    exit_code = lit.main(["search", "--query", "kv cache", "--qid", "Q1", "--source", "arxiv"])

    ledger = json.loads((tmp_path / "lit" / "ledger.jsonl").read_text().splitlines()[-1])
    assert exit_code == 0
    assert ledger["fallback"] == "openalex_arxiv_only"


def test_arxiv_pages_share_the_arxiv_api_spacing(lit: Any) -> None:
    assert lit.resolve_spacing_key("web", "https://arxiv.org/html/2402.02750") == "arxiv"
    assert lit.resolve_spacing_key("web", "https://example.org/paper.pdf") == "web"


def test_cutoff_hides_later_work_and_blanks_later_counts(lit: Any) -> None:
    early = {"kind": "paper", "publication_date": "2024-03-01", "arxiv_id": "2402.00001"}
    late_version = {"kind": "paper", "publication_date": "2024-03-01", "arxiv_id": "2407.00001"}
    counted = {**early, "cited_by_count": 900, "citations_per_month": 30.0}

    assert lit.to_time_capped_record(late_version, "2024-05-31") is None
    assert (
        lit.to_time_capped_record({"kind": "paper", "title": "x", "year": None}, "2024-05-31")
        is None
    )
    assert lit.to_time_capped_record(counted, "2024-05-31")["cited_by_count"] is None
    assert lit.to_time_capped_record({"kind": "gap", "error": "x"}, "2024-05-31") is not None


def test_cutoff_turns_a_later_verdict_into_not_found(
    lit: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIT_UNTIL", "2024-05-31")

    lit.publish_record({"kind": "verdict", "id": "X", "verdict": "verified", "year_found": 2025})
    lit.publish_record({"kind": "paper", "publication_date": "2025-01-01", "title": "Later"})

    printed = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert printed == [{"kind": "verdict", "id": "X", "verdict": "not_found"}]


def test_cutoff_adds_a_date_filter_and_reads_first_versions(
    lit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setenv("LIT_UNTIL", "2024-05-31")
    monkeypatch.setattr(lit, "read_once", build_counting_reader(calls))

    lit.read_openalex_works([], sort=None, limit=5, search="kv cache")

    assert "to_publication_date:2024-05-31" in calls[0]
    assert lit.resolve_fulltext_locations("2402.02750")[1] == "https://arxiv.org/pdf/2402.02750v1"
    with pytest.raises(lit.SourceError, match="after LIT_UNTIL"):
        lit.resolve_fulltext_locations("2406.02069")


def test_cutoff_keeps_only_the_preprint_of_a_later_version(lit: Any) -> None:
    published_later = {
        "kind": "paper",
        "publication_date": "2024-01-01",
        "arxiv_id": "2404.14469",
        "doi": "10.52202/079017-0722",
        "venue": "NeurIPS",
        "abstract": "camera-ready text",
    }

    capped = lit.to_time_capped_record(published_later, "2024-05-31")

    assert capped is not None
    assert (capped["doi"], capped["venue"], capped["abstract"]) == (None, None, "")
    assert lit.to_time_capped_record({**published_later, "arxiv_id": None}, "2024-05-31") is None


# Venue classification and citation helpers


def test_a_core_a_star_venue_outside_the_curated_list_is_classified_by_acronym(lit: Any) -> None:
    fields = lit.build_venue_fields(["Some Renamed Venue (DAC)"], "other")

    assert (fields["venue_class"], fields["venue_acronym"], fields["core_rank"]) == (
        "astar",
        "DAC",
        "A*",
    )


def test_a_core_a_venue_is_classified_by_title(lit: Any) -> None:
    fields = lit.build_venue_fields(
        [
            "Proceedings of the 2024 Conference of the North American Chapter of the Association"
            " for Computational Linguistics: Human Language Technologies"
        ],
        "other",
    )

    assert (fields["venue_class"], fields["venue_acronym"], fields["core_rank"]) == (
        "a",
        "NAACL",
        "A",
    )


def test_journals_and_series_never_match_a_conference_by_shared_words(lit: Any) -> None:
    names = ["Machine Learning", "Neural Networks", "Proceedings of Machine Learning Research"]

    assert [lit.build_venue_fields([n], "other")["core_rank"] for n in names] == ["not found"] * 3


def test_an_unknown_venue_is_reported_as_not_found_not_as_low_rank(lit: Any) -> None:
    fields = lit.build_venue_fields(["Journal of Things Nobody Ranks"], "other")

    assert fields["venue_class"] == "other" and fields["core_rank"] == "not found"


def test_findings_and_workshops_never_match_a_core_conference(lit: Any) -> None:
    fields = lit.build_venue_fields(["Findings of the Association (EMNLP)"], "other")

    assert fields["core_rank"] == "not found"


def test_field_aliases_resolve_and_unknown_fields_fail_loudly(lit: Any) -> None:
    nlp_venues = {v["acronym"] for v in lit.resolve_venue_selection("ml,nlp")}

    assert {"ICML", "ACL", "EMNLP"} <= nlp_venues
    with pytest.raises(lit.SourceError, match="unknown field or venue"):
        lit.resolve_venue_selection("ml,biology")


def test_a_work_the_id_filter_misses_is_fetched_by_id(
    lit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetched: list[str] = []

    def find_first_work(filters: list[str], **options: Any) -> list[dict[str, Any]]:
        del filters, options
        return [{"id": "https://openalex.org/W1", "display_name": "one"}]

    def get_work(identifier: str) -> dict[str, Any]:
        fetched.append(identifier)
        return {"id": f"https://openalex.org/{identifier}", "display_name": "two"}

    monkeypatch.setattr(lit, "read_openalex_works", find_first_work)
    monkeypatch.setattr(lit, "get_openalex_work", get_work)

    papers = lit.read_openalex_batch(["W1", "W2"], "roots")

    assert fetched == ["W2"]
    assert [p["openalex_id"] for p in papers] == ["W1", "W2"]


def test_every_printed_paper_is_logged_as_seen(lit: Any, tmp_path: Path) -> None:
    lit.publish_record({"kind": "paper", "openalex_id": "W7", "title": "Pivotal Tokens"})
    lit.publish_record({"kind": "gap", "source": "openalex"})

    seen = (tmp_path / "lit" / "seen.jsonl").read_text().splitlines()
    assert [json.loads(line)["openalex_id"] for line in seen] == ["W7"]


def test_pool_holds_frequent_references_and_assumption_matches_and_never_shrinks(
    lit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def read_references(ids: list[str]) -> dict[str, list[str]]:
        return {i: ["W100", "W200"] if i != "W3" else ["W100"] for i in ids}

    def read_batch(ids: list[str], found_by: str) -> list[dict[str, Any]]:
        return [{"openalex_id": i, "title": f"work {i}"} for i in ids]

    monkeypatch.setattr(lit, "read_reference_lists", read_references)
    monkeypatch.setattr(lit, "read_openalex_batch", read_batch)
    lit.publish_record(
        {"kind": "paper", "openalex_id": "W9", "title": "On the Persistence of Importance"}
    )
    terms = tmp_path / "terms.json"
    terms.write_text(json.dumps({"A2": ["persistence of importance", "importance"]}))

    lit.main(["pool", "--core", "W1", "W2", "W3", "--terms", str(terms), "--min-count", "3"])
    lit.main(["pool", "--core", "W1", "--min-count", "3"])

    pool = json.loads((tmp_path / "lit" / "must_screen.json").read_text())["candidates"]
    reasons = {c["key"]: c["reasons"] for c in pool}
    assert reasons == {
        "W100": ["cited by 3 of 3 core"],
        "W9": ["assumption A2: persistence of importance"],
    }


def test_batch_runs_every_command_and_prints_each_paper_once(
    lit: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def find_two_papers(args: Any) -> list[dict[str, object]]:
        return [
            {"kind": "paper", "openalex_id": "W1", "title": "Shared"},
            {"kind": "paper", "openalex_id": f"W{args.qid}", "title": "Own"},
        ]

    monkeypatch.setattr(lit, "read_openalex_search", find_two_papers)
    batch = tmp_path / "batch.json"
    batch.write_text(
        json.dumps(
            [["search", "--query", "a", "--qid", "7"], ["search", "--query", "b", "--qid", "8"]]
        )
    )

    lit.main(["batch", str(batch)])

    rows = [line for line in capsys.readouterr().out.splitlines() if not line.startswith("#")]
    assert len(rows) == 3
    assert rows[0].startswith("W1 |") and rows[0].endswith("| 7,8")
    assert (tmp_path / "lit" / "batch" / "002.jsonl").is_file()


def test_background_works_found_only_by_citation_are_auto_excluded(lit: Any) -> None:
    by_citation = {"reasons": ["cited by 9 of 20 core"]}
    terms = {"A1": ["token budget"], "_topic": ["imagenet"]}

    resnet = lit.find_generic_reason(
        by_citation, {"title": "Deep Residual Learning for Image Recognition"}, terms
    )
    named_benchmark = lit.find_generic_reason(
        by_citation, {"title": "ImageNet: A large-scale hierarchical image database"}, terms
    )
    reflexion = lit.find_generic_reason(
        by_citation, {"title": "Reflexion: language agents", "cited_by_count": 90000}, terms
    )
    searched = lit.find_generic_reason(
        {"reasons": ["assumption A1: token budget"]}, {"title": "Llama 2: Open Foundation"}, terms
    )

    assert resnet is not None and resnet.startswith("generic backbone")
    assert (named_benchmark, reflexion, searched) == (None, None, None)
