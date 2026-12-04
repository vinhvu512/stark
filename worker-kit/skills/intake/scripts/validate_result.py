"""Check an intake result.json for one stage against references/contract.md. Standard library only.

At write_contract, --form and --venue-record also check the question and target against the form.
Usage: python validate_result.py <result.json> --stage <stage> [--form F] [--venue-record V]
Prints one JSON line per error. Exit codes: 0 valid, 1 invalid, 2 malformed input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, TypeGuard, cast

Json = dict[str, Any]
TASTES_PATH = Path(__file__).resolve().parent / "venue_tastes.json"
OUTCOMES = {"complete", "partial", "blocked"}
BLOCKS = (
    "problem",
    "target",
    "contribution_bar",
    "taste",
    "evaluation",
    "resources",
    "autonomy",
)
STAGES = ("check_question", "propose_lifting", "write_contract")
QUESTION_KINDS = {"broad", "focused", "narrow"}
BLOCKING_CRITERIA = (
    "is_question",
    "names_object",
    "has_answer_criterion",
    "single_question",
    "computational",
    "venue_fit",
    "ethical",
)
QUESTION_CRITERIA = set(BLOCKING_CRITERIA) - {"venue_fit"}
CRITERIA = {*BLOCKING_CRITERIA, "not_answered"}
VERDICTS = {"accepted", "needs_revision"}
MATERIAL_STATUSES = {"ok", "issue", "warning"}
REQUIRED_LIFTING_FIELDS = ("lifting_choice", "hard_assumptions", "missing_assumptions")
RESOURCE_QUESTION_FIELDS = ("resources.user_hardware", "resources.max_budget", "target.deadline")
CRITICAL_STOPS = (
    "resources",
    "assumptions",
    "evaluation_change",
    "budget_exceeded",
    "reviewer_disagreement",
)
ANSWER_STATUSES = {"given", "unknown"}
MIN_OPTIONS, MAX_OPTIONS = 2, 3
MIN_REWRITES, MAX_REWRITES = 2, 3
MAX_QUESTION_WORDS = 60
MIN_SOLUTION_FAMILIES = 3
LEVELS = ("L0", "L1", "L2", "L3", "L4", "L5")
TIER_MINIMUM = {"B": "L2", "A": "L3", "A*": "L4"}
LOWEST_TIER = "B"
FIELDS = {"ai", "cv", "security", "data", "systems", "graphics", "hci", "ml", "se_pl", "theory"}
ASSUMPTION_CLASSES = {"hard", "soft", "hidden"}
DIRECTIONS = {"higher", "lower"}
EVAL_MODES = {"fixed_by_user", "arf_explores"}
DEFERRED = ("baselines", "datasets_and_splits", "ablations", "experimental_protocol")
IDEA_LEVEL_FIELDS = (
    "comparison_family",
    "eval_type",
    "baselines",
    "datasets",
    "splits",
    "ablations",
)
ESTIMATES = ("idea_run", "idea_round")
ASSUMPTION_SOURCES = {"user_profile", "defaults", "inferred", "human_notes"}
BELOW_BAR_OPTIONS = {"raise_level", "lower_tier", "stop"}
MIN_ASSUMPTIONS, MAX_ASSUMPTIONS = 3, 8
MAX_QUESTIONS = 9
MAX_RELATED_PAPERS = 10
PAPER_RELATIONS = {"answers", "close"}
SOURCE_ORIGINS = {"reference", "gap_check", "lifting", "taste"}


def to_list(value: Any) -> list[Any]:
    """`value or []`, typed as a JSON list."""
    return cast(list[Any], value or [])


def to_object(value: Any) -> Json:
    """`value or {}`, typed as a JSON object."""
    return cast(Json, value or {})


def is_json_object(value: Any) -> TypeGuard[Json]:
    return isinstance(value, dict)


def is_filled(value: Any) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def to_level_rank(level: Any) -> int:
    return LEVELS.index(level) if level in LEVELS else -1


def build_assumption_errors(assumptions: list[Json]) -> list[str]:
    errors: list[str] = []
    if not MIN_ASSUMPTIONS <= len(assumptions) <= MAX_ASSUMPTIONS:
        errors.append(f"hidden_assumptions has {len(assumptions)}, expected 3 to 8")
    ids = [str(a.get("id")) for a in assumptions]
    if len(set(ids)) < len(ids) or not all(re.fullmatch(r"A\d+", i) for i in ids):
        errors.append("hidden_assumptions ids must be unique and look like A1, A2")
    for assumption in assumptions:
        name = assumption.get("id")
        if assumption.get("class") not in ASSUMPTION_CLASSES:
            errors.append(f"assumption {name} class must be hard, soft or hidden")
        for field in ("statement", "source", "if_false"):
            if not is_filled(assumption.get(field)):
                errors.append(f"assumption {name} has no {field}")
    return errors


def build_problem_errors(problem: Json) -> list[str]:
    errors = [
        f"problem.{name} is empty"
        for name in ("research_question", "scope", "lifted_problem")
        if not is_filled(problem.get(name))
    ]
    errors += build_assumption_errors(to_list(problem.get("hidden_assumptions")))
    if to_object(problem.get("metric")).get("direction") not in DIRECTIONS:
        errors.append("problem.metric.direction must be higher or lower")
    return errors


def build_target_errors(target: Json, bar: Json) -> list[str]:
    errors: list[str] = []
    tier = target.get("tier")
    if tier not in TIER_MINIMUM:
        return [f"target.tier {tier!r} must be B, A or A*; ARF never targets C venues or workshops"]
    errors += build_answer_errors("target.deadline", to_object(target.get("deadline")), "date")
    fields = to_list(target.get("fields"))
    if not fields or not set(fields) <= FIELDS:
        errors.append(f"target.fields must be a non-empty subset of {sorted(FIELDS)}")
    level = bar.get("minimum_contribution_level")
    minimum = TIER_MINIMUM[tier]
    is_general_l3 = tier == "A*" and level == "L3" and is_filled(bar.get("general_l3_argument"))
    if to_level_rank(level) < to_level_rank(minimum) and not is_general_l3:
        errors.append(f"minimum_contribution_level {level!r} is below the tier {tier} minimum")
    if not is_filled(bar.get("required_evidence")):
        errors.append("contribution_bar.required_evidence is empty")
    return errors


def build_evaluation_errors(evaluation: Json, problem: Json) -> list[str]:
    errors: list[str] = []
    if evaluation.get("mode") not in EVAL_MODES:
        errors.append("evaluation.mode must be fixed_by_user or arf_explores")
    evaluator = to_object(evaluation.get("evaluator"))
    preregistration = to_object(evaluation.get("preregistration"))
    for name in ("primary_metric", "minimum_effect", "seed_budget"):
        if not is_filled(preregistration.get(name)):
            errors.append(f"preregistration.{name} is empty")
    early = [name for name in IDEA_LEVEL_FIELDS if name in preregistration or name in evaluation]
    if early:
        errors.append(f"evaluation sets idea-level fields at G0: {early}; list them in deferred")
    if set(to_list(evaluation.get("deferred"))) != set(DEFERRED):
        errors.append(f"evaluation.deferred must be exactly {sorted(DEFERRED)}")
    if not is_filled(evaluation.get("success_criterion")):
        errors.append("evaluation.success_criterion is empty")
    if not is_filled(evaluator.get("source")):
        errors.append("evaluation.evaluator.source is empty")
    directions = {
        to_object(problem.get("metric")).get("direction"),
        evaluator.get("direction"),
        preregistration.get("direction"),
    }
    if len(directions) != 1:
        errors.append("metric, evaluator and preregistration directions disagree")
    return errors


def build_answer_errors(name: str, answer: Json, value_field: str) -> list[str]:
    """A resource answer is either given with a value, or unknown with none."""
    status = answer.get("status")
    if status not in ANSWER_STATUSES:
        return [f"{name}.status must be given or unknown"]
    if status == "given" and not is_filled(answer.get(value_field)):
        return [f"{name} is given but {value_field} is empty"]
    return []


def build_resource_errors(resources: Json, deadline: Json) -> list[str]:
    estimate = to_object(resources.get("estimate"))
    errors = [f"resources.estimate has no {key}" for key in ESTIMATES if key not in estimate]
    for key in ESTIMATES:
        if key in estimate and not is_filled(to_object(estimate[key]).get("basis")):
            errors.append(f"resources.estimate.{key} has no basis")
    hardware = to_object(resources.get("user_hardware"))
    budget = to_object(resources.get("max_budget"))
    errors += build_answer_errors("resources.user_hardware", hardware, "gpus")
    errors += build_answer_errors("resources.max_budget", budget, "usd")
    statuses = {hardware.get("status"), budget.get("status"), deadline.get("status")}
    fits = resources.get("fits")
    if fits not in (True, False, "unknown"):
        errors.append("resources.fits must be true, false or unknown")
    elif fits == "unknown" and "unknown" not in statuses:
        errors.append("resources.fits is unknown although hardware, budget and deadline are given")
    elif fits is False and not resources.get("options_if_not"):
        errors.append("resources do not fit but options_if_not is empty")
    return errors


def build_rule_errors(autonomy: Json, contract: Json) -> list[str]:
    errors: list[str] = []
    if autonomy.get("auto_submit") is not False:
        errors.append("autonomy.auto_submit must be false: ARF never submits a paper")
    if not isinstance(autonomy.get("stop_each_phase"), bool):
        errors.append("autonomy.stop_each_phase must be true or false")
    if set(to_list(autonomy.get("stop_at_critical"))) != set(CRITICAL_STOPS):
        errors.append(f"autonomy.stop_at_critical must be all of {sorted(CRITICAL_STOPS)}")
    if "stop_rules" in contract:
        errors.append("the MVP contract has no stop_rules block")
    return errors


def read_venue_tastes() -> Json:
    with open(TASTES_PATH) as handle:
        return json.load(handle)


def build_user_taste_errors(user: Json) -> list[str]:
    if not isinstance(user.get("is_empty"), bool):
        return ["taste.user.is_empty must be true or false"]
    lists = ("deprioritized", "preferred", "contribution_models", "writing_models")
    if user["is_empty"] and any(user.get(k) for k in lists):
        return ["taste.user is marked empty but has answers"]
    models = [*to_list(user.get("contribution_models")), *to_list(user.get("writing_models"))]
    return [
        f"taste.user model {m.get('paper') or m.get('researcher')!r} has no what_to_emulate"
        for m in models
        if not is_filled(m.get("what_to_emulate"))
    ]


def build_taste_errors(taste: Json) -> list[str]:
    errors = build_user_taste_errors(to_object(taste.get("user")))
    ruled_out = set(to_list(taste.get("ruled_out")))
    floor = read_venue_tastes()["floor"]["ruled_out"]
    venue_points = to_list(to_object(taste.get("venue")).get("ruled_out"))
    missing = [point for point in [*floor, *venue_points] if point not in ruled_out]
    if missing:
        errors.append(f"taste.ruled_out lacks floor or venue points: {missing[:2]}")
    for conflict in to_list(taste.get("conflicts")):
        if not (is_filled(conflict.get("user_point")) and is_filled(conflict.get("venue_point"))):
            errors.append("taste.conflicts entries need user_point and venue_point")
    return errors


def build_contract_errors(contract: Json) -> list[str]:
    missing = [f"contract has no {block} block" for block in BLOCKS if block not in contract]
    if missing:
        return missing
    problem = contract["problem"]
    return (
        build_problem_errors(problem)
        + build_target_errors(contract["target"], contract["contribution_bar"])
        + build_evaluation_errors(contract["evaluation"], problem)
        + build_resource_errors(
            contract["resources"], to_object(to_object(contract["target"]).get("deadline"))
        )
        + build_rule_errors(contract["autonomy"], contract)
        + build_taste_errors(contract["taste"])
    )


def build_below_bar_errors(assessment: Json, tier: Any) -> list[str]:
    options = set(to_list(assessment.get("options")))
    errors: list[str] = []
    if assessment.get("applies") and (not options or not options <= BELOW_BAR_OPTIONS):
        errors.append(
            "below_bar_assessment applies but options are not raise_level/lower_tier/stop"
        )
    if tier == LOWEST_TIER and "lower_tier" in options:
        errors.append(
            f"below_bar_assessment offers lower_tier, but {LOWEST_TIER} is the lowest tier"
        )
    return errors


def is_form_question(text: Any) -> bool:
    """The form check's format rule: one question, ending with '?', within the word limit."""
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    is_one_question = stripped.endswith("?") and stripped.count("?") == 1
    return is_one_question and len(stripped.split()) <= MAX_QUESTION_WORDS


