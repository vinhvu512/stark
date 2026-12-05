"""Check an experiment-design result.json against references/records.md.

Standard library only. Usage: python validate_result.py <result.json> --stage <stage>
[--contract <evaluation.json>] [--map <frontier_map.json>] [--proposal <proposal.json>], with stage
propose_design, write_design or amend_design (with --base-design and the loop's inputs:
[--trigger t.json] [--ledger l.json] [--evidence e.json] [--human-notes n.json]). The contract
enables the metric, benchmark and seed checks, the map the paper, result and method-family checks,
and the proposal the check that the chosen base and comparisons were among the candidates.
Prints one JSON line per error. Exit codes: 0 valid, 1 invalid, 2 malformed input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, cast

Json = dict[str, Any]
OUTCOMES = {"complete", "partial", "blocked"}
CLAIM_KINDS = {"primary", "supporting"}
COMPARISON_ROLES = {"development_base", "strongest", "closest", "alternative", "reference"}
RUN_MODES = {"rerun", "reimplement", "reported"}
BASE_MODES = {"build_on", "new_implementation"}
NEW_IMPLEMENTATION_REASONS = {"architecture_change", "formulation_change"}
ASSESSMENT_CRITERIA = (
    "mechanism_compatibility",
    "delta_feasibility",
    "reproducibility",
    "code_quality",
    "license",
)
WAIVER_REASONS = {
    "strongest": {"no_result_on_benchmark", "user_kept_setting"},
    "closest": {"no_mechanism_neighbour", "user_kept_setting"},
    "comparison_set": {"single_method_field", "user_kept_setting"},
}
SOURCE_PATTERN = re.compile(r"\b[PFCR]\d+\b|refut|lit\.py", re.IGNORECASE)
GAP_ASSESSMENTS = {"material", "immaterial"}
TRANSFER_STATUSES = {"required", "not_feasible", "not_needed"}
TRANSFER_REASONS = {"incompatible_mechanism", "no_code", "over_budget"}
MIN_COMPARISON_PAPERS, MIN_FAMILIES, MAX_EXECUTED = 2, 2, 4
ABLATION_KINDS = {
    "mechanism",
    "generic_control",
    "component",
    "second_benchmark",
    "transfer_analysis",
}
MAX_PRIMARY = 2
STAGES = {"propose_design", "write_design", "amend_design"}
CLAIM_ORIGINS = {"initial", "discovered"}
CLAIM_STATUSES = {"confirmatory", "exploratory"}
INTERVENTION_TYPES = {"disable", "replace", "revert", "remove_control"}
VALIDITY_KINDS = {"component_inactive", "mechanism_shift", "replacement_matched", "structural"}
ABLATION_STATUSES = {"planned", "run", "invalid"}
GROUP_KINDS = {"mechanism", "generic_control", "not_claimed"}
INDEPENDENCE = {"independent", "public_test_only", "contaminated"}
REPRODUCTION_TIERS = {"val_published", "official_checkpoint", "sanity_only"}
ABLATION_TUNING = {"inherit_winner", "equal_budget_retune"}
EXECUTION_STATUSES = {
    "planned",
    "reproduced",
    "not_reproduced",
    "not_attempted",
    "reimplemented",
    "reported_only",
}
FAILED_EXECUTION = {"not_reproduced", "not_attempted", "reported_only"}
EVIDENCE_QUALITIES = {"rerun_matched", "rerun_unmatched", "reimplemented", "published_only"}
CORRECTIONS = {"holm", "bonferroni"}
TRIGGER_KINDS = {
    "base_reproduction_failed",
    "comparison_reproduction_failed",
    "mechanism_candidate",
    "new_mechanism",
    "components_stalled",
    "budget_exceeded",
    "data_issue",
    "winner_selected",
}
AMEND_DECISIONS = {"amend", "no_change", "needs_user_decision"}
AUTO_OPS = {
    "add_ablation",
    "update_ablation",
    "set_mechanism_groups",
    "add_comparison",
    "set_execution_status",
    "switch_base_fallback",
    "add_claim",
    "register_hypotheses",
}
USER_OPS = {
    "change_data",
    "change_benchmark",
    "change_split",
    "change_metric",
    "switch_base_other",
    "promote_claim",
    "increase_budget",
}
USER_TRIGGERS = {"data_issue"}
FIELDS = ("benchmarks", "datasets", "development_base", "comparison_set")
USER_FIELD = {
    "benchmarks": "benchmarks",
    "datasets": "datasets",
    "development_base": "code",
    "comparison_set": "baselines",
}
ORIGINS = {"user", "literature", "both"}
SOURCES = {"user_input", "agent", "combined", "user_custom"}


def is_filled(value: Any) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def to_key(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def read_list(node: Json, key: str) -> list[Json]:
    value = node.get(key)
    if not isinstance(value, list):
        return []
    return [cast(Json, v) for v in cast(list[Any], value) if isinstance(v, dict)]


def build_discovered_errors(claim: Json) -> list[str]:
    """A claim found during search: exploratory, traced, with its own confirmatory protocol."""
    name = claim.get("id")
    errors: list[str] = []
    if claim.get("status") != "exploratory":
        errors.append(f"claim {name}: a discovered claim is exploratory")
    provenance: Json = claim.get("provenance") or {}
    if not all(
        is_filled(provenance.get(f)) for f in ("amendment_version", "trigger_id", "run_ids")
    ):
        errors.append(f"claim {name}: provenance needs amendment_version, trigger_id and run_ids")
    protocol: Json = claim.get("confirmatory_protocol") or {}
    if not is_filled(protocol.get("decision_rule")) or protocol.get("split") != "report":
        errors.append(
            f"claim {name}: confirmatory_protocol needs a decision_rule on the report split"
        )
    novelty: Json = claim.get("novelty_check") or {}
    if novelty.get("status") not in {"pending", "done"}:
        errors.append(f"claim {name}: novelty_check.status must be pending or done")
    if claim.get("kind") == "primary" and not claim.get("promoted_by_user"):
        errors.append(f"claim {name}: a discovered claim is primary only after the user's approval")
    return errors


def build_claim_errors(payload: Json) -> list[str]:
    claims = read_list(payload, "claims")
    initial = [c for c in claims if c.get("origin") == "initial"]
    primary = [c for c in initial if c.get("kind") == "primary"]
    errors: list[str] = []
    if not 1 <= len(primary) <= MAX_PRIMARY:
        errors.append(f"claims: {len(primary)} primary claims; 1 or 2 are allowed")
    for claim in claims:
        name = claim.get("id")
        if claim.get("kind") not in CLAIM_KINDS:
            errors.append(f"claim {name}: kind must be primary or supporting")
        for field in ("id", "statement", "mechanism", "evidence_needed"):
            if not is_filled(claim.get(field)):
                errors.append(f"claim {name}: {field} is empty")
        if claim.get("origin") not in CLAIM_ORIGINS:
            errors.append(f"claim {name}: origin must be initial or discovered")
        elif claim.get("origin") == "discovered":
            errors += build_discovered_errors(claim)
        elif claim.get("status") != "confirmatory":
            errors.append(f"claim {name}: an initial claim is confirmatory")
    anti: Json = payload.get("anti_claim") or {}
    if not is_filled(anti.get("statement")) or not is_filled(anti.get("ruled_out_by")):
        errors.append("anti_claim needs a statement and ruled_out_by (an ablation id)")
    return errors


def build_hypothesis_errors(payload: Json, *, is_required: bool) -> list[str]:
    hypotheses: Json = payload.get("hypothesis_set") or {}
    if not hypotheses:
        return (
            ["hypothesis_set: required before the report split is unsealed"] if is_required else []
        )
    claim_ids = {str(c.get("id")) for c in read_list(payload, "claims")}
    listed = {str(i) for i in cast(list[Any], hypotheses.get("claim_ids") or [])}
    errors: list[str] = []
    if listed != claim_ids:
        errors.append(f"hypothesis_set: claim_ids must be every claim, {sorted(claim_ids)}")
    if hypotheses.get("correction") not in CORRECTIONS:
        errors.append("hypothesis_set.correction must be holm or bonferroni")
    if not isinstance(hypotheses.get("alpha"), (int, float)):
        errors.append("hypothesis_set.alpha must be a number")
    return errors


def find_entry(payload: Json, paper_id: Any) -> Json | None:
    entries = read_list(payload, "comparison_set")
    return next((e for e in entries if str(e.get("paper_id")) == str(paper_id)), None)


def read_roles(entry: Json) -> set[str]:
    return {str(r) for r in cast(list[Any], entry.get("roles") or [])}


def is_on_benchmark(entry: Json, benchmark: str) -> bool:
    names = [to_key(b) for b in cast(list[Any], entry.get("benchmarks") or [])]
    return to_key(benchmark) in names


def build_base_errors(payload: Json) -> list[str]:
    """The base: an assessed existing method, or a justified new implementation."""
    base: Json = payload.get("development_base") or {}
    mode = base.get("mode")
    if mode not in BASE_MODES:
        return [f"development_base.mode {mode!r} must be one of {sorted(BASE_MODES)}"]
    if mode == "new_implementation":
        plan: Json = base.get("new_implementation") or {}
        errors = [
            f"development_base.new_implementation.{f} is empty"
            for f in ("evidence", "sanity_check")
            if not is_filled(plan.get(f))
        ]
        if plan.get("reason_code") not in NEW_IMPLEMENTATION_REASONS:
            errors.append("development_base.new_implementation.reason_code is not in the enum")
        return errors
    code: Json = base.get("code") or {}
    errors = [] if is_filled(base.get("paper_id")) else ["development_base.paper_id is empty"]
    if not is_filled(code.get("repo_url")):
        errors.append("development_base.code.repo_url is empty (use new_implementation instead)")
    assessment: Json = base.get("assessment") or {}
    for criterion in ASSESSMENT_CRITERIA:
        entry: Json = assessment.get(criterion) or {}
        if not is_filled(entry.get("evidence")):
            errors.append(f"development_base.assessment.{criterion} needs evidence")
    license_check: Json = assessment.get("license") or {}
    if license_check.get("permits_use") is False:
        errors.append("development_base: its license does not permit use")
    return errors


def read_design_benchmarks(payload: Json) -> list[str]:
    return [str(d.get("benchmark")) for d in read_list(payload, "datasets") if d.get("benchmark")]


def find_waiver(payload: Json, role: str, benchmark: str | None = None) -> Json | None:
    for waiver in read_list(payload, "role_waivers"):
        same_benchmark = benchmark is None or to_key(waiver.get("benchmark")) == to_key(benchmark)
        if waiver.get("role") == role and same_benchmark:
            return waiver
    return None


def build_coverage_errors(payload: Json) -> list[str]:
    """Strongest per benchmark, closest, and the base are in the set or waived."""
    entries = read_list(payload, "comparison_set")
    errors: list[str] = []
    for benchmark in read_design_benchmarks(payload):
        covered = any(
            "strongest" in read_roles(e) and is_on_benchmark(e, benchmark) for e in entries
        )
        if not covered and find_waiver(payload, "strongest", benchmark) is None:
            errors.append(f"comparison_set: no strongest on {benchmark} and no waiver")
    has_closest = any("closest" in read_roles(e) for e in entries)
    if not has_closest and find_waiver(payload, "closest") is None:
        errors.append("comparison_set: no closest method and no waiver")
    base: Json = payload.get("development_base") or {}
    if base.get("mode") == "build_on":
        entry = find_entry(payload, base.get("paper_id"))
        if entry is None or "development_base" not in read_roles(entry):
            errors.append("comparison_set: the development base is not in the set")
    return errors


def build_waiver_errors(payload: Json, *, is_user_kept: bool) -> list[str]:
    errors: list[str] = []
    for waiver in read_list(payload, "role_waivers"):
        role, reason = str(waiver.get("role")), waiver.get("reason_code")
        if reason not in WAIVER_REASONS.get(role, set()):
            errors.append(f"waiver {role}: reason_code {reason!r} is not allowed for this role")
        if not SOURCE_PATTERN.search(str(waiver.get("evidence") or "")):
            errors.append(f"waiver {role}: evidence must name a map id, the refutation or lit.py")
        if reason == "user_kept_setting" and not is_user_kept:
            errors.append(f"waiver {role}: user_kept_setting but the user did not keep their own")
    return errors


def build_entry_errors(entry: Json, known_ids: set[str] | None, risk_text: str) -> list[str]:
    name, roles, mode = entry.get("paper_id"), read_roles(entry), entry.get("run_mode")
    errors = [f"comparison {name}: role {r!r} is not in the enum" for r in roles - COMPARISON_ROLES]
    if not roles:
        errors.append(f"comparison {name}: roles is empty")
    if mode not in RUN_MODES:
        errors.append(f"comparison {name}: run_mode {mode!r} is not in the enum")
    if mode in {"reimplement", "reported"} and not is_filled(entry.get("reimplement_reason")):
        errors.append(f"comparison {name}: {mode} without reimplement_reason")
    status = entry.get("execution_status")
    if mode == "reported" and "strongest" not in roles and status not in FAILED_EXECUTION:
        errors.append(f"comparison {name}: only a strongest or a failed entry may be reported")
    errors += build_execution_errors(entry)
    if mode == "reported" and str(name).lower() not in risk_text:
        errors.append(f"comparison {name}: reported needs a risks[] entry naming it")
    published: Json = entry.get("published") or {}
    if not (is_filled(published.get("quote")) and is_filled(published.get("setting"))):
        errors.append(f"comparison {name}: published needs a quote and its setting")
    if not is_filled(entry.get("why")):
        errors.append(f"comparison {name}: why is empty")
    if known_ids is not None and str(name) not in known_ids:
        errors.append(f"comparison {name}: not in the Frontier Map or new_sources")
    return errors


def build_execution_errors(entry: Json) -> list[str]:
    """Execution status and evidence quality; a failed reproduction keeps its runs."""
    name, status = entry.get("paper_id"), entry.get("execution_status")
    if status not in EXECUTION_STATUSES:
        return [f"comparison {name}: execution_status {status!r} is not in the enum"]
    if status == "planned":
        return []
    errors: list[str] = []
    quality = entry.get("evidence_quality")
    if quality not in EVIDENCE_QUALITIES:
        errors.append(f"comparison {name}: evidence_quality {quality!r} is not in the enum")
    if status == "not_reproduced" and not entry.get("measured_runs"):
        errors.append(f"comparison {name}: not_reproduced keeps its measured_runs")
    if status == "reported_only" and quality != "published_only":
        errors.append(f"comparison {name}: reported_only has evidence_quality published_only")
    if status == "reported_only" and entry.get("run_mode") != "reported":
        errors.append(f"comparison {name}: reported_only has run_mode reported")
    return errors


def build_breadth_errors(payload: Json, families: dict[str, str], family_count: int) -> list[str]:
    """Two papers, two families when the field has them, one executed comparison, at most four."""
    entries = read_list(payload, "comparison_set")
    if find_waiver(payload, "comparison_set") is not None:
        has_reference = any("reference" in read_roles(e) for e in entries)
        return [] if has_reference else ["comparison_set: a breadth waiver needs a reference entry"]
    base: Json = payload.get("development_base") or {}
    base_id = str(base.get("paper_id"))
    papers = {str(e.get("paper_id")) for e in entries}
    executed = [e for e in entries if e.get("run_mode") in {"rerun", "reimplement"}]
    errors: list[str] = []
    if len(papers) < MIN_COMPARISON_PAPERS:
        errors.append(f"comparison_set: {len(papers)} paper; at least 2 distinct papers")
    if not [e for e in executed if str(e.get("paper_id")) != base_id]:
        errors.append("comparison_set: no executed comparison besides the base")
    if len(executed) > MAX_EXECUTED:
        errors.append(f"comparison_set: {len(executed)} executed entries; at most {MAX_EXECUTED}")
    used = {families[p] for p in papers if p in families}
    if family_count >= MIN_FAMILIES and len(used) < MIN_FAMILIES:
        errors.append("comparison_set: one method family only; add an alternative from another")
    return errors


def build_gap_errors(payload: Json) -> list[str]:
    """A gap assessment per benchmark where the base is not the strongest."""
    base: Json = payload.get("development_base") or {}
    entry = find_entry(payload, base.get("paper_id")) or {}
    if base.get("mode") != "build_on":
        return []
    gaps = {to_key(g.get("benchmark")): g for g in read_list(payload, "sota_gap")}
    protocol: Json = payload.get("protocol") or {}
    has_threshold = is_filled(protocol.get("gap_threshold"))
    errors: list[str] = []
    for benchmark in read_design_benchmarks(payload):
        if "strongest" in read_roles(entry) and is_on_benchmark(entry, benchmark):
            continue
        gap = gaps.get(to_key(benchmark))
        if gap is None:
            errors.append(f"sota_gap: no assessment for {benchmark}")
            continue
        if gap.get("assessment") not in GAP_ASSESSMENTS:
            errors.append(f"sota_gap {benchmark}: assessment must be material or immaterial")
        for field in ("rationale", "expected_gain"):
            if not is_filled(gap.get(field)):
                errors.append(f"sota_gap {benchmark}: {field} is empty")
        if is_filled(gap.get("threshold_ref")) and not has_threshold:
            errors.append(f"sota_gap {benchmark}: threshold_ref without protocol.gap_threshold")
    return errors


def build_transfer_errors(payload: Json) -> list[str]:
    """A material gap needs a transfer test, or the reason it cannot run and an alternative."""
    is_material = any(g.get("assessment") == "material" for g in read_list(payload, "sota_gap"))
    transfer: Json = payload.get("transfer_test") or {}
    status = transfer.get("status")
    if not is_material:
        return []
    if status not in TRANSFER_STATUSES - {"not_needed"}:
        return ["transfer_test: a material sota_gap needs status required or not_feasible"]
    target = find_entry(payload, transfer.get("target"))
    if status == "required":
        has_target = target is not None and "strongest" in read_roles(target)
        return [] if has_target else ["transfer_test: target is not a strongest entry"]
    errors: list[str] = []
    if transfer.get("reason_code") not in TRANSFER_REASONS:
        errors.append("transfer_test: reason_code is not in the enum")
    if not is_filled(transfer.get("alternative")):
        errors.append("transfer_test: not_feasible needs an alternative experiment")
    compatibility: Json = transfer.get("compatibility") or {}
    cost: Json = payload.get("cost") or {}
    fits = bool(cost.get("fits"))
    if target and target.get("code") and compatibility.get("level") == "compatible" and fits:
        errors.append("transfer_test: the target is compatible, has code and fits; it is required")
    return errors


def build_comparison_errors(
    payload: Json,
    paper_ids: set[str] | None,
    *,
    is_user_kept: bool = False,
    frontier_map: Json | None = None,
) -> list[str]:
    new_ids = {str(s.get("id")) for s in read_list(payload, "new_sources")}
    known_ids = None if paper_ids is None else paper_ids | new_ids
    risk_text = " ".join(str(r.get("risk")) for r in read_list(payload, "risks")).lower()
    errors = build_base_errors(payload) + build_coverage_errors(payload)
    errors += build_waiver_errors(payload, is_user_kept=is_user_kept)
    for entry in read_list(payload, "comparison_set"):
        errors += build_entry_errors(entry, known_ids, risk_text)
    result_papers = read_result_papers(frontier_map)
    errors += [
        f"comparison {e.get('paper_id')}: a published result without code is a strongest entry,"
        " not a reference"
        for e in read_list(payload, "comparison_set")
        if read_roles(e) == {"reference"}
        and not e.get("code")
        and str(e.get("paper_id")) in result_papers
    ]
    families = read_families(frontier_map)
    family_count = count_result_families(frontier_map, read_design_benchmarks(payload))
    if is_user_kept:
        if "comparison" not in risk_text and "baseline" not in risk_text:
            errors.append("comparison_set: user kept their setting; record the reviewer risk")
    else:
        errors += build_breadth_errors(payload, families, family_count)
    return errors + build_gap_errors(payload) + build_transfer_errors(payload)


def is_in_scope(benchmark: Any, scope: list[str]) -> bool:
    name = to_key(benchmark)
    return any(name and (name in s or s in name) for s in scope)


def build_dataset_errors(payload: Json, scope: list[str] | None) -> list[str]:
    datasets = read_list(payload, "datasets")
    errors = [] if datasets else ["datasets: none"]
    for dataset in datasets:
        name = dataset.get("benchmark")
        selection, report = dataset.get("selection_split"), dataset.get("report_split")
        if not is_filled(selection) or not is_filled(report):
            errors.append(f"dataset {name}: selection_split and report_split are required")
        elif to_key(selection) == to_key(report):
            errors.append(f"dataset {name}: one split serves both selection and the report")
        if not is_filled(dataset.get("holdout")):
            errors.append(f"dataset {name}: holdout is empty (use 'deferred' with the reason)")
        if (
            scope is not None
            and not dataset.get("contract_change")
            and not is_in_scope(name, scope)
        ):
            errors.append(f"dataset {name}: not in the contract's benchmark_scope")
    return errors


def build_validity_errors(name: Any, check: Json) -> list[str]:
    kind = check.get("kind")
    if kind not in VALIDITY_KINDS:
        return [f"ablation {name}: validity_check.kind {kind!r} is not in the enum"]
    errors = [] if is_filled(check.get("criterion")) else [f"ablation {name}: criterion is empty"]
    if kind == "mechanism_shift" and not (check.get("direction") and check.get("threshold")):
        errors.append(f"ablation {name}: mechanism_shift needs direction and threshold")
    if kind == "replacement_matched" and not check.get("tolerance"):
        errors.append(f"ablation {name}: replacement_matched needs tolerance")
    return errors


def build_ablation_errors(payload: Json) -> list[str]:
    ablations = read_list(payload, "ablations")
    claim_ids = {str(c.get("id")) for c in read_list(payload, "claims")}
    targets = {"initial"} | {str(g.get("id")) for g in read_list(payload, "mechanism_groups")}
    errors: list[str] = []
    if not any(a.get("kind") == "mechanism" and not a.get("optional") for a in ablations):
        errors.append("ablations: no required mechanism ablation")
    for ablation in ablations:
        name = ablation.get("id")
        if ablation.get("kind") not in ABLATION_KINDS:
            errors.append(f"ablation {name}: kind {ablation.get('kind')!r} is not in the enum")
        if str(ablation.get("claim_id")) not in claim_ids:
            errors.append(f"ablation {name}: claim_id names no claim")
        if str(ablation.get("mechanism_target")) not in targets:
            errors.append(f"ablation {name}: mechanism_target names no group (or 'initial')")
        intervention: Json = ablation.get("intervention") or {}
        if intervention.get("type") not in INTERVENTION_TYPES:
            errors.append(f"ablation {name}: intervention.type is not in the enum")
        if not is_filled(intervention.get("description")):
            errors.append(f"ablation {name}: intervention.description is empty")
        errors += build_validity_errors(name, ablation.get("validity_check") or {})
        for field in ("expected_observation", "interpretation_rule"):
            if not is_filled(ablation.get(field)):
                errors.append(f"ablation {name}: {field} is empty")
        if ablation.get("status") not in ABLATION_STATUSES:
            errors.append(f"ablation {name}: status must be planned, run or invalid")
    anti_claim: Json = payload.get("anti_claim") or {}
    ruled_out_by = str(anti_claim.get("ruled_out_by"))
    if ablations and ruled_out_by not in {str(a.get("id")) for a in ablations}:
        errors.append("anti_claim.ruled_out_by names no ablation")
    return errors + build_group_errors(payload)


def build_group_errors(payload: Json) -> list[str]:
    """Mechanism groups: a kind, their ledger steps, a claim, and an ablation each when claimed."""
    claim_ids = {str(c.get("id")) for c in read_list(payload, "claims")}
    targeted = {str(a.get("mechanism_target")) for a in read_list(payload, "ablations")}
    errors: list[str] = []
    for group in read_list(payload, "mechanism_groups"):
        name, kind = group.get("id"), group.get("kind")
        if kind not in GROUP_KINDS:
            errors.append(f"group {name}: kind {kind!r} is not in the enum")
        if not group.get("ledger_steps"):
            errors.append(f"group {name}: ledger_steps is empty")
        if kind == "mechanism" and str(group.get("claim_id")) not in claim_ids:
            errors.append(f"group {name}: a mechanism group names its claim")
        if kind in {"mechanism", "generic_control"} and str(name) not in targeted:
            errors.append(f"group {name}: no ablation targets it")
        if kind == "not_claimed" and not is_filled(group.get("reason")):
            errors.append(f"group {name}: not_claimed needs a reason")
    return errors


def build_state_errors(payload: Json) -> list[str]:
    """Version, report independence and contamination, and the protocol's loop settings."""
    errors: list[str] = []
    version = payload.get("version")
    if not isinstance(version, int) or version < 1:
        errors.append("version must be a whole number from 1")
    logged = {to_key(c.get("benchmark")) for c in read_list(payload, "contamination_log")}
    for dataset in read_list(payload, "datasets"):
        name, independence = dataset.get("benchmark"), dataset.get("report_independence")
        if independence not in INDEPENDENCE:
            errors.append(
                f"dataset {name}: report_independence {independence!r} is not in the enum"
            )
        if independence == "contaminated" and to_key(name) not in logged:
            errors.append(f"dataset {name}: contaminated needs a contamination_log entry")
    protocol: Json = payload.get("protocol") or {}
    if protocol.get("ablation_tuning") not in ABLATION_TUNING:
        errors.append("protocol.ablation_tuning must be inherit_winner or equal_budget_retune")
    tiers = cast(list[Any], protocol.get("reproduction_check") or [])
    if not tiers or not {str(x) for x in tiers} <= REPRODUCTION_TIERS:
        errors.append(
            f"protocol.reproduction_check must list tiers from {sorted(REPRODUCTION_TIERS)}"
        )
    return errors


