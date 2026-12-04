"""The idea-generation validator enforces the bundle rules and the three stages of a round."""

import copy
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

VALIDATOR_PATH = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "idea-generation"
    / "scripts"
    / "validate_result.py"
)
FRONTIER_MAP: dict[str, Any] = {
    "payload": {
        "papers": [{"id": "P1"}, {"id": "P2"}, {"id": "P3"}],
        "claims": [{"id": "C1"}, {"id": "C2"}],
        "assumption_status": [{"assumption": "A1", "status": "unbroken"}],
        "openings": [{"id": "O1", "assumption": "A1"}],
    }
}


def build_idea() -> dict[str, Any]:
    return {
        "idea_id": "I1",
        "operator": "break_assumption",
        "operator_fields": {
            "assumption_id": "A1",
            "assumption_class": "hidden",
            "evidence_it_is_assumed": ["C1", "C2"],
            "what_replaces_it": "budgets set per step from attention dispersion",
            "what_becomes_possible": "memory follows the query as generation moves",
        },
        "title": "Memory budgets that follow attention during generation",
        "delta_statement": "Per-head memory budgets are re-planned at every step instead of once "
        "after reading the prompt.",
        "hypothesis": {
            "claim": "Re-planning budgets keeps tokens that later queries need",
            "prediction": "+1 LongBench point at equal memory versus the fixed-budget method",
            "falsifier": "no gain over the fixed-budget method after equal tuning",
            "mechanism_prediction": "fewer evictions of tokens attended later",
            "rival_explanations": [
                {"class": "tuning_budget", "how_to_rule_out": "equal tuning trials"},
                {"class": "extra_compute", "how_to_rule_out": "match FLOPs"},
                {"class": "seed_variance", "how_to_rule_out": "5 seeds with CIs"},
            ],
        },
        "contribution": {
            "target_level": "L3",
            "level_argument": "A new allocation mechanism that an ablation freezing it isolates.",
            "mechanism_type": "inference_or_decoding",
            "change_layer": "inference",
        },
        "nearest_neighbours": [
            {
                "id": "P1",
                "overlap": "per-head budgets",
                "difference": "fixed after prefill",
                "mechanism_match": "different",
            },
            {
                "id": "P2",
                "overlap": "eviction scores",
                "difference": "uniform budgets",
                "mechanism_match": "different",
            },
            {
                "id": "P3",
                "overlap": "layer budgets",
                "difference": "offline profile",
                "mechanism_match": "different",
            },
        ],
        "why_not_done": "Per-step attention statistics became cheap only with recent kernels (C2).",
        "cheapest_refuting_experiment": {
            "design": "one model, LongBench subset, budget 512",
            "rung": "probe",
            "baseline": "fixed-budget method tuned with the same trials",
            "est_gpu_hours": 2.0,
            "decision_rule": "kill if the gain is inside the seed CI",
        },
        "ablation_that_isolates_mechanism": "freeze the budgets after prefill",
        "resource_estimate": {"probe": {"gpu_h": 2}, "subset": {"gpu_h": 20}},
        "risks": [
            {"risk": "own assumption", "answer": "attention shifts during generation (C2)"},
            {"risk": "strongest rejection", "answer": "gain may be small; probe measures it"},
            {"risk": "trivial derivation", "answer": "no single paper gives it"},
        ],
        "grounded_in": ["A1", "O1", "C1"],
        "prior_art_check": {
            "status": "not_found_in_quick_check",
            "queries": [
                {"qid": "PA1", "kind": "mechanism", "text": "reallocate cache across heads"},
                {"qid": "PA2", "kind": "cross_field", "text": "reallocate a shared budget online"},
                {"qid": "PA3", "kind": "terminology", "text": "per-head resource allocation"},
                {"qid": "PA4", "kind": "effect", "text": "adaptive budgets improve long context"},
            ],
            "screened": 30,
            "suspects": [],
            "gaps": [],
        },
    }


def build_result(ideas: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "outcome": "complete",
        "payload": {
            "stage": "generate",
            "batch_id": "B1",
            "operator": "break_assumption",
            "ideas": ideas if ideas is not None else [build_idea()],
            "discarded": [{"summary": "tune the eviction threshold", "reason": "tuning_only"}],
            "new_sources": [],
        },
    }