def calculate_verdict(criteria: list[Json], materials_checks: list[Json]) -> str:
    passed = {str(c.get("id")) for c in criteria if c.get("passes") is True}
    has_material_issue = any(m.get("status") == "issue" for m in materials_checks)
    if set(BLOCKING_CRITERIA) <= passed and not has_material_issue:
        return "accepted"
    return "needs_revision"


def build_revision_errors(payload: Json, failed: set[str]) -> list[str]:
    errors = [] if payload.get("issues") else ["needs_revision needs issues"]
    rewrites = to_list(payload.get("suggested_rewrites"))
    if failed & QUESTION_CRITERIA and not MIN_REWRITES <= len(rewrites) <= MAX_REWRITES:
        errors.append(f"{len(rewrites)} suggested_rewrites, expected 2 or 3")
    for rewrite in rewrites:
        if not is_form_question(rewrite.get("question")) or not is_filled(rewrite.get("changes")):
            errors.append(f"rewrite {rewrite.get('question')!r} fails the form or has no changes")
    venues = to_list(payload.get("suggested_venues"))
    if "venue_fit" in failed and not MIN_REWRITES <= len(venues) <= MAX_REWRITES:
        errors.append("venue_fit failed: suggest 2 or 3 CORE B, A or A* venues")
    return errors