def build_protocol_errors(payload: Json, contract: Json | None) -> list[str]:
    protocol: Json = payload.get("protocol") or {}
    fields = ("primary_metric", "direction", "seeds", "minimum_effect", "reproduction_tolerance")
    errors = [f"protocol.{f} is empty" for f in fields if not is_filled(protocol.get(f))]
    if not is_filled(protocol.get("compute_matching")):
        errors.append("protocol.compute_matching is empty")
    tuning: Json = protocol.get("tuning") or {}
    if not tuning.get("equal_budget"):
        errors.append("protocol.tuning.equal_budget must be true")
    primary = [
        c
        for c in read_list(payload, "claims")
        if c.get("kind") == "primary" and c.get("origin") == "initial"
    ]
    if len(read_list(protocol, "decision_rules")) < len(primary):
        errors.append("protocol.decision_rules: one rule per primary claim")
    if contract is not None:
        errors += build_contract_errors(protocol, contract)
    return errors


def build_contract_errors(protocol: Json, contract: Json) -> list[str]:
    """The protocol keeps the contract's metric, direction and seed budget."""
    registered: Json = contract.get("preregistration") or {}
    errors: list[str] = []
    if to_key(protocol.get("primary_metric")) != to_key(registered.get("primary_metric")):
        errors.append("protocol.primary_metric differs from the contract's")
    if to_key(protocol.get("direction")) != to_key(registered.get("direction")):
        errors.append("protocol.direction differs from the contract's")
    seeds, budget = protocol.get("seeds"), registered.get("seed_budget")
    if isinstance(seeds, int) and isinstance(budget, int) and seeds < budget:
        errors.append(f"protocol.seeds {seeds} is below the contract's seed budget {budget}")
    return errors


