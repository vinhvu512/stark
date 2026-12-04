"""Check an idea-generation result.json for any of its three stages. Standard library only.

Stages (references/rounds.md): select_operators, generate (one operator, references/bundle.md) and
merge_pool. The stage comes from --stage or payload.stage, and defaults to generate.
Usage: python validate_result.py <result.json> [--stage S] [--map <frontier map json>]
  [--contract <contract.problem json>] [--min-level L3] [--k 3] [--batches <generate results>...]
  [--final-round] [--refutations <refutation-scan results>...] [--survivors N1 N2...]
Prints one JSON line per error. Exit codes: 0 valid, 1 invalid, 2 malformed input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator
from typing import Any, TypeGuard, cast

LEVELS = ("L0", "L1", "L2", "L3", "L4", "L5")
OPERATOR_FIELDS = {
    "break_assumption": (
        "assumption_id",
        "assumption_class",
        "evidence_it_is_assumed",
        "what_replaces_it",
        "what_becomes_possible",
    ),
    "transfer_mechanism": (
        "transfer_kind",
        "bottleneck",
        "bottleneck_evidence",
        "source_field",
        "source_paper_ids",
        "structural_mapping",
        "why_non_obvious",
    ),
    "invert_formulation": (
        "formulation_element",
        "original_formulation",
        "inverted_formulation",
        "what_becomes_possible",
        "what_is_lost",
    ),
    "unify_abstract": (
        "family_ids",
        "shared_structure",
        "general_form",
        "instances",
        "new_instance",
        "testable_prediction",
    ),
    "oracle_gap": (
        "oracle_definition",
        "gap_evidence_ids",
        "gap_estimate",
        "approximation",
        "what_is_lost",
    ),
    "extreme_regime": (
        "quantity",
        "usual_range",
        "usual_range_evidence_ids",
        "extreme_value",
        "what_breaks",
        "what_emerges",
    ),
    "contradiction_lens": ("contradiction_ids", "conflict", "resolving_mechanism"),
    "diagnostic_lens": (
        "observation_kind",
        "failure_claim_ids",
        "failure_pattern",
        "causal_hypothesis",
    ),
    "merge_lines": ("line_a_ids", "line_b_ids", "cross_citation_evidence", "interaction_claim"),
}
TRANSFER_KINDS = {"across_fields", "across_time"}
ACROSS_TIME_FIELDS = ("blocker", "blocker_gone_evidence")
OBSERVATION_KINDS = {"failure", "anomaly"}
MIN_UNIFIED_FAMILIES = 2
LEVEL_CEILING = {
    "break_assumption": "L4",
    "transfer_mechanism": "L3",
    "invert_formulation": "L4",
    "unify_abstract": "L4",
    "oracle_gap": "L3",
    "extreme_regime": "L4",
    "merge_lines": "L3",
    "contradiction_lens": "L3",
    "diagnostic_lens": "L3",
}
ASSUMPTION_CLASSES = {"soft", "hidden", "hard"}
MECHANISM_TYPES = {
    "objective",
    "architecture_component",
    "optimisation_procedure",
    "data_or_augmentation",
    "inference_or_decoding",
    "representation",
    "formulation",
    "evaluation_or_diagnostic",
    "theory",
}
CHANGE_LAYERS = {
    "data",
    "model",
    "objective",
    "training",
    "inference",
    "evaluation",
    "problem_formulation",
}
RIVAL_CLASSES = {
    "tuning_budget",
    "extra_compute",
    "generic_controls",
    "data_leakage",
    "evaluation_artifact",
    "seed_variance",
    "benchmark_specificity",
    "competing_mechanism",
}
STAGES = ("select_operators", "generate", "merge_pool")
SELECTION_ROLES = {"fit", "exploration"}
MIN_FIRST_ROUND_OPERATORS = 3
MAX_ROUND_OPERATORS = 5
BATCH_SIZES = {2, 3}
MIN_DISTINCT_MECHANISMS = 5
BATCH_ID = re.compile(r"^B\d+$")
# Early drops need evidence or a rule a reader can check; judgements of value never drop an idea.
DISCARD_REASONS = {
    "banlist",
    "tuning_only",
    "same_as_candidate",
    "duplicate_mechanism",
    "prior_art",
}
REMOVE_REASONS = (DISCARD_REASONS - {"same_as_candidate"}) | {"same_as_survivor"}
REVISION_FIELDS = ("pool_id", "refuting_paper", "what_changes")
EVIDENCE_REASONS = {"duplicate_mechanism", "prior_art"}
# Doubts that once dropped an idea; now a flagged risk that refutation-scan checks independently.
RISK_FLAGS = {
    "below_bar_zone",
    "below_minimum_level",
    "looks_obvious",
    "packaging",
    "unclear",
    "similar_work",
}
EVIDENCED_FLAGS = {"looks_obvious", "similar_work", "below_bar_zone"}
PRIOR_ART_STATUSES = {"not_found_in_quick_check", "suspected_duplicate", "incomplete"}
PRIOR_ART_QUERY_KINDS = ("mechanism", "cross_field", "terminology", "effect")
MECHANISM_MATCHES = {"same", "other_setting", "different"}
COVERING_MATCHES = {"same", "other_setting"}
NEW_COMPONENT_LEVEL = "L3"
MATCH_PARTS = {"problem", "mechanism", "effect"}
OUTCOMES = {"complete", "partial", "blocked"}
BANNED_DELTA_WORDS = re.compile(r"\b(novel|first|unprecedented)\b", flags=re.I)
MAX_DELTA_WORDS = 45
MIN_NEIGHBOURS = 3
MIN_RIVALS = 3
MIN_RISKS = 3
MIN_INTERACTION_WORDS = 15
REQUIRED_TEXT_FIELDS = (
    "title",
    "delta_statement",
    "why_not_done",
    "ablation_that_isolates_mechanism",
)


def is_json_object(value: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def is_json_array(value: Any) -> TypeGuard[list[Any]]:
    return isinstance(value, list)


def to_json_object(value: Any) -> dict[str, Any]:
    """value unchanged, or an empty object when it is falsy."""
    return value or {}


def to_json_array(value: Any) -> list[Any]:
    """value unchanged, or an empty list when it is falsy."""
    return value or []


def find_dicts(node: Any) -> Iterator[dict[str, Any]]:
    if is_json_object(node):
        yield node
        for child in node.values():
            yield from find_dicts(child)
    elif is_json_array(node):
        for child in node:
            yield from find_dicts(child)


def build_known_ids(frontier_map: Any, new_sources: list[Any]) -> set[str]:
    """Every record id in the map (papers, claims, openings...), assumption and new-source ids."""
    known: set[str] = set()
    for record in find_dicts([frontier_map, new_sources]):
        for field in ("id", "assumption", "openalex_id", "arxiv_id", "doi"):
            if isinstance(record.get(field), str) and record[field]:
                known.add(record[field])
    return known


def to_level_rank(level: Any) -> int:
    return LEVELS.index(level) if level in LEVELS else -1


def is_filled(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return bool(value)


def build_delta_errors(delta: Any) -> list[str]:
    if not isinstance(delta, str) or not delta.strip():
        return ["delta_statement is empty"]
    errors: list[str] = []
    if len(delta.split()) > MAX_DELTA_WORDS:
        errors.append(f"delta_statement has more than {MAX_DELTA_WORDS} words")
    if len(re.findall(r"[.!?](\s+[A-Z]|$)", delta.strip())) > 1:
        errors.append("delta_statement is more than one sentence")
    banned = BANNED_DELTA_WORDS.search(delta)
    if banned:
        errors.append(f"delta_statement uses the word '{banned.group(0)}'")
    return errors


def build_operator_errors(idea: dict[str, Any], operator: str) -> list[str]:
    fields = to_json_object(idea.get("operator_fields"))
    errors = [
        f"operator_fields.{name} is missing"
        for name in OPERATOR_FIELDS[operator]
        if not is_filled(fields.get(name))
    ]
    if operator == "break_assumption" and fields.get("assumption_class") not in ASSUMPTION_CLASSES:
        errors.append("assumption_class must be soft, hidden or hard")
    if operator == "break_assumption" and fields.get("assumption_class") == "hard":
        errors.append("a hard assumption cannot be broken; pick a soft or hidden one")
    return errors + build_operator_kind_errors(fields, operator)


def build_operator_kind_errors(fields: dict[str, Any], operator: str) -> list[str]:
    """The checks that depend on an operator's own kind field."""
    if operator == "transfer_mechanism":
        if fields.get("transfer_kind") not in TRANSFER_KINDS:
            return ["transfer_kind must be across_fields or across_time"]
        if fields["transfer_kind"] == "across_time":
            return [
                f"operator_fields.{name} is missing (an across_time transfer needs it)"
                for name in ACROSS_TIME_FIELDS
                if not is_filled(fields.get(name))
            ]
    if operator == "diagnostic_lens" and fields.get("observation_kind") not in OBSERVATION_KINDS:
        return ["observation_kind must be failure or anomaly"]
    if (
        operator == "unify_abstract"
        and len(to_json_array(fields.get("family_ids"))) < MIN_UNIFIED_FAMILIES
    ):
        return [f"family_ids needs at least {MIN_UNIFIED_FAMILIES} families to unify"]
    return []