def build_paper_record_errors(name: str, paper: Json) -> list[str]:
    """A paper record from lit.py: a title and at least one id."""
    if is_filled(paper.get("title")) and (is_filled(paper.get("id")) or paper.get("openalex_id")):
        return []
    return [f"{name} needs a title and an id or openalex_id"]


def build_related_paper_errors(related: Any, criteria: list[Json]) -> list[str]:
    if not isinstance(related, list):
        return ["related_papers must be a list (empty when the searches found nothing close)"]
    papers = cast(list[Json], related)
    errors: list[str] = []
    if len(papers) > MAX_RELATED_PAPERS:
        errors.append(f"related_papers holds at most {MAX_RELATED_PAPERS} papers")
    for index, paper in enumerate(papers):
        errors += build_paper_record_errors(f"related_papers[{index}]", paper)
        if paper.get("relation") not in PAPER_RELATIONS:
            errors.append(f"related_papers[{index}].relation must be answers or close")
    is_answered = any(c.get("id") == "not_answered" and c.get("passes") is False for c in criteria)
    if is_answered and not any(p.get("relation") == "answers" for p in papers):
        errors.append("not_answered failed: list the answering paper with relation answers")
    return errors


def build_resolved_source_errors(sources: list[Json]) -> list[str]:
    errors: list[str] = []
    for index, source in enumerate(sources):
        errors += build_paper_record_errors(f"resolved_sources[{index}]", source)
        if source.get("found_by") not in SOURCE_ORIGINS:
            errors.append(
                f"resolved_sources[{index}].found_by must be one of {sorted(SOURCE_ORIGINS)}"
            )
    return errors