def build_cost_errors(payload: Json) -> list[str]:
    cost: Json = payload.get("cost") or {}
    errors: list[str] = []
    if not read_list(cost, "runs"):
        errors.append("cost.runs is empty")
    if not isinstance(cost.get("gpu_hours_total"), (int, float)):
        errors.append("cost.gpu_hours_total must be a number")
    if not isinstance(cost.get("fits"), bool):
        errors.append("cost.fits must be true or false")
    return errors


def read_scope(contract: Json | None) -> list[str] | None:
    if contract is None:
        return None
    scope = cast(list[Any], contract.get("benchmark_scope") or [])
    names = [str(cast(Json, s).get("name") or "") if isinstance(s, dict) else str(s) for s in scope]
    return [to_key(n) for n in names if n]


def read_result_papers(frontier_map: Json | None) -> set[str]:
    """Papers the map's result_rows report a benchmark result for."""
    if frontier_map is None:
        return set()
    payload: Json = frontier_map.get("payload") or frontier_map
    return {str(r.get("paper")) for r in read_list(payload, "result_rows")}


def read_paper_ids(frontier_map: Json | None) -> set[str] | None:
    if frontier_map is None:
        return None
    payload: Json = frontier_map.get("payload") or frontier_map
    return {str(p.get("id")) for p in read_list(payload, "papers")}