def build_level_errors(idea: dict[str, Any], operator: str, min_level: str | None) -> list[str]:
    contribution = to_json_object(idea.get("contribution"))
    level = contribution.get("target_level")
    rank = to_level_rank(level)
    if rank < 1 or rank > 4:
        return [f"target_level must be L1 to L4, got {level!r}"]
    errors: list[str] = []
    below_minimum = min_level and rank < to_level_rank(min_level)
    if below_minimum and "below_minimum_level" not in to_risk_flags(idea):
        errors.append(
            f"target_level {level} is below the contract minimum {min_level}; "
            "keep the idea and flag a risk below_minimum_level"
        )
    ceiling = LEVEL_CEILING[operator]
    interaction = str(to_json_object(idea.get("operator_fields")).get("interaction_claim") or "")
    if operator == "merge_lines" and len(interaction.split()) < MIN_INTERACTION_WORDS:
        ceiling = "L1"
    if rank > to_level_rank(ceiling):
        errors.append(f"target_level {level} is above the {operator} ceiling {ceiling}")
    if not is_filled(contribution.get("level_argument")):
        errors.append("level_argument is empty")
    if contribution.get("mechanism_type") not in MECHANISM_TYPES:
        errors.append(f"mechanism_type {contribution.get('mechanism_type')!r} is not in the enum")
    if contribution.get("change_layer") not in CHANGE_LAYERS:
        errors.append(f"change_layer {contribution.get('change_layer')!r} is not in the enum")
    return errors


