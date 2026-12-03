"""The intake result validator enforces each stage's rules in references/contract.md."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

VALIDATOR_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "intake"
    / "scripts"
    / "validate_result.py"
)
ESTIMATES = ("idea_run", "idea_round")
RESOURCE_FIELDS = ("resources.user_hardware", "resources.max_budget", "target.deadline")
CRITICAL_STOPS = (
    "resources",
    "assumptions",
    "evaluation_change",
    "budget_exceeded",
    "reviewer_disagreement",
)
TASTES = json.loads((VALIDATOR_PATH.parent / "venue_tastes.json").read_text())
QUESTION = "Can a decoder-only LLM keep its LongBench accuracy with 10% of the KV cache?"
CRITERIA = (
    "is_question",
    "names_object",
    "has_answer_criterion",
    "single_question",
    "computational",
    "venue_fit",
    "ethical",
    "not_answered",
)
FORM = {"research_question": QUESTION, "venue": {"name": "ICLR", "year": 2027}}
VENUE_RECORD = {
    "acronym": "ICLR",
    "year": 2027,
    "tier": "A*",
    "fields": ["ml"],
    "taste_cluster": "ml",
}


def build_taste() -> dict[str, Any]:
    venue = {"cluster": "ml", "version": TASTES["version"], **TASTES["clusters"]["ml"]}
    return {
        "venue": venue,
        "user": {"is_empty": True},
        "ruled_out": [*TASTES["floor"]["ruled_out"], *venue["ruled_out"]],
        "preferred": venue["preferred"],
        "exemplars": [],
        "conflicts": [],
    }


def build_assumption(number: int, assumption_class: str = "hidden") -> dict[str, Any]:
    return {
        "id": f"A{number}",
        "statement": f"assumption {number}",
        "class": assumption_class,
        "source": "field practice: W1",
        "if_false": "budgets could move",
    }


def build_contract() -> dict[str, Any]:
    return {
        "problem": {
            "research_question": QUESTION,
            "scope": "decoder-only LLMs at inference",
            "lifted_problem": "bounded memory over a growing context",
            "hidden_assumptions": [build_assumption(n) for n in (1, 2, 3)],
            "benchmarks": ["LongBench"],
            "metric": {"name": "LongBench average", "direction": "higher"},
        },
        "target": {
            "venue": "ICLR 2027",
            "tier": "A*",
            "field": "ml",
            "fields": ["ml"],
            "deadline": {"date": "2026-09-24", "status": "given"},
        },
        "contribution_bar": {"minimum_contribution_level": "L4", "required_evidence": "scales"},
        "taste": build_taste(),
        "evaluation": {
            "mode": "fixed_by_user",
            "benchmark_scope": ["LongBench"],
            "evaluator": {"name": "LongBench", "direction": "higher", "source": "W2"},
            "holdout_policy": "a held-out long-context benchmark, chosen with the protocol",
            "success_criterion": "full-cache accuracy kept within 1 point at 10% memory",
            "preregistration": {
                "primary_metric": "LongBench average",
                "direction": "higher",
                "seed_budget": 3,
                "minimum_effect": "1 point, above seed noise",
            },
            "deferred": [
                "baselines",
                "datasets_and_splits",
                "ablations",
                "experimental_protocol",
            ],
        },
        "resources": {
            "user_hardware": {"gpus": "2x H200 141 GB", "status": "given"},
            "max_budget": {"usd": None, "covers": "LLM API and rented GPUs", "status": "unknown"},
            "estimate": {key: {"gpu_hours": 1, "basis": "6ND"} for key in ESTIMATES},
            "fits": True,
        },
        "autonomy": {
            "stop_each_phase": True,
            "stop_at_critical": list(CRITICAL_STOPS),
            "auto_submit": False,
        },
    }


def build_contract_result(**changes: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "outcome": "complete",
        "payload": {
            "question_kind": "focused",
            "question_check": {"verdict": "accepted", "rounds": 1},
            "contract": build_contract(),
            "lifting_chain": [{"level": 0}, {"level": 2}],
            "lifting_decision": {"option_id": "LP2", "user_edits": "", "rounds": 1},
            "intake_assumptions": [{"id": "IA1", "source": "defaults"}],
            "below_bar_assessment": {"applies": False},
            "resolved_sources": [
                {"id": "arXiv:2406.02069", "title": "PyramidKV", "found_by": "gap_check"}
            ],
            "changed_by_notes": [],
        },
        "open_questions": [],
    }
    result.update(changes)
    return result


def build_question_check(failing: tuple[str, ...] = (), **payload: Any) -> dict[str, Any]:
    criteria = [
        {"id": c, "passes": c not in failing, "reason": "r", "quote": "q"} for c in CRITERIA
    ]
    verdict = "needs_revision" if set(failing) - {"not_answered"} else "accepted"
    relation = "answers" if "not_answered" in failing else "close"
    body: dict[str, Any] = {
        "verdict": verdict,
        "criteria": criteria,
        "issues": [],
        "suggested_rewrites": [],
        "suggested_venues": [],
        "materials_checks": [],
        "related_papers": [{"id": "arXiv:2406.02069", "title": "PyramidKV", "relation": relation}],
        "message_to_user": "next: lifting",
    }
    body.update(payload)
    return {"outcome": "complete", "payload": body, "open_questions": []}


def build_option(number: int) -> dict[str, Any]:
    return {
        "id": f"LP{number}",
        "lifting_chain": [{"level": 0}, {"level": 2}],
        "lifted_problem": "keep memory small without losing what later queries need",
        "tests": {
            "no_method_name": "names no method",
            "solution_families": ["drop", "compress", "recompute"],
            "input_is_one_family": "eviction is the drop family",
        },
        "hidden_assumptions": [build_assumption(n) for n in (1, 2, 3)],
        "reachable_level": {"level": "L3", "why": "a new mechanism is open"},
        "gives_up": "training-time changes",
    }


def build_lifting_questions(option_ids: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "id": "Q1",
            "question": "Which framing?",
            "why_it_changes": "sets the lifted problem",
            "field": "lifting_choice",
            "options": [*option_ids, "none"],
            "default_if_unanswered": None,
        },
        {
            "id": "Q2",
            "question": "Which assumptions must stay?",
            "why_it_changes": "sets classes",
            "field": "hard_assumptions",
            "default_if_unanswered": "as proposed",
        },
        {
            "id": "Q3",
            "question": "Anything missing?",
            "why_it_changes": "adds assumptions",
            "field": "missing_assumptions",
            "default_if_unanswered": "none",
        },
        *[
            {
                "id": f"Q{n}",
                "question": f"resource question {n}",
                "why_it_changes": "sets whether the estimate fits",
                "field": field,
                "options": ["unknown"],
                "default_if_unanswered": "unknown",
            }
            for n, field in enumerate(RESOURCE_FIELDS, start=4)
        ],
        {
            "id": "Q7",
            "question": "Stop after each phase to review? (Recommended for this MVP: yes)",
            "why_it_changes": "sets autonomy.stop_each_phase",
            "field": "autonomy.stop_each_phase",
            "options": ["yes", "no"],
            "default_if_unanswered": "yes",
        },
    ]


def build_lifting_result(option_count: int = 2) -> dict[str, Any]:
    options = [build_option(n) for n in range(1, option_count + 1)]
    ids = [o["id"] for o in options]
    return {
        "outcome": "complete",
        "payload": {
            "lifting_round": 1,
            "question_kind": "focused",
            "below_bar_assessment": {"applies": False},
            "lifting_options": options,
            "recommended": "LP1",
            "recommended_reason": "fits the A* bar",
        },
        "open_questions": build_lifting_questions(ids),
    }


@pytest.fixture(scope="module")
def validator() -> Any:
    spec = importlib.util.spec_from_file_location("intake_validator_under_test", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_errors(validator: Any, result: dict[str, Any], stage: str, **context: Any) -> list[str]:
    return [m for _at, m in validator.build_result_errors(result, stage=stage, **context)]


def find_contract_errors(validator: Any, result: dict[str, Any]) -> list[str]:
    return find_errors(validator, result, "write_contract", form=FORM, venue_record=VENUE_RECORD)


# Stage check_question


def test_a_question_passing_every_criterion_is_accepted(validator: Any) -> None:
    assert find_errors(validator, build_question_check(), "check_question") == []


def test_an_already_answered_question_is_still_accepted(validator: Any) -> None:
    result = build_question_check(failing=("not_answered",))

    assert find_errors(validator, result, "check_question") == []


def test_an_answered_question_must_list_the_answering_paper(validator: Any) -> None:
    result = build_question_check(failing=("not_answered",))
    result["payload"]["related_papers"][0]["relation"] = "close"

    assert "not_answered failed: list the answering paper with relation answers" in find_errors(
        validator, result, "check_question"
    )


def test_related_papers_need_a_list_of_identified_papers(validator: Any) -> None:
    missing = build_question_check()
    del missing["payload"]["related_papers"]
    unidentified = build_question_check(related_papers=[{"title": "x", "relation": "near"}])

    assert find_errors(validator, missing, "check_question") == [
        "related_papers must be a list (empty when the searches found nothing close)"
    ]
    assert find_errors(validator, unidentified, "check_question") == [
        "related_papers[0] needs a title and an id or openalex_id",
        "related_papers[0].relation must be answers or close",
    ]


def test_resolved_sources_say_how_intake_found_them(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["resolved_sources"][0]["found_by"] = "memory"

    assert (
        "resolved_sources[0].found_by must be one of ['gap_check', 'lifting', 'reference', 'taste']"
        in find_errors(validator, result, "write_contract")
    )


def test_accepting_a_question_that_fails_a_criterion_is_rejected(validator: Any) -> None:
    result = build_question_check(failing=("has_answer_criterion",))
    result["payload"]["verdict"] = "accepted"

    assert "the criteria give needs_revision, not accepted" in find_errors(
        validator, result, "check_question"
    )


def test_a_revision_needs_issues_and_two_to_three_rewrites(validator: Any) -> None:
    result = build_question_check(failing=("is_question",))

    errors = find_errors(validator, result, "check_question")

    assert "needs_revision needs issues" in errors
    assert "0 suggested_rewrites, expected 2 or 3" in errors


def test_rewrites_must_pass_the_form_rule(validator: Any) -> None:
    rewrites = [
        {"question": QUESTION, "changes": "names the benchmark"},
        {"question": "Two questions? Really?", "changes": "split"},
    ]
    result = build_question_check(
        failing=("single_question",),
        issues=[{"field": "research_question", "criterion": "single_question"}],
        suggested_rewrites=rewrites,
    )

    assert find_errors(validator, result, "check_question") == [
        "rewrite 'Two questions? Really?' fails the form or has no changes"
    ]


def test_a_venue_mismatch_needs_venue_suggestions(validator: Any) -> None:
    result = build_question_check(failing=("venue_fit",), issues=[{"field": "venue"}])

    assert find_errors(validator, result, "check_question") == [
        "venue_fit failed: suggest 2 or 3 CORE B, A or A* venues"
    ]


def test_a_material_issue_blocks_acceptance(validator: Any) -> None:
    result = build_question_check(
        materials_checks=[{"material": "foo.pdf", "status": "issue", "note": "unreadable"}]
    )

    assert "the criteria give needs_revision, not accepted" in find_errors(
        validator, result, "check_question"
    )


def test_every_criterion_must_be_judged(validator: Any) -> None:
    result = build_question_check()
    result["payload"]["criteria"] = result["payload"]["criteria"][:-1]

    assert any(
        e.startswith("criteria must be exactly")
        for e in find_errors(validator, result, "check_question")
    )


# Stage propose_lifting


def test_two_complete_lifting_options_pass(validator: Any) -> None:
    assert find_errors(validator, build_lifting_result(), "propose_lifting") == []


def test_a_single_lifting_option_is_a_decision_for_the_user(validator: Any) -> None:
    errors = find_errors(validator, build_lifting_result(option_count=1), "propose_lifting")

    assert "1 lifting_options, expected 2 or 3" in errors


def test_lifting_choice_has_no_default(validator: Any) -> None:
    result = build_lifting_result()
    result["open_questions"][0]["default_if_unanswered"] = "LP1"

    assert "lifting_choice has no default: the user must answer" in find_errors(
        validator, result, "propose_lifting"
    )


def test_lifting_questions_are_required(validator: Any) -> None:
    result = build_lifting_result()
    result["open_questions"] = result["open_questions"][:1]

    errors = find_errors(validator, result, "propose_lifting")

    assert "ask hard_assumptions" in errors
    assert "ask missing_assumptions" in errors


def test_an_option_needs_three_solution_families(validator: Any) -> None:
    result = build_lifting_result()
    result["payload"]["lifting_options"][0]["tests"]["solution_families"] = ["drop", "compress"]

    assert "option LP1: name at least 3 solution families" in find_errors(
        validator, result, "propose_lifting"
    )


def test_a_tier_b_venue_cannot_offer_a_lower_tier(validator: Any) -> None:
    result = build_lifting_result()
    result["payload"]["below_bar_assessment"] = {
        "applies": True,
        "options": ["raise_level", "lower_tier"],
    }

    errors = find_errors(
        validator, result, "propose_lifting", venue_record={**VENUE_RECORD, "tier": "B"}
    )

    assert "below_bar_assessment offers lower_tier, but B is the lowest tier" in errors


# Stage write_contract


def test_complete_contract_passes(validator: Any) -> None:
    assert find_contract_errors(validator, build_contract_result()) == []


def test_the_question_must_be_the_accepted_one_verbatim(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["problem"]["research_question"] = QUESTION.lower()

    assert "problem.research_question differs from the accepted question in the form" in (
        find_contract_errors(validator, result)
    )


def test_the_tier_is_the_venue_rank_not_a_choice(validator: Any) -> None:
    result = build_contract_result()
    target = result["payload"]["contract"]["target"]
    target["tier"] = "A"
    result["payload"]["contract"]["contribution_bar"]["minimum_contribution_level"] = "L3"

    assert "target.tier must be the venue's CORE rank 'A*'" in find_contract_errors(
        validator, result
    )


def test_no_contract_without_an_accepted_question_and_a_lifting_choice(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["question_check"] = {"verdict": "needs_revision"}
    result["payload"]["lifting_decision"] = {"option_id": None, "rounds": 0}

    errors = find_contract_errors(validator, result)

    assert "question_check.verdict must be accepted before a contract is written" in errors
    assert "lifting_decision.option_id must be an option id (LP1...) or own" in errors
    assert "lifting_decision.rounds must be 1 or more" in errors


def test_write_contract_asks_nothing(validator: Any) -> None:
    result = build_contract_result(open_questions=[{"id": "Q1"}])

    assert "write_contract must not ask questions" in find_contract_errors(validator, result)


@pytest.mark.parametrize("tier", ["C", "workshop"])
def test_c_venues_and_workshops_are_not_targets(validator: Any, tier: str) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["target"]["tier"] = tier
    result["payload"]["contract"]["contribution_bar"]["minimum_contribution_level"] = "L1"

    assert (
        f"target.tier {tier!r} must be B, A or A*; ARF never targets C venues or workshops"
        in find_errors(validator, result, "write_contract")
    )


def test_bar_below_the_tier_minimum_is_rejected(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["contribution_bar"]["minimum_contribution_level"] = "L3"

    assert "minimum_contribution_level 'L3' is below the tier A* minimum" in (
        find_contract_errors(validator, result)
    )


def test_a_star_at_l3_needs_a_generality_argument(validator: Any) -> None:
    result = build_contract_result()
    bar = result["payload"]["contract"]["contribution_bar"]
    bar.update({"minimum_contribution_level": "L3", "general_l3_argument": "holds across tasks"})

    assert find_contract_errors(validator, result) == []


def test_metric_directions_must_agree(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["evaluation"]["preregistration"]["direction"] = "lower"

    assert "metric, evaluator and preregistration directions disagree" in (
        find_contract_errors(validator, result)
    )


def test_assumptions_need_ids_classes_and_sources(validator: Any) -> None:
    result = build_contract_result()
    problem = result["payload"]["contract"]["problem"]
    problem["hidden_assumptions"][0].update({"class": "obvious", "source": ""})
    problem["hidden_assumptions"] = problem["hidden_assumptions"][:2] + [build_assumption(1)]

    errors = find_contract_errors(validator, result)

    assert "hidden_assumptions ids must be unique and look like A1, A2" in errors
    assert "assumption A1 class must be hard, soft or hidden" in errors
    assert "assumption A1 has no source" in errors


def test_unfit_resources_need_options(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["resources"]["fits"] = False
    del result["payload"]["contract"]["resources"]["estimate"]["idea_run"]

    errors = find_contract_errors(validator, result)

    assert "resources do not fit but options_if_not is empty" in errors
    assert "resources.estimate has no idea_run" in errors


def test_missing_block_is_reported(validator: Any) -> None:
    result = build_contract_result()
    del result["payload"]["contract"]["autonomy"]

    assert find_contract_errors(validator, result) == ["contract has no autonomy block"]


def test_the_mvp_contract_has_no_stop_rules_block(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["stop_rules"] = {"kill_criteria": ["idea_exists"]}

    assert find_contract_errors(validator, result) == ["the MVP contract has no stop_rules block"]


def test_an_unknown_stage_fails_loudly(validator: Any) -> None:
    with pytest.raises(ValueError, match="unknown stage"):
        validator.build_result_errors(build_contract_result(), stage="round_1")


# Taste


def test_the_venue_taste_is_the_venue_records_cluster(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["taste"]["venue"]["cluster"] = "vision"

    assert "taste.venue must be the 'ml' profile, from the venue record" in (
        find_contract_errors(validator, result)
    )


def test_the_venue_profile_is_copied_as_it_is(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["taste"]["venue"]["ruled_out"] = []

    assert "taste.venue must copy the cluster profile as it is" in find_contract_errors(
        validator, result
    )


def test_ruled_out_keeps_the_floor(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["taste"]["ruled_out"] = []

    errors = find_contract_errors(validator, result)

    assert any(e.startswith("taste.ruled_out lacks floor or venue points") for e in errors)


def test_an_empty_user_taste_has_no_answers(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["taste"]["user"] = {"is_empty": True, "preferred": ["theory"]}

    assert "taste.user is marked empty but has answers" in find_contract_errors(validator, result)


def test_a_user_model_says_what_to_emulate(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["taste"]["user"] = {
        "is_empty": False,
        "contribution_models": [{"paper": "1512.03385", "record_id": "W1", "what_to_emulate": ""}],
    }

    assert "taste.user model '1512.03385' has no what_to_emulate" in find_contract_errors(
        validator, result
    )


def test_the_mvp_estimate_has_no_scaling_rungs(validator: Any) -> None:
    result = build_contract_result()
    rungs = {rung: {"gpu_hours": 1, "basis": "6ND"} for rung in ("probe", "full")}
    result["payload"]["contract"]["resources"]["estimate"] = rungs

    errors = find_contract_errors(validator, result)

    assert "resources.estimate has no idea_run" in errors
    assert "resources.estimate has no idea_round" in errors


def test_g0_fixes_only_problem_level_evaluation(validator: Any) -> None:
    result = build_contract_result()
    evaluation = result["payload"]["contract"]["evaluation"]
    evaluation["preregistration"]["comparison_family"] = ["SnapKV"]
    evaluation["deferred"] = ["baselines"]

    errors = find_contract_errors(validator, result)

    assert (
        "evaluation sets idea-level fields at G0: ['comparison_family']; list them in deferred"
        in errors
    )
    assert any(e.startswith("evaluation.deferred must be exactly") for e in errors)


def test_the_success_criterion_and_seed_budget_are_required(validator: Any) -> None:
    result = build_contract_result()
    evaluation = result["payload"]["contract"]["evaluation"]
    del evaluation["success_criterion"]
    del evaluation["preregistration"]["seed_budget"]

    errors = find_contract_errors(validator, result)

    assert "evaluation.success_criterion is empty" in errors
    assert "preregistration.seed_budget is empty" in errors


# Resource questions and answers


def test_round_one_asks_gpus_budget_and_deadline(validator: Any) -> None:
    result = build_lifting_result()
    result["open_questions"] = result["open_questions"][:3]

    errors = find_errors(validator, result, "propose_lifting")

    assert [e for e in errors if e.startswith("round 1 must ask")] == [
        *(f"round 1 must ask {field}" for field in RESOURCE_FIELDS),
        "round 1 must ask autonomy.stop_each_phase",
    ]


def test_later_rounds_need_not_ask_resources_again(validator: Any) -> None:
    result = build_lifting_result()
    result["payload"]["lifting_round"] = 2
    result["open_questions"] = result["open_questions"][:3]

    assert find_errors(validator, result, "propose_lifting") == []


def test_resource_questions_allow_unknown(validator: Any) -> None:
    result = build_lifting_result()
    result["open_questions"][3]["default_if_unanswered"] = "2x H200"

    assert "resources.user_hardware must allow unknown, as its default" in find_errors(
        validator, result, "propose_lifting"
    )


def test_an_unknown_answer_carries_no_guessed_value(validator: Any) -> None:
    result = build_contract_result()
    resources = result["payload"]["contract"]["resources"]
    resources["user_hardware"] = {"gpus": "", "status": "given"}
    result["payload"]["contract"]["target"]["deadline"] = {"date": None, "status": "soon"}

    errors = find_contract_errors(validator, result)

    assert "resources.user_hardware is given but gpus is empty" in errors
    assert "target.deadline.status must be given or unknown" in errors


def test_fit_is_unknown_only_when_an_answer_is_unknown(validator: Any) -> None:
    result = build_contract_result()
    resources = result["payload"]["contract"]["resources"]
    resources["fits"] = "unknown"

    assert find_contract_errors(validator, result) == []

    resources["max_budget"] = {"usd": 2000, "covers": "API", "status": "given"}

    assert "resources.fits is unknown although hardware, budget and deadline are given" in (
        find_contract_errors(validator, result)
    )


@pytest.mark.parametrize("auto_submit", [True, None])
def test_arf_never_submits_a_paper(validator: Any, auto_submit: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["autonomy"]["auto_submit"] = auto_submit

    assert "autonomy.auto_submit must be false: ARF never submits a paper" in (
        find_contract_errors(validator, result)
    )


# Autonomy


def test_critical_stops_cannot_be_turned_off(validator: Any) -> None:
    result = build_contract_result()
    result["payload"]["contract"]["autonomy"]["stop_at_critical"] = ["resources"]

    assert (
        f"autonomy.stop_at_critical must be all of {sorted(CRITICAL_STOPS)}"
        in find_contract_errors(validator, result)
    )


def test_round_one_asks_whether_to_stop_after_each_phase(validator: Any) -> None:
    result = build_lifting_result()
    result["open_questions"] = result["open_questions"][:-1]

    assert "round 1 must ask autonomy.stop_each_phase" in find_errors(
        validator, result, "propose_lifting"
    )


def test_stopping_after_each_phase_is_recommended(validator: Any) -> None:
    result = build_lifting_result()
    result["open_questions"][-1].update(
        {"question": "Stop after each phase?", "default_if_unanswered": "no"}
    )

    assert "autonomy.stop_each_phase must default to yes and say it is recommended" in (
        find_errors(validator, result, "propose_lifting")
    )