def build_check_question_errors(result: Json) -> list[str]:
    payload = to_object(result.get("payload"))
    criteria = to_list(payload.get("criteria"))
    materials_checks = to_list(payload.get("materials_checks"))
    errors: list[str] = []
    ids = [str(c.get("id")) for c in criteria]
    if sorted(ids) != sorted(CRITERIA):
        errors.append(f"criteria must be exactly {sorted(CRITERIA)}, once each")
    for criterion in criteria:
        if not isinstance(criterion.get("passes"), bool) or not is_filled(criterion.get("reason")):
            errors.append(f"criterion {criterion.get('id')} needs passes and a reason")
    if any(m.get("status") not in MATERIAL_STATUSES for m in materials_checks):
        errors.append("materials_checks status must be ok, issue or warning")
    errors += build_related_paper_errors(payload.get("related_papers"), criteria)
    verdict = payload.get("verdict")
    expected = calculate_verdict(criteria, materials_checks)
    if verdict not in VERDICTS:
        errors.append(f"verdict {verdict!r} must be accepted or needs_revision")
    elif verdict != expected:
        errors.append(f"the criteria give {expected}, not {verdict}")
    if not is_filled(payload.get("message_to_user")):
        errors.append("message_to_user is empty")
    if result.get("open_questions"):
        errors.append("check_question asks through message_to_user, not open_questions")
    if expected == "needs_revision":
        failed = {str(c.get("id")) for c in criteria if c.get("passes") is False}
        errors += build_revision_errors(payload, failed)
    return errors