def find_covering_ids(idea: dict[str, Any]) -> list[str]:
    """Ids the bundle itself says already have its mechanism: neighbours and suspects."""
    neighbours = [
        str(n.get("id"))
        for n in to_json_array(idea.get("nearest_neighbours"))
        if is_json_object(n) and n.get("mechanism_match") in COVERING_MATCHES
    ]
    check = to_json_object(idea.get("prior_art_check"))
    suspects = [
        str(s.get("id"))
        for s in to_json_array(check.get("suspects"))
        if is_json_object(s) and "mechanism" in to_json_array(s.get("matches"))
    ]
    return sorted(set(neighbours + suspects))


def build_new_component_errors(idea: dict[str, Any]) -> list[str]:
    """L3 or above over a covered mechanism must name the part no covering paper has."""
    level = to_json_object(idea.get("contribution")).get("target_level")
    covering = find_covering_ids(idea)
    if to_level_rank(level) < to_level_rank(NEW_COMPONENT_LEVEL) or not covering:
        return []
    component = to_json_object(to_json_object(idea.get("contribution")).get("new_component"))
    if not is_filled(component.get("description")):
        return [
            f"target_level {level} over a covered mechanism ({', '.join(covering)}) needs "
            "contribution.new_component naming the part they lack; otherwise target L2"
        ]
    absent_from = {str(i) for i in to_json_array(component.get("absent_from"))}
    missing = [i for i in covering if i not in absent_from]
    if missing:
        return [f"new_component.absent_from must list every covering paper: {', '.join(missing)}"]
    return []


def to_risk_flags(idea: dict[str, Any]) -> set[str]:
    return {
        str(risk.get("flag")) for risk in to_json_array(idea.get("risks")) if is_json_object(risk)
    }


def build_risk_errors(idea: dict[str, Any]) -> list[str]:
    risks = to_json_array(idea.get("risks"))
    errors: list[str] = []
    if len(risks) < MIN_RISKS:
        errors.append(f"fewer than {MIN_RISKS} risks from the pre-mortem")
    flags: list[str] = []
    for risk in risks:
        if not is_json_object(risk) or not is_filled(risk.get("risk")):
            errors.append("each risk needs a risk text")
            continue
        if risk.get("flag") is not None:
            flags.append(str(risk["flag"]))
            errors += build_flag_errors(risk)
    errors += [
        f"risk flag {f!r} appears more than once" for f in sorted(set(flags)) if flags.count(f) > 1
    ]
    return errors