def read_families(frontier_map: Json | None) -> dict[str, str]:
    """Paper id to its method family id."""
    if frontier_map is None:
        return {}
    payload: Json = frontier_map.get("payload") or frontier_map
    return {
        str(member): str(family.get("id"))
        for family in read_list(payload, "method_families")
        for member in cast(list[Any], family.get("members") or [])
    }


def count_result_families(frontier_map: Json | None, benchmarks: list[str]) -> int:
    """Method families with at least one result row on the design's benchmarks."""
    if frontier_map is None:
        return 0
    payload: Json = frontier_map.get("payload") or frontier_map
    families = read_families(frontier_map)
    names = {to_key(b) for b in benchmarks}
    rows = [r for r in read_list(payload, "result_rows") if to_key(r.get("benchmark")) in names]
    return len({families[str(r.get("paper"))] for r in rows if str(r.get("paper")) in families})


def build_candidate_errors(payload: Json, paper_ids: set[str] | None) -> list[str]:
    """Every user item is a candidate; the comparisons include a literature strongest."""
    setting: Json = payload.get("user_setting") or {}
    candidates: Json = payload.get("candidates") or {}
    errors: list[str] = []
    for field in FIELDS:
        items = read_list(candidates, field)
        if any(c.get("origin") not in ORIGINS for c in items):
            errors.append(f"candidates.{field}: origin must be user, literature or both")
        given = cast(list[Any], setting.get(USER_FIELD[field]) or [])
        from_user = [c for c in items if c.get("origin") in {"user", "both"}]
        if len(from_user) < len(given):
            errors.append(f"candidates.{field}: {len(given)} user items but {len(from_user)} kept")
    comparisons = read_list(candidates, "comparison_set")
    if not any("strongest" in read_roles(c) and c.get("origin") != "user" for c in comparisons):
        errors.append("candidates.comparison_set: no strongest method found in the literature")
    for base in read_list(candidates, "development_base"):
        if base.get("mode") == "build_on" and not (base.get("assessment") or {}):
            errors.append(f"candidate base {base.get('paper_id')}: assessment is empty")
    new_ids = {str(s.get("id")) for s in read_list(payload, "new_sources")}
    for candidate in [*comparisons, *read_list(candidates, "development_base")]:
        name = candidate.get("paper_id")
        if paper_ids is not None and name and str(name) not in paper_ids | new_ids:
            errors.append(f"candidate {name}: not in the Frontier Map or new_sources")
    return errors


