"""The intake form check accepts a question and a CORE B+ conference and explains each rejection."""

import datetime
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

CHECK_INPUT_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "intake"
    / "scripts"
    / "check_input.py"
)
TODAY = datetime.date(2026, 12, 2)
QUESTION = "Can a decoder-only LLM keep its LongBench accuracy with 10% of the KV cache?"


@pytest.fixture(scope="module")
def checker() -> Any:
    spec = importlib.util.spec_from_file_location("intake_check_input_under_test", CHECK_INPUT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_form(**changes: Any) -> dict[str, Any]:
    form: dict[str, Any] = {"research_question": QUESTION, "venue": {"name": "ICLR", "year": 2027}}
    form.update(changes)
    return form


def find_report(checker: Any, form: dict[str, Any], form_dir: Path = Path(".")) -> Any:
    return checker.build_report(form, form_dir=form_dir, today=TODAY)


def find_messages(report: dict[str, Any], field: str) -> list[str]:
    return [
        c["message"] for c in report["checks"] if c["field"] == field and c["status"] == "error"
    ]


def test_a_question_and_an_a_star_conference_are_accepted(checker: Any) -> None:
    report = find_report(checker, build_form())

    assert report["is_valid"]
    assert report["venue"] == {
        "acronym": "ICLR",
        "title": "International Conference on Learning Representations",
        "year": 2027,
        "tier": "A*",
        "fields": ["ml"],
        "taste_cluster": "ml",
        "source": "CORE ICORE2026",
    }


@pytest.mark.parametrize("missing", ["research_question", "venue"])
def test_both_required_fields_must_be_given(checker: Any, missing: str) -> None:
    form = build_form()
    del form[missing]

    report = find_report(checker, form)

    assert not report["is_valid"]
    assert "required" in report["display"].casefold()


def test_a_topic_is_not_a_question(checker: Any) -> None:
    report = find_report(checker, build_form(research_question="world models for RL"))

    messages = find_messages(report, "research_question")

    assert any("is not a question" in m for m in messages)
    assert "Write exactly one question, ending with a single '?'." in messages


def test_two_questions_are_rejected(checker: Any) -> None:
    question = "Why do loss spikes appear in ViT training? And can we prevent them cheaply?"

    report = find_report(checker, build_form(research_question=question))

    assert "Write exactly one question, ending with a single '?'." in find_messages(
        report, "research_question"
    )


def test_a_c_ranked_conference_is_rejected(checker: Any) -> None:
    report = find_report(checker, build_form(venue={"name": "ACML", "year": 2027}))

    assert find_messages(report, "venue") == [
        "ACML is ranked C in CORE. ARF targets only B, A or A* conferences."
    ]
    assert report["venue"] is None


def test_a_workshop_is_rejected(checker: Any) -> None:
    venue = {"name": "NeurIPS Workshop on Efficient ML", "year": 2027}

    report = find_report(checker, build_form(venue=venue))

    assert find_messages(report, "venue") == [
        "Workshops are not targets. Enter a CORE B, A or A* conference."
    ]


def test_a_ranked_conference_with_workshop_in_its_title_is_accepted(checker: Any) -> None:
    report = find_report(checker, build_form(venue={"name": "WACV", "year": 2027}))

    assert report["is_valid"]
    assert report["venue"]["tier"] == "A"


def test_a_misspelled_conference_gets_suggestions(checker: Any) -> None:
    report = find_report(checker, build_form(venue={"name": "ICRL", "year": 2027}))

    (message,) = find_messages(report, "venue")

    assert message.startswith("'ICRL' is not a conference in CORE ICORE2026. Did you mean: ICLR")


@pytest.mark.parametrize(
    ("venue", "acronym"),
    [
        ({"name": "ICLR 2027"}, "ICLR"),
        ({"name": "nips", "year": 2027}, "NeurIPS"),
        ({"name": "International Conference on Learning Representations", "year": 2027}, "ICLR"),
    ],
)
def test_common_ways_of_naming_a_conference_resolve(
    checker: Any, venue: dict[str, Any], acronym: str
) -> None:
    report = find_report(checker, build_form(venue=venue))

    assert report["venue"]["acronym"] == acronym


@pytest.mark.parametrize("year", [2025, 2030, "next year"])
def test_the_edition_year_must_be_upcoming(checker: Any, year: Any) -> None:
    report = find_report(checker, build_form(venue={"name": "ICLR", "year": year}))

    assert find_messages(report, "venue.year") == [
        "Enter the edition you will submit to, a year from 2026 to 2028."
    ]


def test_optional_materials_are_checked_when_given(checker: Any, tmp_path: Path) -> None:
    (tmp_path / "code").mkdir()
    (tmp_path / "snapkv.pdf").write_bytes(b"%PDF")
    form = build_form(
        reference_papers=["2404.14469", "10.1145/3600006.3613165", "snapkv.pdf", "foo"],
        code={"location": "code", "description": "SnapKV on Llama-3-8B"},
        dataset={"location": "missing/"},
    )

    report = find_report(checker, form, tmp_path)

    assert len(find_messages(report, "reference_papers")) == 1
    assert find_messages(report, "code") == []
    assert find_messages(report, "dataset") == [
        "The dataset at 'missing/' was not found. Give a path next to the form or a URL."
    ]


def test_the_script_exits_one_and_prints_the_display(
    checker: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    form_path = tmp_path / "intake_form.json"
    form_path.write_text(json.dumps(build_form(venue={"name": "ACML", "year": 2027})))

    exit_code = checker.main([str(form_path), "--today", "2026-12-02"])

    assert exit_code == 1
    assert "Please fix the following" in json.loads(capsys.readouterr().out)["display"]


@pytest.mark.parametrize(
    ("name", "cluster"),
    [("CVPR", "vision"), ("COLT", "learning_theory"), ("EMNLP", "nlp"), ("SIGIR", "data_ir")],
)
def test_each_venue_gets_its_taste_cluster(checker: Any, name: str, cluster: str) -> None:
    report = find_report(checker, build_form(venue={"name": name, "year": 2027}))

    assert report["venue"]["taste_cluster"] == cluster


def test_an_unlisted_venue_falls_back_to_its_core_field(checker: Any) -> None:
    report = find_report(checker, build_form(venue={"name": "ICPR", "year": 2027}))

    assert report["venue"]["taste_cluster"] == "vision"


def test_every_listed_acronym_is_a_ranked_core_venue(checker: Any) -> None:
    ranked = {
        c["acronym"].casefold() for c in checker.read_conferences() if c["rank"] in ("A*", "A", "B")
    }
    listed = [a for c in checker.read_venue_tastes()["clusters"].values() for a in c["acronyms"]]

    assert [a for a in listed if a.casefold() not in ranked] == []


def test_an_empty_taste_means_no_specific_taste(checker: Any) -> None:
    report = checker.build_taste_report({})

    assert report == {
        "is_valid": True,
        "is_empty": True,
        "checks": [],
        "display": "No specific taste recorded.",
    }


def test_taste_models_need_a_valid_paper_and_a_reason(checker: Any) -> None:
    taste = {
        "preferred": "a simple mechanism with a clear explanation",
        "contribution_models": [{"paper": "resnet", "what_to_emulate": ""}],
        "writing_models": [{"what_to_emulate": "short"}],
    }

    report = checker.build_taste_report(taste)

    assert not report["is_valid"]
    assert [c["message"] for c in report["checks"]] == [
        "'resnet' is not a DOI, an arXiv id, an OpenAlex id or a link.",
        "Say in one sentence what you like about it.",
        "Name a researcher, a paper, or both.",
    ]