def build_flag_errors(risk: dict[str, Any]) -> list[str]:
    """A flag is from the enum, and a flag about existing work or zones names its evidence."""
    flag = risk["flag"]
    if flag not in RISK_FLAGS:
        return [f"risk flag {flag!r} is not in the enum"]
    if flag in EVIDENCED_FLAGS and not to_json_array(risk.get("evidence_ids")):
        return [f"risk flag {flag!r} needs evidence_ids"]
    return []


def build_hypothesis_errors(idea: dict[str, Any]) -> list[str]:
    hypothesis = to_json_object(idea.get("hypothesis"))
    errors = [
        f"hypothesis.{name} is empty"
        for name in ("claim", "prediction", "falsifier", "mechanism_prediction")
        if not is_filled(hypothesis.get(name))
    ]
    rivals = to_json_array(hypothesis.get("rival_explanations"))
    if len(rivals) < MIN_RIVALS:
        errors.append(f"fewer than {MIN_RIVALS} rival_explanations")
    for rival in rivals:
        rival_class = rival.get("class") if is_json_object(rival) else None
        if rival_class not in RIVAL_CLASSES:
            errors.append(f"rival class {rival_class!r} is not in the enum")
        elif not is_filled(rival.get("how_to_rule_out")):
            errors.append(f"rival {rival_class} has no how_to_rule_out")
    return errors


def build_grounding_errors(idea: dict[str, Any], known_ids: set[str] | None) -> list[str]:
    errors: list[str] = []
    neighbours = to_json_array(idea.get("nearest_neighbours"))
    if len(neighbours) < MIN_NEIGHBOURS:
        errors.append(f"fewer than {MIN_NEIGHBOURS} nearest_neighbours")
    for neighbour in neighbours:
        if not (is_filled(neighbour.get("overlap")) and is_filled(neighbour.get("difference"))):
            errors.append(f"neighbour {neighbour.get('id')} lacks overlap or difference")
        if neighbour.get("mechanism_match") not in MECHANISM_MATCHES:
            errors.append(
                f"neighbour {neighbour.get('id')} mechanism_match must be same, other_setting "
                "or different"
            )
    grounded = to_json_array(idea.get("grounded_in"))
    if not grounded:
        errors.append("grounded_in is empty")
    if known_ids is None:
        return errors
    cited = [str(n.get("id")) for n in neighbours] + [str(g) for g in grounded]
    errors += [f"id {i} is not in the map or new_sources" for i in cited if i not in known_ids]
    return errors


def build_experiment_errors(idea: dict[str, Any]) -> list[str]:
    experiment = to_json_object(idea.get("cheapest_refuting_experiment"))
    errors: list[str] = []
    if experiment.get("rung") != "probe":
        errors.append("cheapest_refuting_experiment.rung must be 'probe'")
    for name in ("design", "baseline", "decision_rule"):
        if not is_filled(experiment.get(name)):
            errors.append(f"cheapest_refuting_experiment.{name} is empty")
    if not isinstance(experiment.get("est_gpu_hours"), (int, float)):
        errors.append("cheapest_refuting_experiment.est_gpu_hours must be a number")
    if "probe" not in (idea.get("resource_estimate") or {}):
        errors.append("resource_estimate has no probe rung")
    return errors


def build_prior_art_errors(idea: dict[str, Any], known_ids: set[str] | None) -> list[str]:
    check = idea.get("prior_art_check")
    if not is_json_object(check):
        return ["prior_art_check is missing"]
    status = check.get("status")
    if status not in PRIOR_ART_STATUSES:
        return [f"prior_art_check.status {status!r} is not in the enum"]
    queries = to_json_array(check.get("queries"))
    kinds = sorted(str(q.get("kind")) for q in queries if is_json_object(q))
    errors: list[str] = []
    if status != "incomplete" and kinds != sorted(PRIOR_ART_QUERY_KINDS):
        errors.append(
            "prior_art_check needs one mechanism, one cross_field, one terminology and one "
            "effect query"
        )
    suspects = to_json_array(check.get("suspects"))
    if (status == "suspected_duplicate") != bool(suspects):
        errors.append("status is suspected_duplicate if and only if there are suspects")
    for suspect in suspects:
        errors += build_suspect_errors(suspect, known_ids)
    return errors


def build_suspect_errors(suspect: dict[str, Any], known_ids: set[str] | None) -> list[str]:
    suspect_id = str(suspect.get("id"))
    errors: list[str] = []
    matches = to_json_array(suspect.get("matches"))
    if not matches or not set(matches) <= MATCH_PARTS:
        errors.append(f"suspect {suspect_id} matches must list problem, mechanism or effect")
    if not is_filled(suspect.get("quote")):
        errors.append(f"suspect {suspect_id} has no quote")
    if known_ids is not None and suspect_id not in known_ids:
        errors.append(f"suspect {suspect_id} is not in the map or new_sources")
    return errors