def build_option_errors(option: Json) -> list[str]:
    name = option.get("id")
    errors: list[str] = []
    if len(to_list(option.get("lifting_chain"))) < 2:
        errors.append(f"option {name}: lifting_chain needs level 0 and the lifted problem")
    for field in ("lifted_problem", "gives_up"):
        if not is_filled(option.get(field)):
            errors.append(f"option {name}: {field} is empty")
    tests = to_object(option.get("tests"))
    if len(to_list(tests.get("solution_families"))) < MIN_SOLUTION_FAMILIES:
        errors.append(f"option {name}: name at least 3 solution families")
    if not (is_filled(tests.get("no_method_name")) and is_filled(tests.get("input_is_one_family"))):
        errors.append(f"option {name}: tests need evidence for every lifting test")
    reachable = to_object(option.get("reachable_level")).get("level")
    if reachable not in LEVELS:
        errors.append(f"option {name}: reachable_level.level must be L0 to L5")
    return errors + [
        f"option {name}: {e}"
        for e in build_assumption_errors(to_list(option.get("hidden_assumptions")))
    ]


def build_lifting_question_errors(
    questions: list[Json], option_ids: list[str], lifting_round: Any
) -> list[str]:
    errors = [f"{len(questions)} questions, at most {MAX_QUESTIONS}"] * (
        len(questions) > MAX_QUESTIONS
    )
    by_field = {str(q.get("field")): q for q in questions}
    errors += [f"ask {f}" for f in REQUIRED_LIFTING_FIELDS if f not in by_field]
    if lifting_round == 1:
        errors += [f"round 1 must ask {f}" for f in RESOURCE_QUESTION_FIELDS if f not in by_field]
    for field in RESOURCE_QUESTION_FIELDS:
        if field in by_field and by_field[field].get("default_if_unanswered") != "unknown":
            errors.append(f"{field} must allow unknown, as its default")
    stop = to_object(by_field.get("autonomy.stop_each_phase"))
    if lifting_round == 1 and not stop:
        errors.append("round 1 must ask autonomy.stop_each_phase")
    if stop and (
        stop.get("default_if_unanswered") != "yes"
        or "recommended" not in str(stop.get("question")).casefold()
    ):
        errors.append("autonomy.stop_each_phase must default to yes and say it is recommended")
    choice = to_object(by_field.get("lifting_choice"))
    if choice and set(to_list(choice.get("options"))) != {*option_ids, "none"}:
        errors.append("lifting_choice options must be the option ids and none")
    if choice.get("default_if_unanswered") is not None:
        errors.append("lifting_choice has no default: the user must answer")
    for question in questions:
        needed = ("question", "why_it_changes", "field")
        if question.get("field") != "lifting_choice":
            needed += ("default_if_unanswered",)
        errors += [
            f"question {question.get('id')} has no {f}"
            for f in needed
            if not is_filled(question.get(f))
        ]
    return errors


def build_propose_lifting_errors(result: Json, tier: Any) -> list[str]:
    payload = to_object(result.get("payload"))
    options = to_list(payload.get("lifting_options"))
    ids = [str(o.get("id")) for o in options]
    errors: list[str] = []
    if not isinstance(payload.get("lifting_round"), int) or payload["lifting_round"] < 1:
        errors.append("lifting_round must be 1 or more")
    if payload.get("question_kind") not in QUESTION_KINDS:
        errors.append(f"question_kind must be one of {sorted(QUESTION_KINDS)}")
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        errors.append(f"{len(options)} lifting_options, expected 2 or 3")
    if len(set(ids)) < len(ids) or not all(re.fullmatch(r"LP\d+", i) for i in ids):
        errors.append("lifting option ids must be unique and look like LP1, LP2")
    for option in options:
        errors += build_option_errors(option)
    if payload.get("recommended") not in ids or not is_filled(payload.get("recommended_reason")):
        errors.append("recommended must be an option id, with recommended_reason")
    errors += build_below_bar_errors(to_object(payload.get("below_bar_assessment")), tier)
    questions = to_list(result.get("open_questions"))
    return errors + build_lifting_question_errors(questions, ids, payload.get("lifting_round"))