@pytest.fixture(scope="module")
def validator() -> Any:
    spec = importlib.util.spec_from_file_location("idea_validator_under_test", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_errors(validator: Any, result: dict[str, Any], **options: Any) -> list[str]:
    errors = validator.build_result_errors(
        result,
        frontier_map=options.get("frontier_map", FRONTIER_MAP),
        min_level=options.get("min_level", "L3"),
        k=options.get("k", 1),
    )
    return [message for _location, message in errors]


def test_complete_bundle_passes(validator: Any) -> None:
    assert find_errors(validator, build_result()) == []


def test_delta_statement_may_not_claim_novelty_or_use_two_sentences(validator: Any) -> None:
    idea = build_idea()
    idea["delta_statement"] = "A novel budget rule. It also adapts layers."

    errors = find_errors(validator, build_result([idea]))

    assert "delta_statement uses the word 'novel'" in errors
    assert "delta_statement is more than one sentence" in errors


def test_level_below_contract_minimum_needs_a_flagged_risk_not_a_drop(validator: Any) -> None:
    idea = build_idea()
    idea["contribution"]["target_level"] = "L2"
    unflagged = find_errors(validator, build_result([idea]))
    idea["risks"].append({"risk": "level", "answer": "L2 only", "flag": "below_minimum_level"})

    assert (
        "target_level L2 is below the contract minimum L3; keep the idea and flag a risk "
        "below_minimum_level"
    ) in unflagged
    assert find_errors(validator, build_result([idea])) == []


def test_merge_without_interaction_mechanism_is_capped_at_l1(validator: Any) -> None:
    idea = build_idea()
    idea["operator"] = "merge_lines"
    idea["operator_fields"] = {
        "line_a_ids": ["P1"],
        "line_b_ids": ["P2"],
        "cross_citation_evidence": "no relation links the two families",
        "interaction_claim": "both",
    }
    result = build_result([idea])
    result["payload"]["operator"] = "merge_lines"

    errors = find_errors(validator, result, min_level=None)

    assert "target_level L3 is above the merge_lines ceiling L1" in errors


def test_ids_outside_the_map_are_rejected(validator: Any) -> None:
    idea = build_idea()
    idea["nearest_neighbours"][0]["id"] = "P99"

    assert "id P99 is not in the map or new_sources" in find_errors(validator, build_result([idea]))


def test_missing_operator_field_and_too_few_rivals_are_reported(validator: Any) -> None:
    idea = build_idea()
    del idea["operator_fields"]["what_replaces_it"]
    idea["hypothesis"]["rival_explanations"] = idea["hypothesis"]["rival_explanations"][:2]

    errors = find_errors(validator, build_result([idea]))

    assert "operator_fields.what_replaces_it is missing" in errors
    assert "fewer than 3 rival_explanations" in errors


def test_refuting_experiment_must_run_at_the_probe_rung(validator: Any) -> None:
    idea = build_idea()
    idea["cheapest_refuting_experiment"]["rung"] = "full"

    assert "cheapest_refuting_experiment.rung must be 'probe'" in find_errors(
        validator, build_result([idea])
    )


def test_duplicate_ideas_and_wrong_count_are_reported(validator: Any) -> None:
    second = copy.deepcopy(build_idea())
    second["idea_id"] = "I2"

    errors = find_errors(validator, build_result([build_idea(), second]), k=3)

    assert "two ideas share the same delta statement" in errors
    assert "has 2 ideas, expected 3" in errors


def test_command_line_exits_one_on_errors_and_two_on_bad_input(
    validator: Any, tmp_path: Path
) -> None:
    broken = tmp_path / "result.json"
    broken.write_text('{"outcome": "complete", "payload": {"operator": "guess"}}')
    unreadable = tmp_path / "missing.json"

    assert validator.main([str(broken)]) == 1
    assert validator.main([str(unreadable)]) == 2


def test_bundle_without_a_prior_art_check_is_rejected(validator: Any) -> None:
    idea = build_idea()
    del idea["prior_art_check"]

    assert "prior_art_check is missing" in find_errors(validator, build_result([idea]))


def test_prior_art_check_needs_all_four_query_kinds(validator: Any) -> None:
    idea = build_idea()
    del idea["prior_art_check"]["queries"][1]

    assert (
        "prior_art_check needs one mechanism, one cross_field, one terminology and one effect query"
        in find_errors(validator, build_result([idea]))
    )


def test_incomplete_check_may_stop_before_all_queries(validator: Any) -> None:
    idea = build_idea()
    idea["prior_art_check"]["status"] = "incomplete"
    idea["prior_art_check"]["queries"] = idea["prior_art_check"]["queries"][:1]

    assert find_errors(validator, build_result([idea])) == []


def test_suspect_needs_status_quote_and_a_resolved_id(validator: Any) -> None:
    idea = build_idea()
    idea["prior_art_check"]["suspects"] = [{"id": "W9", "matches": ["mechanism"], "quote": ""}]

    errors = find_errors(validator, build_result([idea]))

    assert "status is suspected_duplicate if and only if there are suspects" in errors
    assert "suspect W9 has no quote" in errors
    assert "suspect W9 is not in the map or new_sources" in errors


def test_suspect_resolved_in_new_sources_passes(validator: Any) -> None:
    idea = build_idea()
    idea["prior_art_check"]["status"] = "suspected_duplicate"
    idea["prior_art_check"]["suspects"] = [
        {"id": "W9", "matches": ["mechanism"], "quote": "budgets move per step", "why_unsure": "x"}
    ]
    idea["contribution"]["new_component"] = {
        "description": "a per-step dispersion signal that sets the budget",
        "absent_from": ["W9"],
    }
    result = build_result([idea])
    result["payload"]["new_sources"] = [{"openalex_id": "W9", "title": "Moving budgets"}]

    assert find_errors(validator, result) == []


def test_l3_over_a_neighbour_with_the_same_mechanism_needs_a_new_component(
    validator: Any,
) -> None:
    idea = build_idea()
    idea["nearest_neighbours"][0]["mechanism_match"] = "other_setting"

    assert (
        "target_level L3 over a covered mechanism (P1) needs contribution.new_component naming "
        "the part they lack; otherwise target L2"
    ) in find_errors(validator, build_result([idea]))


def test_lowering_a_covered_mechanism_to_l2_needs_no_new_component(validator: Any) -> None:
    idea = build_idea()
    idea["nearest_neighbours"][0]["mechanism_match"] = "same"
    idea["contribution"]["target_level"] = "L2"
    idea["risks"].append(
        {"risk": "below the bar", "answer": "transfer only", "flag": "below_minimum_level"}
    )

    assert find_errors(validator, build_result([idea])) == []


def test_new_component_must_be_absent_from_every_covering_paper(validator: Any) -> None:
    idea = build_idea()
    idea["nearest_neighbours"][0]["mechanism_match"] = "other_setting"
    idea["prior_art_check"]["status"] = "suspected_duplicate"
    idea["prior_art_check"]["suspects"] = [
        {"id": "P2", "matches": ["mechanism", "effect"], "quote": "per step", "why_unsure": "x"}
    ]
    idea["contribution"]["new_component"] = {
        "description": "dispersion signal",
        "absent_from": ["P1"],
    }

    assert "new_component.absent_from must list every covering paper: P2" in find_errors(
        validator, build_result([idea])
    )


def test_neighbour_must_say_whether_it_shares_the_mechanism(validator: Any) -> None:
    idea = build_idea()
    del idea["nearest_neighbours"][2]["mechanism_match"]

    assert "neighbour P3 mechanism_match must be same, other_setting or different" in find_errors(
        validator, build_result([idea])
    )


def test_prior_art_discard_names_a_resolved_paper_and_quote(validator: Any) -> None:
    result = build_result()
    result["payload"]["discarded"] = [{"summary": "per-step budgets", "reason": "prior_art"}]

    errors = find_errors(validator, result)

    assert "prior_art discard needs paper_id" in errors
    assert "prior_art discard needs quote" in errors


def test_trivial_derivation_is_not_a_discard_reason(validator: Any) -> None:
    result = build_result()
    result["payload"]["discarded"] = [{"summary": "obvious", "reason": "trivial_derivation"}]

    assert (
        "reason 'trivial_derivation' is not a discard reason; keep the idea and flag the doubt "
        "in risks"
    ) in find_errors(validator, result)


def test_duplicate_mechanism_needs_a_resolved_paper_and_quote(validator: Any) -> None:
    result = build_result()
    result["payload"]["discarded"] = [
        {"summary": "per-head budgets", "reason": "duplicate_mechanism", "paper_id": "P99"}
    ]

    errors = find_errors(validator, result)

    assert "duplicate_mechanism discard needs quote" in errors
    assert "paper_id P99 is not in the map or new_sources" in errors


def test_duplicate_mechanism_with_a_map_paper_and_quote_passes(validator: Any) -> None:
    result = build_result()
    result["payload"]["discarded"] = [
        {
            "summary": "per-head budgets",
            "reason": "duplicate_mechanism",
            "paper_id": "P1",
            "quote": "budgets differ per head",
        }
    ]

    assert find_errors(validator, result) == []


def test_same_as_candidate_names_the_kept_candidate(validator: Any) -> None:
    result = build_result()
    result["payload"]["discarded"] = [{"summary": "again", "reason": "same_as_candidate"}]

    assert "same_as_candidate needs same_as" in find_errors(validator, result)


NEW_OPERATOR_FIELDS: dict[str, dict[str, Any]] = {
    "unify_abstract": {
        "family_ids": ["F1", "F2"],
        "shared_structure": "each chooses which past state to keep under one memory budget",
        "general_form": "one bit-allocation problem over tokens, heads and precision",
        "instances": {"F1": "zero or full bits per token", "F2": "fixed low bits for every token"},
        "new_instance": "bits per token set by predicted future attention",
        "testable_prediction": "the mixed setting beats both families at every budget",
    },
    "oracle_gap": {
        "oracle_definition": "keep exactly the tokens the future queries will attend to",
        "gap_evidence_ids": ["C1"],
        "gap_estimate": "4 LongBench points between the oracle and the best method at 10%",
        "approximation": "predict future attention from the last window of queries",
        "what_is_lost": "tokens needed only by far-future queries",
    },
    "extreme_regime": {
        "quantity": "memory kept for past tokens",
        "usual_range": "10% to 50% of the full cache",
        "usual_range_evidence_ids": ["C2"],
        "extreme_value": "under 1% at million-token contexts on one device",
        "what_breaks": "A1 and A2: per-token selection costs more than it saves",
        "what_emerges": "selection at the level of segments becomes the decision",
    },
}


@pytest.mark.parametrize("operator", sorted(NEW_OPERATOR_FIELDS))
def test_new_operators_pass_with_their_fields(validator: Any, operator: str) -> None:
    idea = build_idea()
    idea["operator"] = operator
    idea["operator_fields"] = NEW_OPERATOR_FIELDS[operator]
    result = build_result([idea])
    result["payload"]["operator"] = operator

    assert find_errors(validator, result) == []


def test_oracle_gap_is_capped_at_l3_and_unify_needs_two_families(validator: Any) -> None:
    oracle = build_idea()
    oracle["operator"] = "oracle_gap"
    oracle["operator_fields"] = NEW_OPERATOR_FIELDS["oracle_gap"]
    oracle["contribution"]["target_level"] = "L4"
    oracle_result = build_result([oracle])
    oracle_result["payload"]["operator"] = "oracle_gap"
    unify = build_idea()
    unify["operator"] = "unify_abstract"
    unify["operator_fields"] = {**NEW_OPERATOR_FIELDS["unify_abstract"], "family_ids": ["F1"]}
    unify_result = build_result([unify])
    unify_result["payload"]["operator"] = "unify_abstract"

    assert "target_level L4 is above the oracle_gap ceiling L3" in find_errors(
        validator, oracle_result
    )
    assert "family_ids needs at least 2 families to unify" in find_errors(validator, unify_result)


def test_a_revival_names_the_blocker_and_a_lens_names_its_observation(validator: Any) -> None:
    revival = build_idea()
    revival["operator"] = "transfer_mechanism"
    revival["operator_fields"] = {
        "transfer_kind": "across_time",
        "bottleneck": "state that grows without bound",
        "bottleneck_evidence": ["C1"],
        "source_field": "recurrent memory networks",
        "source_paper_ids": ["P1"],
        "structural_mapping": "memory slot -> cached token",
        "why_non_obvious": "the lines stopped citing each other",
    }
    revival["contribution"]["target_level"] = "L3"
    revival_result = build_result([revival])
    revival_result["payload"]["operator"] = "transfer_mechanism"
    lens = build_idea()
    lens["operator"] = "diagnostic_lens"
    lens["operator_fields"] = {
        "observation_kind": "surprise",
        "failure_claim_ids": ["C1"],
        "failure_pattern": "the first token collects most attention",
        "causal_hypothesis": "softmax needs somewhere to put unused attention",
    }
    lens_result = build_result([lens])
    lens_result["payload"]["operator"] = "diagnostic_lens"

    revival_errors = find_errors(validator, revival_result)

    assert "operator_fields.blocker is missing (an across_time transfer needs it)" in revival_errors
    assert "observation_kind must be failure or anomaly" in find_errors(validator, lens_result)


def test_generate_needs_a_batch_id_and_valid_risk_flags_and_reserve(validator: Any) -> None:
    result = build_result()
    result["payload"]["batch_id"] = "first"
    result["payload"]["ideas"][0]["risks"][0]["flag"] = "boring"
    result["payload"]["reserve"] = [{"summary": "keep sinks", "grounded_in": ["O1"]}]

    errors = find_errors(validator, result)

    assert "must be the params.batch_id, such as B1" in errors
    assert "risk flag 'boring' is not in the enum" in errors
    assert "mechanism_type None is not in the enum" in errors


@pytest.mark.parametrize(
    "reason", ["below_bar_zone", "below_minimum_level", "packaging", "unclear", "looks_obvious"]
)
def test_judgements_of_value_cannot_drop_a_candidate(validator: Any, reason: str) -> None:
    result = build_result()
    result["payload"]["discarded"] = [{"summary": "s", "reason": reason, "grounded_in": ["O1"]}]

    assert (
        f"reason {reason!r} is not a discard reason; keep the idea and flag the doubt in risks"
    ) in find_errors(validator, result)


def test_flagged_doubts_stay_on_a_valid_bundle(validator: Any) -> None:
    idea = build_idea()
    idea["risks"] = [
        {
            "risk": "zone",
            "answer": "below the bar",
            "flag": "below_bar_zone",
            "evidence_ids": ["O1"],
        },
        {
            "risk": "derivation",
            "answer": "close to P1",
            "flag": "looks_obvious",
            "evidence_ids": ["P1"],
        },
        {"risk": "modules", "answer": "two parts", "flag": "packaging"},
    ]

    assert find_errors(validator, build_result([idea])) == []


def test_stage_must_match_the_payload(validator: Any) -> None:
    errors = validator.build_result_errors(
        build_result(), frontier_map=FRONTIER_MAP, min_level="L3", k=1, stage="merge_pool"
    )

    assert errors == [
        (
            "payload.stage",
            "must be 'merge_pool', one of ['select_operators', 'generate', 'merge_pool']",
        )
    ]


ALL_OPERATORS = sorted(NEW_OPERATOR_FIELDS) + [
    "break_assumption",
    "contradiction_lens",
    "diagnostic_lens",
    "invert_formulation",
    "merge_lines",
    "transfer_mechanism",
]


def build_selection(chosen: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    """A select_operators result: (operator, role) pairs selected, the rest explained."""
    chosen = chosen or [
        ("break_assumption", "fit"),
        ("oracle_gap", "fit"),
        ("diagnostic_lens", "fit"),
        ("extreme_regime", "exploration"),
    ]
    names = {name for name, _role in chosen}
    return {
        "outcome": "complete",
        "payload": {
            "stage": "select_operators",
            "round": 1,
            "selected": [
                {
                    "operator": name,
                    "role": role,
                    "reason": "A1 is unbroken and relied on by P1 and P2",
                    "evidence_ids": ["A1", "C1"],
                    "focus_ids": ["O1"],
                    "k": 3,
                }
                for name, role in chosen
            ],
            "not_selected": [
                {"operator": name, "reason": "no material in the map"}
                for name in ALL_OPERATORS
                if name not in names
            ],
        },
    }


def find_stage_errors(validator: Any, result: dict[str, Any], **options: Any) -> list[str]:
    errors = validator.build_result_errors(
        result,
        frontier_map=FRONTIER_MAP,
        min_level="L3",
        k=None,
        contract=options.get("contract"),
        batches=options.get("batches"),
        final_round=options.get("final_round", False),
        refutations=options.get("refutations"),
        survivors=options.get("survivors"),
    )
    return [message for _location, message in errors]


def test_reasoned_selection_of_four_operators_passes(validator: Any) -> None:
    assert find_stage_errors(validator, build_selection()) == []


def test_selection_size_depends_on_the_round(validator: Any) -> None:
    two = build_selection([("break_assumption", "fit"), ("oracle_gap", "fit")])
    later = build_selection([("merge_lines", "fit")])
    later["payload"]["round"] = 2
    six = build_selection([(name, "fit") for name in ALL_OPERATORS[:6]])

    assert "has 2 operators, expected 3 to 5" in find_stage_errors(validator, two)
    assert find_stage_errors(validator, later) == []
    assert "has 6 operators, expected 3 to 5" in find_stage_errors(validator, six)


def test_selection_allows_one_exploration_and_needs_a_fit(validator: Any) -> None:
    explorers = build_selection(
        [("break_assumption", "fit"), ("oracle_gap", "exploration"), ("merge_lines", "exploration")]
    )
    no_fit = build_selection([(name, "exploration") for name in ALL_OPERATORS[:3]])

    assert "at most one operator may have role exploration" in find_stage_errors(
        validator, explorers
    )
    assert "at least one operator needs role fit" in find_stage_errors(validator, no_fit)


def test_every_operator_is_selected_or_explained_once(validator: Any) -> None:
    result = build_selection()
    payload = result["payload"]
    payload["not_selected"] = [s for s in payload["not_selected"] if s["operator"] != "merge_lines"]
    payload["not_selected"].append({"operator": "oracle_gap", "reason": "crowded out"})
    payload["selected"].append(dict(payload["selected"][0]))

    errors = find_stage_errors(validator, result)

    assert "give a reason for merge_lines" in errors
    assert "oracle_gap is both selected and not selected" in errors
    assert "an operator is selected twice in one round" in errors


def test_selection_names_its_evidence_in_the_map_or_contract(validator: Any) -> None:
    result = build_selection()
    first = result["payload"]["selected"][0]
    first.update({"evidence_ids": [], "k": 5, "role": "random", "reason": ""})
    result["payload"]["selected"][1]["evidence_ids"] = ["H7"]
    contract = {"hidden_assumptions": [{"id": "H7"}]}

    errors = find_stage_errors(validator, result)

    assert "evidence_ids is empty: name the map records that make this operator fit" in errors
    assert "k must be 2 or 3" in errors
    assert "role must be fit or exploration" in errors
    assert "reason is empty" in errors
    assert "id H7 is not in the map or contract" in errors
    assert "id H7 is not in the map or contract" not in find_stage_errors(
        validator, result, contract=contract
    )


def build_batch(batch_id: str, operator: str, idea_ids: list[str]) -> dict[str, Any]:
    return {
        "outcome": "complete",
        "payload": {
            "stage": "generate",
            "batch_id": batch_id,
            "operator": operator,
            "ideas": [{"idea_id": i} for i in idea_ids],
            "new_sources": [{"id": "W9", "openalex_id": "W9"}],
        },
    }


BATCHES = [
    build_batch("B1", "break_assumption", ["I1", "I2", "I3"]),
    build_batch("B2", "oracle_gap", ["I1", "I2"]),
    build_batch("B3", "diagnostic_lens", ["I1", "I2"]),
]


def build_pool_entry(pool_id: str, members: list[str], operators: list[str]) -> dict[str, Any]:
    return {
        "pool_id": pool_id,
        "representative": members[0],
        "members": members,
        "source_operators": operators,
        "mechanism_type": "inference_or_decoding",
        "mechanism": f"mechanism of {pool_id}",
        "merge_reason": "both keep the tokens future queries need" if len(members) > 1 else "",
    }


def build_merge(**changes: Any) -> dict[str, Any]:
    """Seven batch ideas: one cross-operator merge, one evidence-backed removal, five entries."""
    payload: dict[str, Any] = {
        "stage": "merge_pool",
        "round": 1,
        "batches_read": ["B1", "B2", "B3"],
        "pool": [
            build_pool_entry("N1", ["B1:I1", "B2:I1"], ["break_assumption", "oracle_gap"]),
            build_pool_entry("N2", ["B1:I2"], ["break_assumption"]),
            build_pool_entry("N3", ["B1:I3"], ["break_assumption"]),
            build_pool_entry("N4", ["B2:I2"], ["oracle_gap"]),
            build_pool_entry("N5", ["B3:I1"], ["diagnostic_lens"]),
        ],
        "removed": [
            {"ref": "B3:I2", "reason": "duplicate_mechanism", "paper_id": "W9", "quote": "q"}
        ],
        "diversity": {"distinct_mechanisms": 5, "required": 5, "met": True},
        "needs_more": None,
    }
    payload.update(changes)
    return {"outcome": "complete", "payload": payload, "gaps": []}


def test_merge_that_accounts_for_every_idea_passes(validator: Any) -> None:
    assert find_stage_errors(validator, build_merge(), batches=BATCHES) == []


def test_merge_never_drops_an_idea_silently_or_counts_it_twice(validator: Any) -> None:
    merge = build_merge()
    merge["payload"]["removed"] = []
    merge["payload"]["pool"][1]["members"].append("B1:I1")
    merge["payload"]["pool"][2]["members"] = ["B7:I1"]
    merge["payload"]["pool"][2]["representative"] = "B7:I1"

    errors = find_stage_errors(validator, merge, batches=BATCHES)

    assert "B3:I2 is neither in the pool nor removed" in errors
    assert "B1:I3 is neither in the pool nor removed" in errors
    assert "B1:I1 appears more than once" in errors
    assert "B7:I1 is not an idea in the batches" in errors


def test_merged_entry_records_its_operators_and_reason(validator: Any) -> None:
    merge = build_merge()
    first = merge["payload"]["pool"][0]
    first.update({"source_operators": ["break_assumption"], "merge_reason": ""})
    merge["payload"]["pool"][1]["representative"] = "B2:I2"
    merge["payload"]["pool"][2]["mechanism"] = "mechanism of n1"

    errors = find_stage_errors(validator, merge, batches=BATCHES)

    assert "source_operators must be ['break_assumption', 'oracle_gap']" in errors
    assert "a merged entry needs merge_reason" in errors
    assert "representative must be one of members" in errors
    assert "two pool entries state the same mechanism; merge them" in errors


def test_merge_removes_only_with_evidence_banlist_or_tuning(validator: Any) -> None:
    merge = build_merge()
    merge["payload"]["removed"] = [{"ref": "B3:I2", "reason": "below_bar_zone"}]
    unquoted = build_merge()
    unquoted["payload"]["removed"] = [{"ref": "B3:I2", "reason": "prior_art", "paper_id": "W9"}]

    assert (
        "reason 'below_bar_zone' cannot remove an idea; keep it and flag the doubt in risks"
    ) in find_stage_errors(validator, merge, batches=BATCHES)
    assert "prior_art discard needs quote" in find_stage_errors(
        validator, unquoted, batches=BATCHES
    )


def test_diversity_counts_the_pool_and_cannot_be_lowered(validator: Any) -> None:
    wrong = build_merge(diversity={"distinct_mechanisms": 7, "required": 5, "met": True})
    lowered = build_merge(diversity={"distinct_mechanisms": 5, "required": 3, "met": True})

    assert "distinct_mechanisms must be 5, carried plus new" in find_stage_errors(
        validator, wrong, batches=BATCHES
    )
    assert "required must be at least 5" in find_stage_errors(validator, lowered, batches=BATCHES)


def build_short_merge(**changes: Any) -> dict[str, Any]:
    """Four entries after merging B1:I1 with B2:I1 and B1:I2 with B3:I1."""
    merge = build_merge(
        pool=[
            build_pool_entry("N1", ["B1:I1", "B2:I1"], ["break_assumption", "oracle_gap"]),
            build_pool_entry("N2", ["B1:I2", "B3:I1"], ["break_assumption", "diagnostic_lens"]),
            build_pool_entry("N3", ["B1:I3"], ["break_assumption"]),
            build_pool_entry("N4", ["B2:I2"], ["oracle_gap"]),
        ],
        diversity={"distinct_mechanisms": 4, "required": 5, "met": False},
    )
    merge["payload"].update(changes)
    return merge


def test_short_pool_asks_for_more_operators_before_the_final_round(validator: Any) -> None:
    silent = build_short_merge()
    asked = build_short_merge(
        needs_more={
            "reason": "two operators reached the same moves",
            "operators": [{"operator": "invert_formulation", "focus_ids": ["O1"], "why": "F1"}],
        }
    )
    claimed = build_short_merge(diversity={"distinct_mechanisms": 4, "required": 5, "met": True})

    assert "name the operators to run next" in find_stage_errors(validator, silent, batches=BATCHES)
    assert find_stage_errors(validator, asked, batches=BATCHES) == []
    assert "met must be false" in find_stage_errors(validator, claimed, batches=BATCHES)


def test_final_round_short_pool_explains_itself_in_gaps(validator: Any) -> None:
    short = build_short_merge()
    explained = build_short_merge()
    explained["gaps"] = [{"what": "the map has one family and no failure claims"}]

    assert "say why the pool has fewer distinct mechanisms than required" in find_stage_errors(
        validator, short, batches=BATCHES, final_round=True
    )
    assert find_stage_errors(validator, explained, batches=BATCHES, final_round=True) == []


def test_met_pool_must_not_ask_for_more(validator: Any) -> None:
    merge = build_merge(needs_more={"reason": "r", "operators": []})

    assert "must be null when diversity is met" in find_stage_errors(
        validator, merge, batches=BATCHES
    )


def test_command_line_checks_a_merge_against_its_batches(validator: Any, tmp_path: Path) -> None:
    paths: list[str] = []
    for batch in BATCHES:
        path = tmp_path / f"{batch['payload']['batch_id']}.json"
        path.write_text(json.dumps(batch))
        paths.append(str(path))
    merge_path = tmp_path / "merge.json"
    merge_path.write_text(json.dumps(build_merge()))
    short_path = tmp_path / "short.json"
    short_path.write_text(json.dumps(build_merge(removed=[])))

    assert validator.main([str(merge_path), "--stage", "merge_pool", "--batches", *paths]) == 0
    assert validator.main([str(short_path), "--batches", *paths]) == 1


REFUTATION: dict[str, Any] = {
    "pool_id": "N2",
    "outcome": "complete",
    "payload": {
        "verdict": "REFUTED",
        "refuting_paper": "P1",
        "refuting_quote": "we recall evicted tokens by semantic clusters",
        "candidates": [{"id": "P1", "openalex_id": "W4414197699"}],
    },
}


def build_revision(**changes: Any) -> dict[str, Any]:
    revision = {
        "pool_id": "N2",
        "refuting_paper": "W4414197699",
        "what_changes": "replaces cluster-level recall (covered) with recompute from ids (open)",
    }
    return {**revision, **changes}


def find_generate_errors(validator: Any, idea: dict[str, Any], **options: Any) -> list[str]:
    errors = validator.build_result_errors(
        build_result([idea]),
        frontier_map=FRONTIER_MAP,
        min_level="L3",
        k=1,
        refutations=options.get("refutations", [REFUTATION]),
    )
    return [message for _location, message in errors]


def test_revision_of_a_refuted_entry_passes(validator: Any) -> None:
    idea = build_idea()
    idea["revises"] = build_revision()

    assert find_generate_errors(validator, idea) == []


def test_revision_must_name_a_refuted_entry_and_what_changes(validator: Any) -> None:
    idea = build_idea()
    idea["revises"] = build_revision(pool_id="N4", what_changes="")

    errors = find_generate_errors(validator, idea)

    assert "revises.pool_id 'N4' is not a refuted entry" in errors
    assert "revises.what_changes is empty" in errors


def test_refuting_paper_from_feedback_backs_a_duplicate_discard(validator: Any) -> None:
    result = build_result()
    result["payload"]["discarded"] = [
        {
            "summary": "recall evicted tokens by cluster",
            "reason": "duplicate_mechanism",
            "paper_id": "W4414197699",
            "quote": "we recall evicted tokens by semantic clusters",
            "grounded_in": ["O1"],
        }
    ]

    def find(refutations: list[Any] | None) -> list[str]:
        errors = validator.build_result_errors(
            result, frontier_map=FRONTIER_MAP, min_level="L3", k=1, refutations=refutations
        )
        return [message for _location, message in errors]

    assert find([REFUTATION]) == []
    assert "paper_id W4414197699 is not in the map or new_sources" in find(None)


def build_refill_merge(**changes: Any) -> dict[str, Any]:
    """Refill round: N1 and N3 survived; the new batches add three entries, one repeats N1."""
    merge = build_merge(
        round=2,
        carried=["N1", "N3"],
        pool=[
            build_pool_entry("N6", ["B1:I1", "B2:I1"], ["break_assumption", "oracle_gap"]),
            build_pool_entry("N7", ["B1:I2", "B1:I3"], ["break_assumption"]),
            build_pool_entry("N8", ["B2:I2", "B3:I1"], ["oracle_gap", "diagnostic_lens"]),
        ],
        removed=[{"ref": "B3:I2", "reason": "same_as_survivor", "same_as": "N1"}],
        diversity={"distinct_mechanisms": 5, "required": 5, "met": True},
    )
    merge["payload"]["pool"][1]["merge_reason"] = "same move"
    merge["payload"].update(changes)
    return merge


def test_refill_merge_counts_survivors_toward_diversity(validator: Any) -> None:
    errors = find_stage_errors(
        validator, build_refill_merge(), batches=BATCHES, survivors=["N1", "N3"]
    )

    assert errors == []


def test_refill_merge_must_carry_exactly_the_survivors(validator: Any) -> None:
    dropped = build_refill_merge(carried=["N1"])
    reused = build_refill_merge()
    reused["payload"]["pool"][0]["pool_id"] = "N3"

    dropped_errors = find_stage_errors(validator, dropped, batches=BATCHES, survivors=["N1", "N3"])

    assert "must list the survivors ['N1', 'N3']" in dropped_errors
    assert "distinct_mechanisms must be 4, carried plus new" in dropped_errors
    assert "N3 is carried; new entries need new pool ids" in find_stage_errors(
        validator, reused, batches=BATCHES, survivors=["N1", "N3"]
    )


def test_same_as_survivor_names_a_carried_entry(validator: Any) -> None:
    merge = build_refill_merge()
    merge["payload"]["removed"][0]["same_as"] = "N2"

    assert "same_as_survivor needs same_as, a carried pool id" in find_stage_errors(
        validator, merge, batches=BATCHES, survivors=["N1", "N3"]
    )


def test_command_line_checks_a_refill_with_survivors_and_feedback(
    validator: Any, tmp_path: Path
) -> None:
    batch_paths: list[str] = []
    for batch in BATCHES:
        path = tmp_path / f"{batch['payload']['batch_id']}.json"
        path.write_text(json.dumps(batch))
        batch_paths.append(str(path))
    merge_path = tmp_path / "merge.json"
    merge_path.write_text(json.dumps(build_refill_merge()))
    feedback = tmp_path / "refutation.json"
    feedback.write_text(json.dumps(REFUTATION))
    command = [str(merge_path), "--batches", *batch_paths, "--refutations", str(feedback)]

    assert validator.main([*command, "--survivors", "N1", "N3"]) == 0
    assert validator.main([*command, "--survivors", "N1"]) == 1


def test_flags_are_unique_and_doubts_about_existing_work_name_evidence(validator: Any) -> None:
    idea = build_idea()
    idea["risks"] = [
        {"risk": "derivation", "answer": "close to P1", "flag": "looks_obvious"},
        {
            "risk": "derivation again",
            "answer": "P2",
            "flag": "looks_obvious",
            "evidence_ids": ["P2"],
        },
        {"risk": "similar", "answer": "feels close", "flag": "similar_work"},
    ]

    errors = find_errors(validator, build_result([idea]))

    assert "risk flag 'looks_obvious' needs evidence_ids" in errors
    assert "risk flag 'similar_work' needs evidence_ids" in errors
    assert "risk flag 'looks_obvious' appears more than once" in errors