def build_discard_errors(discarded: dict[str, Any], known_ids: set[str] | None) -> list[str]:
    reason = discarded.get("reason")
    if reason not in DISCARD_REASONS:
        return [
            f"reason {reason!r} is not a discard reason; keep the idea and flag the doubt in risks"
        ]
    if reason == "same_as_candidate":
        return [] if is_filled(discarded.get("same_as")) else ["same_as_candidate needs same_as"]
    return build_evidence_errors(discarded, known_ids)


def build_evidence_errors(discarded: dict[str, Any], known_ids: set[str] | None) -> list[str]:
    """A drop for existing work needs a paper id and a quote; other reasons need nothing more."""
    reason = discarded.get("reason")
    if reason not in EVIDENCE_REASONS:
        return []
    errors = [
        f"{reason} discard needs {name}"
        for name in ("paper_id", "quote")
        if not is_filled(discarded.get(name))
    ]
    paper_id = discarded.get("paper_id")
    if known_ids is not None and is_filled(paper_id) and str(paper_id) not in known_ids:
        errors.append(f"paper_id {paper_id} is not in the map or new_sources")
    return errors


def build_idea_errors(
    idea: dict[str, Any], operator: str, *, min_level: str | None, known_ids: set[str] | None
) -> list[str]:
    if idea.get("operator") != operator:
        return [f"operator {idea.get('operator')!r} differs from payload.operator {operator!r}"]
    errors = [f"{name} is empty" for name in REQUIRED_TEXT_FIELDS if not is_filled(idea.get(name))]
    errors += build_delta_errors(idea.get("delta_statement"))
    errors += build_operator_errors(idea, operator)
    errors += build_level_errors(idea, operator, min_level)
    errors += build_new_component_errors(idea)
    errors += build_hypothesis_errors(idea)
    errors += build_grounding_errors(idea, known_ids)
    errors += build_experiment_errors(idea)
    errors += build_risk_errors(idea)
    errors += build_prior_art_errors(idea, known_ids)
    return errors


def build_reserve_errors(reserve: Any) -> list[str]:
    if not is_json_object(reserve):
        return ["reserve entry is not an object"]
    errors = [f"{name} is empty" for name in ("summary", "grounded_in") if not reserve.get(name)]
    if reserve.get("mechanism_type") not in MECHANISM_TYPES:
        errors.append(f"mechanism_type {reserve.get('mechanism_type')!r} is not in the enum")
    return errors


def build_revision_errors(idea: dict[str, Any], refuted: set[str] | None) -> list[str]:
    """A revision names the refuted entry, its refuting paper and what the new mechanism changes."""
    revision = idea.get("revises")
    if revision is None:
        return []
    if not is_json_object(revision):
        return ["revises must be an object"]
    errors = [
        f"revises.{name} is empty" for name in REVISION_FIELDS if not is_filled(revision.get(name))
    ]
    if refuted is not None and revision.get("pool_id") not in refuted:
        errors.append(f"revises.pool_id {revision.get('pool_id')!r} is not a refuted entry")
    return errors


def read_refuted_entries(refutations: list[Any] | None) -> set[str] | None:
    """Pool ids judged by the refutation results given as feedback."""
    if refutations is None:
        return None
    return {str(to_json_object(r).get("pool_id")) for r in refutations}


def to_refutation_records(refutations: list[Any] | None) -> list[Any]:
    """The candidate papers of each refutation result, so feedback papers count as known ids."""
    return [
        to_json_object(to_json_object(r).get("payload")).get("candidates") or []
        for r in refutations or []
    ]