def build_question_errors(payload: Json) -> list[str]:
    setting: Json = payload.get("user_setting") or {}
    candidates: Json = payload.get("candidates") or {}
    questions = {str(q.get("field")): q for q in read_list(payload, "open_questions")}
    errors = [f"open_questions: no question for {f}" for f in FIELDS if f not in questions]
    for field, question in questions.items():
        options = {str(o.get("id")): o for o in read_list(question, "options")}
        has_user = bool(setting.get(USER_FIELD.get(field, field)))
        if "agent" not in options:
            errors.append(f"question {field}: no agent option")
        if ("keep_user" in options) != has_user:
            errors.append(f"question {field}: keep_user only when the user gave items")
        if str(question.get("recommended")) not in options:
            errors.append(f"question {field}: recommended is not an option id")
        if not is_filled(question.get("reason")):
            errors.append(f"question {field}: reason is empty")
        expected_default = "keep_user" if has_user else "agent"
        if question.get("default_if_unanswered") != expected_default:
            errors.append(f"question {field}: default_if_unanswered must be {expected_default}")
        ids = {str(c.get("id")) for c in read_list(candidates, field)}
        for option_id, option in options.items():
            unknown = [
                str(i) for i in cast(list[Any], option.get("items") or []) if str(i) not in ids
            ]
            if unknown:
                errors.append(f"question {field}: option {option_id} names unknown items {unknown}")
    return errors