def build_form_errors(contract: Json, form: Json, venue_record: Json) -> list[str]:
    errors: list[str] = []
    question = to_object(contract.get("problem")).get("research_question")
    if str(question or "").strip() != str(form.get("research_question") or "").strip():
        errors.append("problem.research_question differs from the accepted question in the form")
    target = to_object(contract.get("target"))
    expected_venue = f"{venue_record.get('acronym')} {venue_record.get('year')}"
    if target.get("venue") != expected_venue:
        errors.append(f"target.venue must be {expected_venue!r}, from the venue record")
    if target.get("tier") != venue_record.get("tier"):
        errors.append(f"target.tier must be the venue's CORE rank {venue_record.get('tier')!r}")
    venue_taste = to_object(to_object(contract.get("taste")).get("venue"))
    cluster = venue_record.get("taste_cluster")
    if venue_taste.get("cluster") != cluster:
        errors.append(f"taste.venue must be the {cluster!r} profile, from the venue record")
    elif venue_taste.get("ruled_out") != read_venue_tastes()["clusters"].get(str(cluster), {}).get(
        "ruled_out"
    ):
        errors.append("taste.venue must copy the cluster profile as it is")
    return errors


def build_write_contract_errors(result: Json) -> list[str]:
    payload = to_object(result.get("payload"))
    errors = build_contract_errors(to_object(payload.get("contract")))
    if payload.get("question_kind") not in QUESTION_KINDS:
        errors.append(f"question_kind must be one of {sorted(QUESTION_KINDS)}")
    if to_object(payload.get("question_check")).get("verdict") != "accepted":
        errors.append("question_check.verdict must be accepted before a contract is written")
    if len(to_list(payload.get("lifting_chain"))) < 2:
        errors.append("lifting_chain needs level 0 and the lifted problem")
    decision = to_object(payload.get("lifting_decision"))
    if not re.fullmatch(r"LP\d+|own", str(decision.get("option_id"))):
        errors.append("lifting_decision.option_id must be an option id (LP1...) or own")
    if not isinstance(decision.get("rounds"), int) or decision["rounds"] < 1:
        errors.append("lifting_decision.rounds must be 1 or more")
    errors += build_resolved_source_errors(to_list(payload.get("resolved_sources")))
    for assumption in to_list(payload.get("intake_assumptions")):
        if assumption.get("source") not in ASSUMPTION_SOURCES:
            errors.append(f"intake assumption {assumption.get('id')} has source outside the enum")
    tier = to_object(to_object(payload.get("contract")).get("target")).get("tier")
    errors += build_below_bar_errors(to_object(payload.get("below_bar_assessment")), tier)
    if result.get("open_questions"):
        errors.append("write_contract must not ask questions")
    return errors


def build_result_errors(
    result: Json, *, stage: str, form: Json | None = None, venue_record: Json | None = None
) -> list[tuple[str, str]]:
    """(location, message) pairs for every broken rule of the given stage."""
    if result.get("outcome") not in OUTCOMES:
        return [("outcome", f"must be one of {sorted(OUTCOMES)}")]
    if result["outcome"] == "blocked":
        return [] if is_filled(result.get("blocked_reason")) else [("blocked_reason", "is empty")]
    tier = to_object(venue_record).get("tier")
    if stage == "check_question":
        return [("payload", e) for e in build_check_question_errors(result)]
    if stage == "propose_lifting":
        return [("payload", e) for e in build_propose_lifting_errors(result, tier)]
    if stage != "write_contract":
        raise ValueError(f"unknown stage {stage!r}")
    errors = [("payload", e) for e in build_write_contract_errors(result)]
    if form is not None and venue_record is not None:
        contract = to_object(to_object(result.get("payload")).get("contract"))
        errors += [("form", e) for e in build_form_errors(contract, form, venue_record)]
    return errors


def read_json(path: str | None) -> Json | None:
    if path is None:
        return None
    with open(path) as handle:
        return json.load(handle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("result")
    parser.add_argument("--stage", choices=STAGES, required=True)
    parser.add_argument("--form")
    parser.add_argument("--venue-record")
    args = parser.parse_args(argv)
    try:
        result = read_json(args.result)
        form, venue_record = read_json(args.form), read_json(args.venue_record)
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read input: {err}"}))
        return 2
    if not is_json_object(result):
        print(json.dumps({"error": "result.json is not a JSON object"}))
        return 2
    errors = build_result_errors(result, stage=args.stage, form=form, venue_record=venue_record)
    for location, message in errors:
        print(json.dumps({"at": location, "error": message}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