def build_generate_errors(
    result: dict[str, Any],
    *,
    frontier_map: Any,
    min_level: str | None,
    k: int | None,
    refutations: list[Any] | None = None,
) -> list[tuple[str, str]]:
    """One operator call: its bundles, early drops, unbundled reserve and any revisions."""
    payload = to_json_object(result.get("payload"))
    operator = payload.get("operator")
    if operator not in OPERATOR_FIELDS:
        return [("payload.operator", f"{operator!r} is not an operator")]
    ideas = to_json_array(payload.get("ideas"))
    errors: list[tuple[str, str]] = []
    if not BATCH_ID.match(str(payload.get("batch_id") or "")):
        errors.append(("payload.batch_id", "must be the params.batch_id, such as B1"))
    if not ideas:
        errors.append(("payload.ideas", "is empty"))
    if k is not None and result["outcome"] == "complete" and len(ideas) != k:
        errors.append(("payload.ideas", f"has {len(ideas)} ideas, expected {k}"))
    known_ids = None
    if frontier_map is not None:
        known_ids = build_known_ids(
            [frontier_map, to_refutation_records(refutations)],
            to_json_array(payload.get("new_sources")),
        )
    refuted = read_refuted_entries(refutations)
    for index, reserve in enumerate(to_json_array(payload.get("reserve"))):
        errors += [(f"reserve[{index}]", message) for message in build_reserve_errors(reserve)]
    for index, idea in enumerate(ideas):
        location = f"ideas[{index}]"
        for message in build_idea_errors(idea, operator, min_level=min_level, known_ids=known_ids):
            errors.append((location, message))
        errors += [(location, m) for m in build_revision_errors(idea, refuted)]
    deltas = [str(i.get("delta_statement", "")).strip().lower() for i in ideas]
    if len(set(deltas)) < len(deltas):
        errors.append(("payload.ideas", "two ideas share the same delta statement"))
    for index, discarded in enumerate(to_json_array(payload.get("discarded"))):
        for message in build_discard_errors(discarded, known_ids):
            errors.append((f"discarded[{index}]", message))
    return errors


def build_selection_errors(
    payload: dict[str, Any], known_ids: set[str] | None
) -> list[tuple[str, str]]:
    """select_operators: a reasoned choice among the nine, never a random draw."""
    selected = [s for s in to_json_array(payload.get("selected")) if is_json_object(s)]
    skipped = [s for s in to_json_array(payload.get("not_selected")) if is_json_object(s)]
    first_round = payload.get("round", 1) == 1
    low = MIN_FIRST_ROUND_OPERATORS if first_round else 1
    errors: list[tuple[str, str]] = []
    if not low <= len(selected) <= MAX_ROUND_OPERATORS:
        errors.append(
            (
                "payload.selected",
                f"has {len(selected)} operators, expected {low} to {MAX_ROUND_OPERATORS}",
            )
        )
    for index, selection in enumerate(selected):
        errors += [(f"selected[{index}]", m) for m in build_choice_errors(selection, known_ids)]
    names = [str(s.get("operator")) for s in selected]
    skipped_names = [str(s.get("operator")) for s in skipped]
    if len(set(names)) < len(names):
        errors.append(("payload.selected", "an operator is selected twice in one round"))
    roles = [s.get("role") for s in selected]
    if roles.count("exploration") > 1:
        errors.append(("payload.selected", "at most one operator may have role exploration"))
    if selected and "fit" not in roles:
        errors.append(("payload.selected", "at least one operator needs role fit"))
    for name in sorted(set(names) & set(skipped_names)):
        errors.append(("payload.not_selected", f"{name} is both selected and not selected"))
    missing = sorted(set(OPERATOR_FIELDS) - set(names) - set(skipped_names))
    if missing:
        errors.append(("payload.not_selected", f"give a reason for {', '.join(missing)}"))
    for index, skip in enumerate(skipped):
        if skip.get("operator") not in OPERATOR_FIELDS:
            errors.append(
                (f"not_selected[{index}]", f"{skip.get('operator')!r} is not an operator")
            )
        if not is_filled(skip.get("reason")):
            errors.append((f"not_selected[{index}]", "reason is empty"))
    return errors


def build_choice_errors(selection: dict[str, Any], known_ids: set[str] | None) -> list[str]:
    if selection.get("operator") not in OPERATOR_FIELDS:
        return [f"{selection.get('operator')!r} is not an operator"]
    errors: list[str] = []
    if selection.get("role") not in SELECTION_ROLES:
        errors.append("role must be fit or exploration")
    if not is_filled(selection.get("reason")):
        errors.append("reason is empty")
    if selection.get("k") not in BATCH_SIZES:
        errors.append("k must be 2 or 3")
    evidence = [str(i) for i in to_json_array(selection.get("evidence_ids"))]
    if not evidence:
        errors.append("evidence_ids is empty: name the map records that make this operator fit")
    focus = [str(i) for i in to_json_array(selection.get("focus_ids"))]
    if known_ids is not None:
        errors += [
            f"id {i} is not in the map or contract" for i in evidence + focus if i not in known_ids
        ]
    return errors