def build_decision_errors(payload: Json, proposal: Json | None) -> list[str]:
    """One decision per field; chosen papers were candidates unless the user wrote their own."""
    decisions = {str(d.get("field")): d for d in read_list(payload, "decisions")}
    errors = [f"decisions: no decision for {f}" for f in FIELDS if f not in decisions]
    errors += [
        f"decision {f}: source {d.get('source')!r} is not in the enum"
        for f, d in decisions.items()
        if d.get("source") not in SOURCES
    ]
    if proposal is None:
        return errors
    proposed: Json = (proposal.get("payload") or proposal).get("candidates") or {}
    if (decisions.get("comparison_set") or {}).get("source") != "user_custom":
        known = {str(c.get("paper_id")) for c in read_list(proposed, "comparison_set")}
        errors += [
            f"comparison {e.get('paper_id')}: not among the proposal's candidates"
            for e in read_list(payload, "comparison_set")
            if e.get("paper_id") and str(e.get("paper_id")) not in known
        ]
    base: Json = payload.get("development_base") or {}
    if (decisions.get("development_base") or {}).get("source") != "user_custom":
        bases = {str(c.get("paper_id")) for c in read_list(proposed, "development_base")}
        if base.get("mode") == "build_on" and str(base.get("paper_id")) not in bases:
            errors.append("development_base: not among the proposal's candidates")
    return errors


def read_design(node: Json | None) -> Json:
    if node is None:
        return {}
    payload: Json = node.get("payload") or node
    design: Json = payload.get("design") or payload
    return design


def build_locked_errors(base: Json, design: Json) -> list[str]:
    """Initial claims, metric, direction, report splits, seeds and initial decision rules."""
    errors: list[str] = []
    new_claims = {str(c.get("id")): c for c in read_list(design, "claims")}
    initial = [c for c in read_list(base, "claims") if c.get("origin") == "initial"]
    for claim in initial:
        kept = new_claims.get(str(claim.get("id")))
        same = kept is not None and all(
            kept.get(f) == claim.get(f) for f in ("statement", "mechanism", "kind", "origin")
        )
        if not same:
            errors.append(f"locked: initial claim {claim.get('id')} was changed or removed")
    base_protocol: Json = base.get("protocol") or {}
    protocol: Json = design.get("protocol") or {}
    for field in ("primary_metric", "direction"):
        if protocol.get(field) != base_protocol.get(field):
            errors.append(f"locked: protocol.{field} changed")
    seeds, base_seeds = protocol.get("seeds"), base_protocol.get("seeds")
    if isinstance(seeds, int) and isinstance(base_seeds, int) and seeds < base_seeds:
        errors.append("locked: protocol.seeds may only grow")
    initial_ids = {str(c.get("id")) for c in initial}
    old_rules = [
        r for r in read_list(base_protocol, "decision_rules") if str(r.get("claim")) in initial_ids
    ]
    new_rules = [
        r for r in read_list(protocol, "decision_rules") if str(r.get("claim")) in initial_ids
    ]
    if old_rules != new_rules:
        errors.append("locked: decision rules of initial claims changed")
    splits = {
        to_key(d.get("benchmark")): d.get("report_split") for d in read_list(design, "datasets")
    }
    for dataset in read_list(base, "datasets"):
        if splits.get(to_key(dataset.get("benchmark"))) != dataset.get("report_split"):
            errors.append(f"locked: report_split of {dataset.get('benchmark')} changed")
    kept_papers = {str(e.get("paper_id")) for e in read_list(design, "comparison_set")}
    for entry in read_list(base, "comparison_set"):
        if str(entry.get("paper_id")) not in kept_papers:
            errors.append(
                f"comparison {entry.get('paper_id')}: removed; a comparison is never removed"
            )
    return errors


