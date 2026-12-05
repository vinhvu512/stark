"""experiment-design's validator: claims, base, comparisons, splits, ablations, protocol, cost."""

import copy
import importlib.util
from pathlib import Path
from typing import Any

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[3]
    / "worker-kit"
    / "skills"
    / "experiment-design"
    / "scripts"
    / "validate_result.py"
)


@pytest.fixture(scope="module")
def validator() -> Any:
    spec = importlib.util.spec_from_file_location("experiment_design_validator", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONTRACT = {
    "benchmark_scope": [{"name": "CountBench"}, {"name": "UNICBench (image part)"}],
    "preregistration": {
        "primary_metric": "hardest-bin MAE",
        "direction": "lower",
        "seed_budget": 3,
    },
}
FRONTIER_MAP = {
    "payload": {
        "papers": [{"id": p} for p in ("P11", "P45", "P2", "P10", "P30")],
        "result_rows": [
            {"paper": "P10", "benchmark": "CountBench"},
            {"paper": "P11", "benchmark": "CountBench"},
            {"paper": "P30", "benchmark": "CountBench"},
        ],
        "method_families": [
            {"id": "F1", "members": ["P11", "P45", "P10"]},
            {"id": "F2", "members": ["P30", "P2"]},
        ],
    }
}


def build_entry(paper_id: str, roles: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "paper_id": paper_id,
        "roles": roles,
        "benchmarks": ["CountBench"],
        "run_mode": "rerun",
        "why": "a reviewer expects it",
        "published": {"quote": "reaches 88.5 accuracy", "locator": "Table 2", "setting": "7B"},
        "code": {"repo_url": "https://github.com/a/b", "stars": 10, "official": True},
        "execution_status": "planned",
        **extra,
    }


def build_ablation(ablation_id: str, kind: str, description: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": ablation_id,
        "kind": kind,
        "claim_id": "C1",
        "mechanism_target": "initial",
        "intervention": {"type": "disable", "description": description},
        "validity_check": {"kind": "structural", "criterion": "the config shows it off"},
        "expected_observation": "the gain disappears",
        "interpretation_rule": "supports C1 if MAE rises by half the gain",
        "status": "planned",
        **extra,
    }


ASSESSMENT = {
    "mechanism_compatibility": {"level": "same_module", "evidence": "attn.py holds the keys"},
    "delta_feasibility": {"insertion_points": ["attn.py:keys"], "evidence": "one function"},
    "reproducibility": {"evidence": "eval script and weights; Table 2 command in README"},
    "code_quality": {"evidence": "config separate from code"},
    "license": {"name": "MIT", "permits_use": True, "evidence": "LICENSE file"},
}
BASE = {
    "mode": "build_on",
    "paper_id": "P45",
    "code": {"repo_url": "https://github.com/a/p45", "commit": "abc", "license": "MIT"},
    "assessment": ASSESSMENT,
    "candidates_considered": [{"paper_id": "P2", "rejected_because": "other module"}],
    "fallback_order": ["P2"],
}
GAP = {
    "benchmark": "CountBench",
    "metric": "MAE",
    "base_published": 1.4,
    "strongest_published": 1.1,
    "expected_gain": "0.25 MAE",
    "assessment": "material",
    "rationale": "the gap exceeds the expected gain",
}
TRANSFER = {
    "status": "required",
    "target": "P11",
    "compatibility": {"level": "compatible", "evidence": "P11 has the same key projection"},
    "feasibility": {"gpu_hours": 6, "fits": True},
}
DECISIONS = [
    {"question_id": f"Q-{f}", "field": f, "answer": "agent", "source": "agent"}
    for f in ("benchmarks", "datasets", "development_base", "comparison_set")
]
DESIGN: dict[str, Any] = {
    "decisions": DECISIONS,
    "claims": [
        {
            "id": "C1",
            "kind": "primary",
            "statement": "The null-key offset lowers hardest-bin MAE",
            "mechanism": "instance attention share",
            "evidence_needed": "beats the strongest baseline by 0.25 MAE on CountBench",
            "origin": "initial",
            "status": "confirmatory",
        }
    ],
    "version": 1,
    "anti_claim": {"statement": "gain comes from more inference compute", "ruled_out_by": "A2"},
    "development_base": BASE,
    "comparison_set": [
        build_entry("P11", ["strongest"]),
        build_entry("P45", ["development_base", "closest"]),
        build_entry("P30", ["alternative"]),
    ],
    "sota_gap": [GAP],
    "transfer_test": TRANSFER,
    "datasets": [
        {
            "benchmark": "CountBench",
            "selection_split": "held-in 20% of train",
            "report_split": "test",
            "holdout": "deferred: L2 needs no holdout",
            "source": "arxiv:2302.12066",
            "report_independence": "public_test_only",
        }
    ],
    "ablations": [
        build_ablation("A1", "mechanism", "remove the offset"),
        build_ablation("A2", "generic_control", "match inference compute"),
    ],
    "protocol": {
        "primary_metric": "Hardest-bin MAE",
        "direction": "lower",
        "seeds": 3,
        "minimum_effect": "0.25 MAE",
        "reproduction_tolerance": "within the published spread, else 2% relative",
        "compute_matching": "same tokens and image resolution",
        "tuning": {"equal_budget": True, "trials": 20},
        "decision_rules": [{"claim": "C1", "supports": "...", "refutes": "..."}],
        "ablation_tuning": "inherit_winner",
        "reproduction_check": ["official_checkpoint", "sanity_only"],
    },
    "cost": {"runs": [{"arm": "method"}], "gpu_hours_total": 40, "fits": True},
}


def find_errors(validator: Any, payload: dict[str, Any]) -> list[str]:
    result = {"outcome": "complete", "summary": "s", "payload": payload}
    errors = validator.build_result_errors(result, contract=CONTRACT, frontier_map=FRONTIER_MAP)
    return [message for _at, message in errors]


def changed(**fields: Any) -> dict[str, Any]:
    design = copy.deepcopy(DESIGN)
    design.update(fields)
    return design


def test_a_complete_design_passes(validator: Any) -> None:
    assert find_errors(validator, DESIGN) == []


def test_one_split_for_selection_and_report_fails(validator: Any) -> None:
    datasets = [{**DESIGN["datasets"][0], "selection_split": "Test", "report_split": "test"}]

    errors = find_errors(validator, changed(datasets=datasets))

    assert "dataset CountBench: one split serves both selection and the report" in errors


def test_a_benchmark_outside_the_contract_fails(validator: Any) -> None:
    datasets = [{**DESIGN["datasets"][0], "benchmark": "ImageNet"}]

    errors = find_errors(validator, changed(datasets=datasets))

    assert "dataset ImageNet: not in the contract's benchmark_scope" in errors


def test_a_mechanism_ablation_is_required_and_cannot_be_optional(validator: Any) -> None:
    ablations = [
        build_ablation("A1", "mechanism", "x", optional=True),
        build_ablation("A2", "generic_control", "y", claim_id="C9"),
    ]

    errors = find_errors(validator, changed(ablations=ablations))

    assert "ablations: no required mechanism ablation" in errors
    assert "ablation A2: claim_id names no claim" in errors


def test_an_ablation_declares_its_target_intervention_and_validity(validator: Any) -> None:
    vague = build_ablation(
        "A1",
        "mechanism",
        "",
        mechanism_target="G7",
        validity_check={"kind": "mechanism_shift", "criterion": "share moves"},
        interpretation_rule="",
    )

    errors = find_errors(validator, changed(ablations=[vague, DESIGN["ablations"][1]]))

    assert errors == [
        "ablation A1: mechanism_target names no group (or 'initial')",
        "ablation A1: intervention.description is empty",
        "ablation A1: mechanism_shift needs direction and threshold",
        "ablation A1: interpretation_rule is empty",
    ]


def test_protocol_keeps_the_contract_metric_seeds_and_equal_tuning(validator: Any) -> None:
    protocol = {
        **DESIGN["protocol"],
        "direction": "higher",
        "seeds": 1,
        "tuning": {"equal_budget": False},
    }

    errors = find_errors(validator, changed(protocol=protocol))

    assert "protocol.direction differs from the contract's" in errors
    assert "protocol.seeds 1 is below the contract's seed budget 3" in errors
    assert "protocol.tuning.equal_budget must be true" in errors


def test_too_many_primary_claims_and_no_anti_claim_fail(validator: Any) -> None:
    claim = DESIGN["claims"][0]
    claims = [{**claim, "id": f"C{n}"} for n in range(1, 4)]

    errors = find_errors(validator, changed(claims=claims, anti_claim={}))

    assert "claims: 3 primary claims; 1 or 2 are allowed" in errors
    assert "anti_claim needs a statement and ruled_out_by (an ablation id)" in errors


def test_blocked_needs_a_reason(validator: Any) -> None:
    errors = validator.build_result_errors({"outcome": "blocked"})

    assert errors == [("blocked_reason", "is empty")]


def test_write_design_needs_a_decision_per_field_and_proposed_choices(validator: Any) -> None:
    design = changed(decisions=DECISIONS[:2])
    candidates = {"comparison_set": [{"paper_id": "P11"}], "development_base": [{"paper_id": "P2"}]}
    result = {"outcome": "complete", "summary": "s", "payload": design}

    errors = [
        m
        for _at, m in validator.build_result_errors(
            result, proposal={"payload": {"candidates": candidates}}
        )
    ]

    assert "decisions: no decision for comparison_set" in errors
    assert "comparison P45: not among the proposal's candidates" in errors
    assert "development_base: not among the proposal's candidates" in errors


def test_an_accepted_benchmark_outside_the_scope_needs_contract_change(validator: Any) -> None:
    outside = {**DESIGN["datasets"][0], "benchmark": "HoloCount"}

    errors = find_errors(validator, changed(datasets=[outside]))
    accepted = find_errors(validator, changed(datasets=[{**outside, "contract_change": True}]))

    assert "dataset HoloCount: not in the contract's benchmark_scope" in errors
    assert not [e for e in accepted if e.startswith("dataset")]


def build_candidate(item_id: str, origin: str, **extra: Any) -> dict[str, Any]:
    return {"id": item_id, "origin": origin, "why": "w", **extra}


def build_question(field: str, *, has_user: bool) -> dict[str, Any]:
    options = [{"id": "agent", "label": "a", "items": [f"{field}-lit"]}]
    if has_user:
        options.append({"id": "keep_user", "label": "u", "items": [f"{field}-user"]})
    return {
        "id": f"Q-{field}",
        "field": field,
        "question": "Which?",
        "options": options,
        "recommended": "agent",
        "reason": "stronger",
        "default_if_unanswered": "keep_user" if has_user else "agent",
    }


PROPOSAL: dict[str, Any] = {
    "user_setting": {
        "benchmarks": ["CountBench"],
        "datasets": [],
        "baselines": ["plain model"],
        "code": [],
    },
    "candidates": {
        "benchmarks": [
            build_candidate("benchmarks-user", "user"),
            build_candidate("benchmarks-lit", "literature"),
        ],
        "datasets": [build_candidate("datasets-lit", "literature")],
        "development_base": [
            build_candidate(
                "development_base-lit",
                "literature",
                mode="build_on",
                paper_id="P45",
                assessment=ASSESSMENT,
            )
        ],
        "comparison_set": [
            build_candidate("comparison_set-user", "user", roles=["reference"]),
            build_candidate(
                "comparison_set-lit", "literature", roles=["strongest"], paper_id="P11"
            ),
        ],
    },
    "open_questions": [
        build_question("benchmarks", has_user=True),
        build_question("datasets", has_user=False),
        build_question("development_base", has_user=False),
        build_question("comparison_set", has_user=True),
    ],
}


def find_proposal_errors(validator: Any, payload: dict[str, Any]) -> list[str]:
    result = {"outcome": "complete", "summary": "s", "payload": payload}
    errors = validator.build_result_errors(
        result, stage="propose_design", frontier_map=FRONTIER_MAP
    )
    return [message for _at, message in errors]


def test_a_complete_proposal_passes(validator: Any) -> None:
    assert find_proposal_errors(validator, PROPOSAL) == []


def test_a_proposal_must_keep_user_items_and_still_search(validator: Any) -> None:
    proposal = copy.deepcopy(PROPOSAL)
    proposal["candidates"]["comparison_set"] = [
        build_candidate("comparison_set-user", "user", roles=["strongest"])
    ]

    errors = find_proposal_errors(validator, proposal)

    assert "candidates.comparison_set: no strongest method found in the literature" in errors
    assert (
        "question comparison_set: option agent names unknown items ['comparison_set-lit']"
    ) in errors


def test_keep_user_option_and_default_follow_the_user_setting(validator: Any) -> None:
    proposal = copy.deepcopy(PROPOSAL)
    proposal["open_questions"][1] = build_question("datasets", has_user=True)
    proposal["candidates"]["datasets"].append(build_candidate("datasets-user", "user"))

    errors = find_proposal_errors(validator, proposal)

    assert "question datasets: keep_user only when the user gave items" in errors
    assert "question datasets: default_if_unanswered must be agent" in errors


def test_dropping_a_user_item_is_refused(validator: Any) -> None:
    proposal = copy.deepcopy(PROPOSAL)
    proposal["candidates"]["benchmarks"] = [build_candidate("benchmarks-lit", "literature")]

    errors = find_proposal_errors(validator, proposal)

    assert "candidates.benchmarks: 1 user items but 0 kept" in errors


def test_a_user_kept_setting_needs_waivers_and_a_recorded_risk(validator: Any) -> None:
    decisions = [{**d, "source": "user_input"} for d in DECISIONS]
    waivers = [
        {
            "role": r,
            "benchmark": "CountBench",
            "reason_code": "user_kept_setting",
            "evidence": "refutation names P11; the user kept their own",
        }
        for r in ("strongest", "closest")
    ]
    kept = changed(
        decisions=decisions,
        comparison_set=[build_entry("P45", ["development_base"])],
        role_waivers=waivers,
        transfer_test={"status": "not_needed"},
        sota_gap=[{**GAP, "assessment": "immaterial"}],
    )

    errors = find_errors(validator, kept)
    with_risk = find_errors(
        validator, {**kept, "risks": [{"risk": "no strongest comparison", "mitigation": "-"}]}
    )

    assert errors == ["comparison_set: user kept their setting; record the reviewer risk"]
    assert with_risk == []


def test_missing_roles_need_a_waiver_with_an_allowed_reason(validator: Any) -> None:
    only_base = [build_entry("P45", ["development_base"]), build_entry("P30", ["alternative"])]
    waiver = {"role": "closest", "reason_code": "too_hard", "evidence": "none"}

    errors = find_errors(
        validator, changed(comparison_set=only_base, role_waivers=[waiver], transfer_test={})
    )

    assert "comparison_set: no strongest on CountBench and no waiver" in errors
    assert "waiver closest: reason_code 'too_hard' is not allowed for this role" in errors
    assert "waiver closest: evidence must name a map id, the refutation or lit.py" in errors


def test_one_paper_may_hold_every_role_but_not_be_the_whole_set(validator: Any) -> None:
    single = [build_entry("P45", ["development_base", "strongest", "closest"])]

    errors = find_errors(validator, changed(comparison_set=single, sota_gap=[], transfer_test={}))

    assert errors == [
        "comparison_set: 1 paper; at least 2 distinct papers",
        "comparison_set: no executed comparison besides the base",
        "comparison_set: one method family only; add an alternative from another",
    ]


def test_a_single_method_field_waiver_needs_a_reference_entry(validator: Any) -> None:
    single = [build_entry("P45", ["development_base", "strongest", "closest"])]
    waiver = {
        "role": "comparison_set",
        "reason_code": "single_method_field",
        "evidence": "lit.py search 'null-key counting' finds no other method",
    }
    design = changed(comparison_set=single, role_waivers=[waiver], sota_gap=[], transfer_test={})

    plain = build_entry("P2", ["reference"], why="the plain model, no offset")

    assert find_errors(validator, design) == [
        "comparison_set: a breadth waiver needs a reference entry"
    ]
    assert find_errors(validator, {**design, "comparison_set": [*single, plain]}) == []


def test_the_base_must_be_in_the_set_and_assessed(validator: Any) -> None:
    base = {**BASE, "assessment": {**ASSESSMENT, "code_quality": {}}}
    comparisons = [
        build_entry("P11", ["strongest", "closest"]),
        build_entry("P30", ["alternative"]),
    ]

    errors = find_errors(validator, changed(development_base=base, comparison_set=comparisons))

    assert "development_base.assessment.code_quality needs evidence" in errors
    assert "comparison_set: the development base is not in the set" in errors


def test_a_new_implementation_needs_a_reason_and_a_sanity_check(validator: Any) -> None:
    base = {"mode": "new_implementation", "new_implementation": {"reason_code": "rewrite"}}

    errors = find_errors(validator, changed(development_base=base))

    assert "development_base.new_implementation.evidence is empty" in errors
    assert "development_base.new_implementation.sanity_check is empty" in errors
    assert "development_base.new_implementation.reason_code is not in the enum" in errors


def test_only_a_strongest_entry_may_be_reported_and_it_needs_a_risk(validator: Any) -> None:
    reported = build_entry("P11", ["strongest"], run_mode="reported", code=None)
    closest_reported = build_entry("P2", ["closest"], run_mode="reported", reimplement_reason="x")
    comparisons = [reported, closest_reported, *DESIGN["comparison_set"][1:]]

    errors = find_errors(validator, changed(comparison_set=comparisons))

    assert "comparison P11: reported without reimplement_reason" in errors
    assert "comparison P11: reported needs a risks[] entry naming it" in errors
    assert "comparison P2: only a strongest or a failed entry may be reported" in errors


def test_a_gap_needs_an_assessment_and_its_threshold_in_the_protocol(validator: Any) -> None:
    gap = {**GAP, "assessment": "big", "threshold_ref": "gap_threshold", "rationale": ""}

    errors = find_errors(validator, changed(sota_gap=[gap]))
    missing = find_errors(validator, changed(sota_gap=[]))

    assert "sota_gap CountBench: assessment must be material or immaterial" in errors
    assert "sota_gap CountBench: rationale is empty" in errors
    assert "sota_gap CountBench: threshold_ref without protocol.gap_threshold" in errors
    assert missing == ["sota_gap: no assessment for CountBench"]


def test_a_material_gap_needs_a_transfer_test_or_a_reason_and_alternative(validator: Any) -> None:
    skipped = find_errors(validator, changed(transfer_test={"status": "not_needed"}))
    vague = find_errors(validator, changed(transfer_test={**TRANSFER, "status": "not_feasible"}))

    assert skipped == ["transfer_test: a material sota_gap needs status required or not_feasible"]
    assert vague == [
        "transfer_test: reason_code is not in the enum",
        "transfer_test: not_feasible needs an alternative experiment",
        "transfer_test: the target is compatible, has code and fits; it is required",
    ]


def test_an_incompatible_strongest_may_skip_the_transfer_with_an_alternative(
    validator: Any,
) -> None:
    transfer = {
        **TRANSFER,
        "status": "not_feasible",
        "compatibility": {"level": "incompatible", "evidence": "P11 has no key projection"},
        "reason_code": "incompatible_mechanism",
        "alternative": "apply the delta to P30 from another family",
    }

    assert find_errors(validator, changed(transfer_test=transfer)) == []


def test_a_published_result_without_code_cannot_be_demoted_to_reference(validator: Any) -> None:
    demoted = build_entry("P10", ["reference"], code=None)

    errors = find_errors(validator, changed(comparison_set=[*DESIGN["comparison_set"], demoted]))

    assert (
        "comparison P10: a published result without code is a strongest entry, not a reference"
    ) in errors


def test_a_failed_comparison_may_be_reported_and_keeps_its_runs(validator: Any) -> None:
    failed = build_entry(
        "P30",
        ["alternative"],
        run_mode="reported",
        reimplement_reason="the rerun missed the tolerance",
        execution_status="not_reproduced",
        evidence_quality="rerun_unmatched",
    )
    comparisons = [*DESIGN["comparison_set"][:2], failed]
    risks = [{"risk": "P30 not reproduced; its published number is cited", "mitigation": "-"}]

    errors = find_errors(validator, changed(comparison_set=comparisons, risks=risks))

    assert errors == ["comparison P30: not_reproduced keeps its measured_runs"]


def test_a_design_states_report_independence_and_its_loop_settings(validator: Any) -> None:
    datasets = [{**DESIGN["datasets"][0], "report_independence": "contaminated"}]
    protocol = {**DESIGN["protocol"], "ablation_tuning": "retune", "reproduction_check": ["test"]}

    errors = find_errors(validator, changed(datasets=datasets, protocol=protocol, version=0))

    assert errors == [
        "version must be a whole number from 1",
        "dataset CountBench: contaminated needs a contamination_log entry",
        "protocol.ablation_tuning must be inherit_winner or equal_budget_retune",
        "protocol.reproduction_check must list tiers from"
        " ['official_checkpoint', 'sanity_only', 'val_published']",
    ]


# amend_design

LEDGER = [
    {"step_id": "v2", "step_type": "draft", "outcome": "improved", "component_kind": "objective"},
    {
        "step_id": "v3",
        "step_type": "improve",
        "outcome": "improved",
        "component_kind": "training_algorithm",
    },
    {
        "step_id": "v4",
        "step_type": "improve",
        "outcome": "improved",
        "component_kind": "training_algorithm",
    },
    {
        "step_id": "v5",
        "step_type": "improve",
        "outcome": "not_improved",
        "component_kind": "objective",
    },
]
EVIDENCE = [{"run_id": "r1", "split": "selection", "purpose": "search", "value": 0.25}]
GROUPS = [
    {
        "id": "G1",
        "kind": "mechanism",
        "claim_id": "C1",
        "ledger_steps": ["v2", "v3"],
        "commits": ["c2", "c3"],
    },
    {"id": "G2", "kind": "generic_control", "ledger_steps": ["v4"], "commits": ["c4"]},
]


def build_amended(**design_fields: Any) -> dict[str, Any]:
    design = copy.deepcopy(DESIGN)
    design.update(version=2, mechanism_groups=GROUPS)
    design["ablations"] = [
        *DESIGN["ablations"],
        build_ablation("A3", "mechanism", "revert G1", mechanism_target="G1"),
        build_ablation("A4", "generic_control", "remove the weight EMA", mechanism_target="G2"),
    ]
    design.update(design_fields)
    changes = [{"op": "set_mechanism_groups", "reason": "v2 and v3 build one mechanism"}]
    return {
        "base_version": 1,
        "decision": "amend",
        "amendment": {
            "version": 2,
            "trigger_id": "ev-1",
            "evidence_used": ["r1"],
            "splits_seen": ["selection"],
            "uses_sealed_evidence": False,
            "changes": changes,
        },
        "design": design,
    }


def find_amend_errors(
    validator: Any,
    payload: dict[str, Any],
    *,
    trigger: str = "mechanism_candidate",
    evidence: list[dict[str, Any]] | None = None,
    approved: set[str] | None = None,
) -> list[str]:
    result = {"outcome": "complete", "summary": "s", "payload": payload}
    inputs = {
        "trigger": {"id": "ev-1", "kind": trigger},
        "ledger": LEDGER,
        "evidence": EVIDENCE if evidence is None else evidence,
        "approved": approved or set(),
    }
    errors = validator.build_result_errors(
        result,
        stage="amend_design",
        contract=CONTRACT,
        frontier_map=FRONTIER_MAP,
        base_design=DESIGN,
        amend_inputs=inputs,
    )
    return [message for _at, message in errors]


def test_an_amendment_grouping_every_improved_step_passes(validator: Any) -> None:
    assert find_amend_errors(validator, build_amended()) == []


def test_every_improved_step_needs_a_group_and_claimed_groups_an_ablation(validator: Any) -> None:
    groups = [{**GROUPS[0], "ledger_steps": ["v2"]}, GROUPS[1]]
    unablated = build_amended(mechanism_groups=groups, ablations=DESIGN["ablations"])

    errors = find_amend_errors(validator, unablated)

    assert "mechanism_groups: improved step v3 is in no group" in errors
    assert "group G1: no ablation targets it" in errors
    assert "group G2: no ablation targets it" in errors


def test_locked_fields_and_comparisons_survive_an_amendment(validator: Any) -> None:
    claims = [{**DESIGN["claims"][0], "statement": "a weaker claim"}]
    protocol = {**DESIGN["protocol"], "direction": "higher", "seeds": 2}
    datasets = [{**DESIGN["datasets"][0], "report_split": "val"}]
    payload = build_amended(
        claims=claims,
        protocol=protocol,
        datasets=datasets,
        comparison_set=DESIGN["comparison_set"][:2],
    )

    errors = find_amend_errors(validator, payload)

    for message in (
        "locked: initial claim C1 was changed or removed",
        "locked: protocol.direction changed",
        "locked: protocol.seeds may only grow",
        "locked: report_split of CountBench changed",
        "comparison P30: removed; a comparison is never removed",
    ):
        assert message in errors


def test_report_split_evidence_in_the_inputs_is_refused(validator: Any) -> None:
    leaked = [*EVIDENCE, {"run_id": "r9", "split": "report", "purpose": "reproduction"}]

    errors = find_amend_errors(validator, build_amended(), evidence=leaked)

    assert errors == ["inputs: measurements outside the selection split ['r9']; refuse them"]


def test_a_contract_level_change_goes_to_the_user(validator: Any) -> None:
    payload = build_amended()
    payload["amendment"]["changes"].append({"op": "change_data", "reason": "duplicates"})

    errors = find_amend_errors(validator, payload)
    approved = find_amend_errors(validator, payload, approved={"change_data"})

    assert errors == ["change change_data: needs the user's decision"]
    assert approved == []


def test_a_data_issue_always_asks_the_user(validator: Any) -> None:
    question = {
        "question": "Train and selection share 4% of images; deduplicate or stop?",
        "options": [{"id": "dedupe", "label": "d"}, {"id": "stop", "label": "s"}],
        "recommended": "dedupe",
        "reason": "the selection scores are inflated",
    }
    silent = {"decision": "no_change", "amendment": {"splits_seen": ["selection"]}}
    asked = {**silent, "decision": "needs_user_decision", "user_decision": question}

    assert find_amend_errors(validator, silent, trigger="data_issue") == [
        "trigger data_issue: always goes to the user"
    ]
    assert find_amend_errors(validator, asked, trigger="data_issue") == []


def test_sealed_evidence_needs_the_user_and_a_contamination_record(validator: Any) -> None:
    payload = build_amended()
    payload["amendment"].update(uses_sealed_evidence=True, splits_seen=["selection", "report"])

    errors = find_amend_errors(validator, payload)

    assert errors == [
        "uses_sealed_evidence: a decision on sealed evidence goes to the user",
        "uses_sealed_evidence needs a contamination_log entry",
    ]


def test_a_discovered_claim_is_exploratory_traced_and_not_primary(validator: Any) -> None:
    discovered = {
        "id": "C2",
        "kind": "primary",
        "statement": "History weighting separates outliers",
        "mechanism": "weight mass on high-residual samples",
        "evidence_needed": "weight mass falls below 5%",
        "origin": "discovered",
        "status": "exploratory",
        "provenance": {"amendment_version": 2, "trigger_id": "ev-1", "run_ids": ["r1"]},
        "confirmatory_protocol": {"decision_rule": "C2 holds if ...", "split": "report"},
        "novelty_check": {"status": "pending"},
    }
    payload = build_amended(claims=[*DESIGN["claims"], discovered])

    errors = find_amend_errors(validator, payload)
    supporting = build_amended(claims=[*DESIGN["claims"], {**discovered, "kind": "supporting"}])

    assert errors == ["claim C2: a discovered claim is primary only after the user's approval"]
    assert find_amend_errors(validator, supporting) == []


def test_winner_selection_registers_every_hypothesis_before_unsealing(validator: Any) -> None:
    missing = find_amend_errors(validator, build_amended(), trigger="winner_selected")
    hypotheses = {"claim_ids": ["C1"], "correction": "holm", "alpha": 0.05}
    registered = build_amended(hypothesis_set=hypotheses)

    assert missing == ["hypothesis_set: required before the report split is unsealed"]
    assert find_amend_errors(validator, registered, trigger="winner_selected") == []


def test_a_base_fallback_takes_the_next_paper_on_selection_evidence(validator: Any) -> None:
    base: dict[str, Any] = {**BASE, "paper_id": "P2", "fallback_order": []}
    payload = build_amended(development_base=base)
    payload["amendment"]["changes"] = [
        {"op": "switch_base_fallback", "reason": "P45 failed sanity", "value": {"tier": "test"}}
    ]

    errors = find_amend_errors(validator, payload, trigger="base_reproduction_failed")

    assert "switch_base_fallback: value.tier names a selection tier or 'operational'" in errors