def read_batch_ideas(batches: list[Any]) -> dict[str, str]:
    """'B1:I2' -> operator, for every idea in the generate results."""
    refs: dict[str, str] = {}
    for batch in batches:
        payload = to_json_object(to_json_object(batch).get("payload"))
        for idea in to_json_array(payload.get("ideas")):
            if is_json_object(idea):
                refs[f"{payload.get('batch_id')}:{idea.get('idea_id')}"] = str(
                    payload.get("operator")
                )
    return refs


def build_merge_errors(
    result: dict[str, Any],
    *,
    batches: list[Any] | None,
    known_ids: set[str] | None,
    final_round: bool,
    survivors: list[str] | None = None,
) -> list[tuple[str, str]]:
    """merge_pool: every batch idea lands once, merges carry reasons, diversity is counted."""
    payload = to_json_object(result.get("payload"))
    carried = [str(c) for c in to_json_array(payload.get("carried"))]
    pool = [e for e in to_json_array(payload.get("pool")) if is_json_object(e)]
    removed = [e for e in to_json_array(payload.get("removed")) if is_json_object(e)]
    operators = read_batch_ideas(batches) if batches is not None else None
    errors: list[tuple[str, str]] = []
    if not pool:
        errors.append(("payload.pool", "is empty"))
    seen: list[str] = []
    for index, entry in enumerate(pool):
        members = [str(m) for m in to_json_array(entry.get("members"))]
        seen += members
        errors += [
            (f"pool[{index}]", m) for m in build_pool_entry_errors(entry, members, operators)
        ]
    for index, entry in enumerate(removed):
        seen.append(str(entry.get("ref")))
        if entry.get("reason") not in REMOVE_REASONS:
            errors.append(
                (
                    f"removed[{index}]",
                    f"reason {entry.get('reason')!r} cannot remove an "
                    "idea; keep it and flag the doubt in risks",
                )
            )
        errors += [(f"removed[{index}]", m) for m in build_evidence_errors(entry, known_ids)]
        if entry.get("reason") == "same_as_survivor" and entry.get("same_as") not in carried:
            errors.append(
                (f"removed[{index}]", "same_as_survivor needs same_as, a carried pool id")
            )
    for ref in sorted({r for r in seen if seen.count(r) > 1}):
        errors.append(("payload.pool", f"{ref} appears more than once"))
    if operators is not None:
        for ref in sorted(set(operators) - set(seen)):
            errors.append(("payload.pool", f"{ref} is neither in the pool nor removed"))
        for ref in sorted(set(seen) - set(operators)):
            errors.append(("payload.pool", f"{ref} is not an idea in the batches"))
    mechanisms = [str(e.get("mechanism", "")).strip().lower() for e in pool]
    if len(set(mechanisms)) < len(mechanisms):
        errors.append(("payload.pool", "two pool entries state the same mechanism; merge them"))
    if survivors is not None and sorted(carried) != sorted(survivors):
        errors.append(("payload.carried", f"must list the survivors {sorted(survivors)}"))
    for pool_id in sorted(set(carried) & {str(e.get("pool_id")) for e in pool}):
        errors.append(("payload.carried", f"{pool_id} is carried; new entries need new pool ids"))
    return errors + build_diversity_errors(result, len(pool) + len(carried), final_round)


def build_pool_entry_errors(
    entry: dict[str, Any], members: list[str], operators: dict[str, str] | None
) -> list[str]:
    errors: list[str] = []
    if not members:
        return ["members is empty"]
    if entry.get("representative") not in members:
        errors.append("representative must be one of members")
    if len(members) > 1 and not is_filled(entry.get("merge_reason")):
        errors.append("a merged entry needs merge_reason")
    if not is_filled(entry.get("mechanism")):
        errors.append("mechanism is empty")
    if entry.get("mechanism_type") not in MECHANISM_TYPES:
        errors.append(f"mechanism_type {entry.get('mechanism_type')!r} is not in the enum")
    if operators is not None:
        expected = sorted({operators[m] for m in members if m in operators})
        if sorted(set(to_json_array(entry.get("source_operators")))) != expected:
            errors.append(f"source_operators must be {expected}")
    return errors