def build_evidence_errors(amendment: Json, evidence: list[Json] | None) -> list[str]:
    """Only selection-split evidence feeds the loop; sealed evidence marks contamination."""
    errors: list[str] = []
    leaked = [m for m in evidence or [] if m.get("split") != "selection"]
    if leaked:
        runs = sorted(str(m.get("run_id")) for m in leaked)
        errors.append(f"inputs: measurements outside the selection split {runs}; refuse them")
    selection = {str(m.get("run_id")) for m in evidence or [] if m.get("split") == "selection"}
    used = {str(r) for r in cast(list[Any], amendment.get("evidence_used") or [])}
    if evidence is not None and not amendment.get("uses_sealed_evidence") and used - selection:
        errors.append(
            f"evidence_used names runs not in the selection evidence {sorted(used - selection)}"
        )
    seen = cast(list[Any], amendment.get("splits_seen") or [])
    if not amendment.get("uses_sealed_evidence") and seen != ["selection"]:
        errors.append("splits_seen must be ['selection'] unless uses_sealed_evidence")
    return errors


def build_op_errors(amendment: Json, decision: Any, approved: set[str]) -> list[str]:
    errors: list[str] = []
    for change in read_list(amendment, "changes"):
        op = str(change.get("op"))
        if op not in AUTO_OPS | USER_OPS:
            errors.append(f"change {op}: not an allowed operation")
        elif op in USER_OPS and decision != "needs_user_decision" and op not in approved:
            errors.append(f"change {op}: needs the user's decision")
        if not is_filled(change.get("reason")):
            errors.append(f"change {op}: reason is empty")
    if amendment.get("uses_sealed_evidence") and decision != "needs_user_decision" and not approved:
        errors.append("uses_sealed_evidence: a decision on sealed evidence goes to the user")
    return errors


def build_fallback_errors(amendment: Json, base: Json, design: Json) -> list[str]:
    switches = [c for c in read_list(amendment, "changes") if c.get("op") == "switch_base_fallback"]
    if not switches:
        return []
    old_base: Json = base.get("development_base") or {}
    new_base: Json = design.get("development_base") or {}
    order = [str(p) for p in cast(list[Any], old_base.get("fallback_order") or [])]
    errors: list[str] = []
    if not order or str(new_base.get("paper_id")) != order[0]:
        errors.append("switch_base_fallback: the new base is the first paper in fallback_order")
    value: Json = switches[0].get("value") or {}
    if value.get("tier") not in REPRODUCTION_TIERS | {"operational"}:
        errors.append("switch_base_fallback: value.tier names a selection tier or 'operational'")
    return errors


def build_coverage_of_ledger(design: Json, ledger: list[Json] | None) -> list[str]:
    """Every improved ledger step sits in exactly one mechanism group."""
    if ledger is None:
        return []
    improved = [str(e.get("step_id")) for e in ledger if e.get("outcome") == "improved"]
    placed = [
        str(s)
        for g in read_list(design, "mechanism_groups")
        for s in cast(list[Any], g.get("ledger_steps") or [])
    ]
    errors = [
        f"mechanism_groups: improved step {s} is in no group" for s in improved if s not in placed
    ]
    errors += [
        f"mechanism_groups: step {s} is in more than one group"
        for s in set(placed)
        if placed.count(s) > 1
    ]
    return errors


def build_user_decision_errors(payload: Json) -> list[str]:
    question: Json = payload.get("user_decision") or {}
    options = {str(o.get("id")) for o in read_list(question, "options")}
    errors: list[str] = []
    if not is_filled(question.get("question")) or len(options) < 2:
        errors.append("user_decision needs a question and at least 2 options")
    if str(question.get("recommended")) not in options:
        errors.append("user_decision.recommended is not an option id")
    if not is_filled(question.get("reason")):
        errors.append("user_decision.reason is empty")
    return errors


def build_amend_errors(
    payload: Json,
    base: Json,
    *,
    ledger: list[Json] | None = None,
    evidence: list[Json] | None = None,
    approved: set[str] | None = None,
    trigger: Json | None = None,
) -> list[str]:
    """The amendment: versioned, locked fields kept, selection evidence only, ops classed."""
    decision = payload.get("decision")
    if decision not in AMEND_DECISIONS:
        return [f"decision {decision!r} must be one of {sorted(AMEND_DECISIONS)}"]
    trigger_kind = (trigger or {}).get("kind")
    if trigger is not None and trigger_kind not in TRIGGER_KINDS:
        return [f"trigger.kind {trigger_kind!r} is not in the enum"]
    errors: list[str] = []
    if trigger_kind in USER_TRIGGERS and decision != "needs_user_decision" and not approved:
        errors.append(f"trigger {trigger_kind}: always goes to the user")
    if decision == "needs_user_decision":
        errors += build_user_decision_errors(payload)
    amendment: Json = payload.get("amendment") or {}
    errors += build_evidence_errors(amendment, evidence)
    if decision == "no_change" or not payload.get("design"):
        return errors
    design = read_design(payload)
    base_version = base.get("version")
    if payload.get("base_version") != base_version:
        errors.append(f"base_version must be the current design's version {base_version}")
    if isinstance(base_version, int) and (
        amendment.get("version") != base_version + 1 or design.get("version") != base_version + 1
    ):
        errors.append(f"amendment.version and design.version must be {base_version + 1}")
    errors += build_op_errors(amendment, decision, approved or set())
    errors += build_locked_errors(base, design)
    errors += build_fallback_errors(amendment, base, design)
    if amendment.get("uses_sealed_evidence") and not read_list(design, "contamination_log"):
        errors.append("uses_sealed_evidence needs a contamination_log entry")
    if trigger_kind in {"mechanism_candidate", "winner_selected"}:
        errors += build_coverage_of_ledger(design, ledger)
    errors += build_hypothesis_errors(design, is_required=trigger_kind == "winner_selected")
    return errors


