"""Check a search-step result.json and protocol.json against references/records.md.

Standard library only. Usage: python validate_result.py <result.json> --protocol <protocol.json>
[--ledger <step_ledger.json>] [--design <experiment_design.json>]. The ledger enables the no-repeat
and stalled-component rules (references/ledger.md); the design, the draft-origin checks. Prints one
JSON line per error. Exit codes: 0 valid, 1 invalid, 2 malformed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator
from typing import Any, cast

Json = dict[str, Any]
OUTCOMES = {"complete", "partial", "blocked"}
STEP_TYPES = {"reproduce", "draft", "repair", "improve", "ablate"}
FAILURE_CLASSES = {"none", "infrastructure", "implementation", "answer"}
STOP_REASONS = {
    None,
    "no_structural_change",
    "over_budget",
    "could_not_implement",
    "plan_or_environment_suspect",
    "infrastructure",
    "baseline_unavailable",
    "component_stalled",
    "ablation_invalid",
}
ABLATION_METHODS = {"switch", "revert", "replace"}
VALIDITY_KINDS = {"component_inactive", "mechanism_shift", "replacement_matched", "structural"}
PROTOCOL_FIELDS = (
    "change",
    "root_cause",
    "evidence",
    "mechanism",
    "held_fixed",
    "abandon_condition",
)
REPRODUCTION_SOURCES = {"repository", "reimplementation"}
TARGET_KINDS = {"development_base", "comparison"}
DRAFT_ORIGINS = {"base", "new_implementation", "transfer"}
COMPONENT_KINDS = {
    "architecture",
    "objective",
    "data_pipeline",
    "training_algorithm",
    "inference_procedure",
}
FAILED_OUTCOMES = {"not_improved"}  # only an answer is evidence; failed and infrastructure are not
STALL_LENGTH = 3
MAX_IMPLEMENTATION_RETRIES = 2
METRIC_KEYS = {"score", "scores", "accuracy", "loss", "metric_value", "metric", "result_value"}
MAX_PATCHES, MAX_REIMPLEMENTATIONS = 2, 1


def is_filled(value: Any) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def to_change_key(text: Any) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", str(text).lower()).strip()


def find_keys(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, child in cast(Json, node).items():
            yield str(key)
            yield from find_keys(child)
    elif isinstance(node, list):
        for child in cast(list[Any], node):
            yield from find_keys(child)


def build_protocol_errors(protocol: Json, step_type: str) -> list[str]:
    errors = [f"protocol.{f} is empty" for f in PROTOCOL_FIELDS if not is_filled(protocol.get(f))]
    prediction: Json = protocol.get("prediction") or {}
    for side in ("metric", "mechanism"):
        if not is_filled(prediction.get(side)):
            errors.append(f"protocol.prediction.{side} is empty")
    if step_type == "draft" and not is_filled(protocol.get("anti_claim")):
        errors.append("a draft protocol needs anti_claim")
    if step_type == "reproduce" and "setting_differences" not in protocol:
        errors.append("a reproduce protocol needs setting_differences (an empty list if none)")
    if not isinstance(protocol.get("prior_attempts", []), list):
        errors.append("protocol.prior_attempts must be a list")
    kind = protocol.get("component_kind")
    allowed_kinds = {"reproduction"} if step_type == "reproduce" else COMPONENT_KINDS
    if kind not in allowed_kinds:
        errors.append(f"protocol.component_kind {kind!r} must be one of {sorted(allowed_kinds)}")
    components: list[Any] = protocol.get("components_touched") or []
    if len(components) > 1 and not is_filled(protocol.get("justification")):
        errors.append("more than one component touched without justification")
    return errors


def build_ledger_errors(
    protocol: Json, ledger: list[Json], *, step_type: str, stop: Any
) -> list[str]:
    """No repeated failed change on a component kind; no improve on a stalled kind."""
    kind = str(protocol.get("component_kind") or "")
    if not kind:
        return []
    on_kind = [e for e in ledger if str(e.get("component_kind")) == kind]
    change = to_change_key(protocol.get("change"))
    errors = [
        f"repeats ledger step {e.get('step_id')}, which already {e.get('outcome')} on {kind}"
        for e in on_kind
        if e.get("outcome") in FAILED_OUTCOMES and to_change_key(e.get("change")) == change
    ]
    same_failed = [
        e
        for e in on_kind
        if e.get("outcome") == "failed" and to_change_key(e.get("change")) == change
    ]
    if len(same_failed) >= MAX_IMPLEMENTATION_RETRIES and stop != "plan_or_environment_suspect":
        errors.append(
            f"{len(same_failed)} implementation failures of this change: report"
            " plan_or_environment_suspect instead of a third attempt"
        )
    answered = {"improved", "not_improved"}
    improves = [
        e for e in on_kind if e.get("step_type") == "improve" and e.get("outcome") in answered
    ]
    last = [e.get("outcome") for e in improves[-STALL_LENGTH:]]
    is_stalled = len(last) == STALL_LENGTH and all(o == "not_improved" for o in last)
    if is_stalled and step_type == "improve" and stop != "component_stalled":
        errors.append(f"{kind} is stalled (3 improves without gain); change another component kind")
    return errors


def build_attempt_errors(attempts: list[Json]) -> list[str]:
    patches = sum(a.get("kind") == "patch" for a in attempts)
    rewrites = sum(a.get("kind") == "reimplementation" for a in attempts)
    errors: list[str] = []
    if patches > MAX_PATCHES or rewrites > MAX_REIMPLEMENTATIONS:
        errors.append("repair budget exceeded: at most 2 patches and 1 reimplementation")
    errors += [
        f"attempt {a.get('n')} has no error" for a in attempts if not is_filled(a.get("error"))
    ]
    return errors


def build_reproduction_errors(reproduction: Json) -> list[str]:
    source = reproduction.get("source")
    if source not in REPRODUCTION_SOURCES:
        return [f"reproduction.source {source!r} must be repository or reimplementation"]
    needed = ["paper_id", "published_quote"]
    errors: list[str] = []
    if reproduction.get("target_kind") not in TARGET_KINDS:
        errors.append("reproduction.target_kind must be development_base or comparison")
    if source == "repository":
        needed += ["repo_url", "commit"]
    return errors + [
        f"reproduction.{f} is empty" for f in needed if not is_filled(reproduction.get(f))
    ]


def build_draft_errors(payload: Json, protocol: Json, design: Json | None) -> list[str]:
    """Where a draft starts: the reproduced base, a new implementation, or a transfer test."""
    origin = payload.get("draft_origin")
    if origin not in DRAFT_ORIGINS:
        return [f"draft_origin {origin!r} must be one of {sorted(DRAFT_ORIGINS)}"]
    errors: list[str] = []
    design_payload: Json = (design or {}).get("payload") or design or {}
    base: Json = design_payload.get("development_base") or {}
    if origin == "new_implementation":
        if not is_filled(payload.get("sanity_check")):
            errors.append(
                "a new-implementation draft needs sanity_check (how the code was checked)"
            )
        if design is not None and base.get("mode") != "new_implementation":
            errors.append("draft_origin new_implementation but the design builds on a base")
    if origin == "transfer":
        source: Json = payload.get("transfer_of") or {}
        if to_change_key(source.get("change")) != to_change_key(protocol.get("change")):
            errors.append("a transfer draft must apply the same change as transfer_of.change")
        if source.get("component_kind") != protocol.get("component_kind"):
            errors.append("a transfer draft must keep transfer_of.component_kind")
        transfer: Json = design_payload.get("transfer_test") or {}
        if design is not None and transfer.get("status") != "required":
            errors.append("draft_origin transfer but the design requires no transfer test")
    return errors


def find_design_ablation(design: Json | None, ablation_id: Any) -> Json | None:
    design_payload: Json = (design or {}).get("payload") or design or {}
    ablations = cast(list[Json], design_payload.get("ablations") or [])
    return next((a for a in ablations if str(a.get("id")) == str(ablation_id)), None)


def find_group_commits(design: Json | None, target: Any) -> set[str]:
    design_payload: Json = (design or {}).get("payload") or design or {}
    groups = cast(list[Json], design_payload.get("mechanism_groups") or [])
    empty: Json = {}
    group = next((g for g in groups if str(g.get("id")) == str(target)), empty)
    return {str(c) for c in cast(list[Any], group.get("commits") or [])}


def build_ablate_errors(payload: Json, protocol: Json, design: Json | None) -> list[str]:
    """One pre-registered ablation, valid before submission, with nothing re-tuned."""
    ablation: Json = payload.get("ablation") or {}
    validity: Json = ablation.get("validity") or {}
    errors: list[str] = []
    if not str(protocol.get("change") or "").lower().startswith("ablate"):
        errors.append("an ablate protocol's change starts with 'ablate <id>'")
    if ablation.get("method") not in ABLATION_METHODS:
        errors.append(f"ablation.method {ablation.get('method')!r} is not in the enum")
    if validity.get("kind") not in VALIDITY_KINDS:
        errors.append(f"ablation.validity.kind {validity.get('kind')!r} is not in the enum")
    if not is_filled(validity.get("observed")):
        errors.append("ablation.validity.observed is empty")
    is_stopped = payload.get("stop_reason") == "ablation_invalid"
    if not is_stopped and not is_filled(validity.get("debug_job_id")):
        errors.append("ablation.validity needs the debug_job_id it was checked on")
    if payload.get("job_ids") and validity.get("passed") is not True:
        errors.append("ablation runs submitted without a passed validity check")
    if validity.get("passed") is False and payload.get("stop_reason") != "ablation_invalid":
        errors.append("a failed validity check stops with ablation_invalid")
    if payload.get("search_space_additions"):
        errors.append("an ablation adds no hyperparameters")
    if design is None:
        return errors
    planned = find_design_ablation(design, ablation.get("id"))
    if planned is None:
        return [*errors, f"ablation {ablation.get('id')} is not in the design"]
    if planned.get("status", "planned") != "planned":
        errors.append(f"ablation {ablation.get('id')} is not planned")
    declared: Json = planned.get("validity_check") or {}
    if declared.get("kind") != validity.get("kind"):
        errors.append("ablation.validity.kind differs from the design's validity_check")
    if ablation.get("method") == "revert":
        reverted = {str(c) for c in cast(list[Any], ablation.get("reverted_commits") or [])}
        allowed = find_group_commits(design, planned.get("mechanism_target"))
        if not reverted or not reverted <= allowed:
            errors.append("reverted_commits must be commits of the ablated mechanism group")
    return errors


def build_run_errors(payload: Json, step_type: str) -> list[str]:
    """Submitted runs need a passing debug run and a committed protocol."""
    errors: list[str] = []
    failure, stop = payload.get("failure_class"), payload.get("stop_reason")
    if failure == "none" and stop is None and not payload.get("job_ids"):
        errors.append("no failure and no stop reason, but no job_ids were submitted")
    if not payload.get("job_ids"):
        return errors
    debug: Json = payload.get("debug_run") or {}
    needs_mechanism = step_type not in {"reproduce", "ablate"}
    if not debug.get("reached_schema") or (needs_mechanism and not debug.get("mechanism_printed")):
        errors.append("real runs submitted without a debug run that reached the schema")
    if not is_filled(payload.get("protocol_commit")):
        errors.append("real runs submitted without protocol_commit")
    return errors


def build_payload_errors(payload: Json, step_type: str) -> list[str]:
    errors: list[str] = []
    if payload.get("failure_class") not in FAILURE_CLASSES:
        errors.append(f"failure_class {payload.get('failure_class')!r} is not in the enum")
    if payload.get("stop_reason") not in STOP_REASONS:
        errors.append(f"stop_reason {payload.get('stop_reason')!r} is not in the enum")
    errors += build_run_errors(payload, step_type)
    additions: list[Json] = payload.get("search_space_additions") or []
    for addition in additions:
        if not all(k in addition for k in ("name", "default", "range")):
            errors.append(f"search_space_addition {addition.get('name')} needs default and range")
    parent: Json = payload.get("instrument_parent") or {}
    if parent.get("needed") and not is_filled(parent.get("reason")):
        errors.append("instrument_parent.needed without a reason")
    if step_type == "reproduce" and payload.get("stop_reason") != "baseline_unavailable":
        errors += build_reproduction_errors(payload.get("reproduction") or {})
    notes: list[Any] = payload.get("exploratory_notes") or []
    if any(not str(note).startswith("EXPLORATORY:") for note in notes):
        errors.append("exploratory notes must start with EXPLORATORY:")
    errors += build_attempt_errors(payload.get("attempts") or [])
    metric_keys = sorted(set(find_keys(payload)) & METRIC_KEYS)
    if metric_keys:
        errors.append(f"payload holds metric values under {metric_keys}; report run ids only")
    return errors


def build_result_errors(
    result: Json,
    *,
    protocol: Json | None,
    ledger: list[Json] | None = None,
    design: Json | None = None,
) -> list[tuple[str, str]]:
    """(location, message) pairs for every broken rule."""
    if result.get("outcome") not in OUTCOMES:
        return [("outcome", f"must be one of {sorted(OUTCOMES)}")]
    if result["outcome"] == "blocked":
        return [] if is_filled(result.get("blocked_reason")) else [("blocked_reason", "is empty")]
    payload: Json = result.get("payload") or {}
    step_type = payload.get("step_type")
    if step_type not in STEP_TYPES:
        return [("payload.step_type", f"{step_type!r} must be one of {sorted(STEP_TYPES)}")]
    errors = [("payload", e) for e in build_payload_errors(payload, step_type)]
    if protocol is None:
        return [*errors, ("protocol", "protocol.json is missing")]
    errors += [("protocol", e) for e in build_protocol_errors(protocol, step_type)]
    if step_type == "draft" and payload.get("stop_reason") is None:
        errors += [("payload", e) for e in build_draft_errors(payload, protocol, design)]
    if step_type == "ablate":
        errors += [("payload", e) for e in build_ablate_errors(payload, protocol, design)]
    if ledger is not None and step_type != "ablate":
        stop = payload.get("stop_reason")
        ledger_errors = build_ledger_errors(protocol, ledger, step_type=step_type, stop=stop)
        errors += [("ledger", e) for e in ledger_errors]
    return errors


def read_json(path: str) -> Any:
    with open(path) as handle:
        return json.load(handle)


def read_optional_json(path: str | None) -> Any:
    """None when no path was given or the file does not exist; the error then names it."""
    try:
        return read_json(path) if path else None
    except FileNotFoundError:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=cast(str, __doc__).splitlines()[0])
    parser.add_argument("result")
    parser.add_argument("--protocol")
    parser.add_argument("--ledger", help="the direction's step ledger (a JSON list)")
    parser.add_argument("--design", help="the experiment design (checks draft_origin)")
    args = parser.parse_args(argv)
    try:
        result = read_json(args.result)
        protocol = read_optional_json(args.protocol)
        ledger = read_optional_json(args.ledger)
        design = read_optional_json(args.design)
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read input: {err}"}))
        return 2
    if not isinstance(result, dict) or (ledger is not None and not isinstance(ledger, list)):
        print(json.dumps({"error": "result.json must be an object and the ledger a list"}))
        return 2
    entries = cast(list[Json], ledger) if ledger is not None else None
    errors = build_result_errors(
        cast(Json, result),
        protocol=protocol,
        ledger=entries,
        design=cast(Json, design) if isinstance(design, dict) else None,
    )
    for location, message in errors:
        print(json.dumps({"at": location, "error": message}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