def build_diversity_errors(
    result: dict[str, Any], distinct: int, final_round: bool
) -> list[tuple[str, str]]:
    payload = to_json_object(result.get("payload"))
    diversity = to_json_object(payload.get("diversity"))
    required = diversity.get("required")
    errors: list[tuple[str, str]] = []
    if diversity.get("distinct_mechanisms") != distinct:
        errors.append(
            ("payload.diversity", f"distinct_mechanisms must be {distinct}, carried plus new")
        )
    if not isinstance(required, int) or required < MIN_DISTINCT_MECHANISMS:
        errors.append(("payload.diversity", f"required must be at least {MIN_DISTINCT_MECHANISMS}"))
        return errors
    met = distinct >= required
    if diversity.get("met") is not met:
        errors.append(("payload.diversity", f"met must be {str(met).lower()}"))
    more = payload.get("needs_more")
    if met and more:
        errors.append(("payload.needs_more", "must be null when diversity is met"))
    if not met and final_round:
        if more:
            errors.append(("payload.needs_more", "must be null in the final round"))
        if not to_json_array(result.get("gaps")):
            errors.append(("gaps", "say why the pool has fewer distinct mechanisms than required"))
    if not met and not final_round:
        asked = [
            o for o in to_json_array(to_json_object(more).get("operators")) if is_json_object(o)
        ]
        if not asked:
            errors.append(("payload.needs_more", "name the operators to run next"))
        for index, ask in enumerate(asked):
            if ask.get("operator") not in OPERATOR_FIELDS or not is_filled(ask.get("why")):
                errors.append((f"needs_more.operators[{index}]", "needs an operator and why"))
    return errors


def build_result_errors(
    result: dict[str, Any],
    *,
    frontier_map: Any,
    min_level: str | None,
    k: int | None,
    stage: str | None = None,
    contract: Any = None,
    batches: list[Any] | None = None,
    final_round: bool = False,
    refutations: list[Any] | None = None,
    survivors: list[str] | None = None,
) -> list[tuple[str, str]]:
    """(location, message) pairs for every broken rule."""
    if result.get("outcome") not in OUTCOMES:
        return [("outcome", f"must be one of {sorted(OUTCOMES)}")]
    if result["outcome"] == "blocked":
        reason = result.get("blocked_reason")
        return [] if is_filled(reason) else [("blocked_reason", "is empty")]
    payload = to_json_object(result.get("payload"))
    stage = stage or payload.get("stage") or "generate"
    if stage not in STAGES or payload.get("stage", stage) != stage:
        return [("payload.stage", f"must be {stage!r}, one of {list(STAGES)}")]
    if stage == "generate":
        return build_generate_errors(
            result, frontier_map=frontier_map, min_level=min_level, k=k, refutations=refutations
        )
    sources = [
        to_json_array(to_json_object(to_json_object(b).get("payload")).get("new_sources"))
        for b in batches or []
    ]
    known_ids = None
    if frontier_map is not None:
        known_ids = build_known_ids(
            [frontier_map, contract, to_refutation_records(refutations)],
            [s for b in sources for s in b],
        )
    if stage == "select_operators":
        return build_selection_errors(payload, known_ids)
    return build_merge_errors(
        result,
        batches=batches,
        known_ids=known_ids,
        final_round=final_round,
        survivors=survivors,
    )


def read_json(path: str) -> Any:
    with open(path) as handle:
        return json.load(handle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=cast(str, __doc__).splitlines()[0])
    parser.add_argument("result")
    parser.add_argument("--stage", choices=STAGES)
    parser.add_argument("--map", help="frontier-scan result.json used as the frontier map")
    parser.add_argument("--contract", help="contract.problem json, for select_operators ids")
    parser.add_argument("--min-level", choices=LEVELS)
    parser.add_argument("--k", type=int)
    parser.add_argument("--batches", nargs="*", help="merge_pool: every generate result.json")
    parser.add_argument("--final-round", action="store_true", help="merge_pool: no more rounds")
    parser.add_argument("--refutations", nargs="*", help="refill: refutation-scan results")
    parser.add_argument("--survivors", nargs="*", help="refill merge_pool: surviving pool ids")
    args = parser.parse_args(argv)
    try:
        result = read_json(args.result)
        frontier_map = read_json(args.map) if args.map else None
        contract = read_json(args.contract) if args.contract else None
        batches = [read_json(path) for path in args.batches] if args.batches else None
        refutations = [read_json(path) for path in args.refutations] if args.refutations else None
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read input: {err}"}))
        return 2
    if not is_json_object(result):
        print(json.dumps({"error": "result.json is not a JSON object"}))
        return 2
    errors = build_result_errors(
        result,
        frontier_map=frontier_map,
        min_level=args.min_level,
        k=args.k,
        stage=args.stage,
        contract=contract,
        batches=batches,
        final_round=args.final_round,
        refutations=refutations,
        survivors=args.survivors,
    )
    for location, message in errors:
        print(json.dumps({"at": location, "error": message}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