def build_result_errors(
    result: Json,
    *,
    stage: str = "write_design",
    contract: Json | None = None,
    frontier_map: Json | None = None,
    proposal: Json | None = None,
    base_design: Json | None = None,
    amend_inputs: Json | None = None,
) -> list[tuple[str, str]]:
    """(location, message) pairs for every broken rule of the stage.

    `amend_inputs` (amend_design): `{trigger, ledger, evidence, approved}` from the task inputs.
    """
    if result.get("outcome") not in OUTCOMES:
        return [("outcome", f"must be one of {sorted(OUTCOMES)}")]
    if result["outcome"] == "blocked":
        return [] if is_filled(result.get("blocked_reason")) else [("blocked_reason", "is empty")]
    payload: Json = result.get("payload") or {}
    paper_ids = read_paper_ids(frontier_map)
    errors: list[tuple[str, str]] = []
    if not is_filled(result.get("summary")):
        errors.append(("summary", "is empty"))
    if stage == "propose_design":
        errors += [("candidates", e) for e in build_candidate_errors(payload, paper_ids)]
        return errors + [("open_questions", e) for e in build_question_errors(payload)]
    if stage == "amend_design":
        loop: Json = amend_inputs or {}
        errors += [
            ("amendment", e)
            for e in build_amend_errors(
                payload,
                read_design(base_design),
                ledger=loop.get("ledger"),
                evidence=loop.get("evidence"),
                approved=loop.get("approved"),
                trigger=loop.get("trigger"),
            )
        ]
        if payload.get("decision") == "no_change" or not payload.get("design"):
            return errors
        design_result = {"outcome": "complete", "summary": "-", "payload": read_design(payload)}
        return errors + build_result_errors(
            design_result, contract=contract, frontier_map=frontier_map
        )
    errors += [("decisions", e) for e in build_decision_errors(payload, proposal)]
    errors += [("claims", e) for e in build_claim_errors(payload)]
    decisions = {str(d.get("field")): d for d in read_list(payload, "decisions")}
    is_user_kept = (decisions.get("comparison_set") or {}).get("source") == "user_input"
    comparison_errors = build_comparison_errors(
        payload, paper_ids, is_user_kept=is_user_kept, frontier_map=frontier_map
    )
    errors += [("comparison_set", e) for e in comparison_errors]
    errors += [("datasets", e) for e in build_dataset_errors(payload, read_scope(contract))]
    errors += [("ablations", e) for e in build_ablation_errors(payload)]
    errors += [("state", e) for e in build_state_errors(payload)]
    errors += [("hypothesis_set", e) for e in build_hypothesis_errors(payload, is_required=False)]
    errors += [("protocol", e) for e in build_protocol_errors(payload, contract)]
    return errors + [("cost", e) for e in build_cost_errors(payload)]


def read_optional_json(path: str | None) -> Any:
    if not path:
        return None
    with open(path) as handle:
        return json.load(handle)


def to_object(value: Any) -> Json | None:
    return cast(Json, value) if isinstance(value, dict) else None


def to_records(value: Any, key: str) -> list[Json] | None:
    """A list of records, given as a list or as an object holding it under `key`."""
    if isinstance(value, dict):
        value = cast(Json, value).get(key)
    if not isinstance(value, list):
        return None
    return [cast(Json, v) for v in cast(list[Any], value) if isinstance(v, dict)]


def read_amend_inputs(args: argparse.Namespace) -> Json:
    notes = to_object(read_optional_json(args.human_notes)) or {}
    approved = {str(o) for o in cast(list[Any], notes.get("approved_ops") or [])}
    return {
        "trigger": to_object(read_optional_json(args.trigger)),
        "ledger": to_records(read_optional_json(args.ledger), "entries"),
        "evidence": to_records(read_optional_json(args.evidence), "measurements"),
        "approved": approved,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=cast(str, __doc__).splitlines()[0])
    parser.add_argument("result")
    parser.add_argument("--stage", required=True, choices=sorted(STAGES))
    parser.add_argument("--contract", help="the contract's evaluation block")
    parser.add_argument("--map", help="the Frontier Map result")
    parser.add_argument("--proposal", help="the propose_design result (write_design)")
    parser.add_argument("--base-design", help="amend_design: the current design version")
    parser.add_argument("--trigger", help="amend_design: the trigger input")
    parser.add_argument("--ledger", help="amend_design: the step ledger (a JSON list)")
    parser.add_argument("--evidence", help="amend_design: the selection_evidence input")
    parser.add_argument("--human-notes", help="amend_design: the user's answers, approved_ops")
    args = parser.parse_args(argv)
    try:
        result = read_optional_json(args.result)
        contract = read_optional_json(args.contract)
        frontier_map = read_optional_json(args.map)
        proposal = read_optional_json(args.proposal)
        base_design = read_optional_json(args.base_design)
        amend_inputs = read_amend_inputs(args)
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read input: {err}"}))
        return 2
    if not isinstance(result, dict):
        print(json.dumps({"error": "result.json is not a JSON object"}))
        return 2
    errors = build_result_errors(
        cast(Json, result),
        stage=args.stage,
        contract=to_object(contract),
        frontier_map=to_object(frontier_map),
        proposal=to_object(proposal),
        base_design=to_object(base_design),
        amend_inputs=amend_inputs,
    )
    for location, message in errors:
        print(json.dumps({"at": location, "error": message}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
