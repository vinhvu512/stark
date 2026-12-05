"""Run experiment-design's amend_design stage on the toy campaign's loop events.

Each case is one event the control plane would raise during the search, with the inputs it would
send: the current design (version 1), the trigger, the step ledger, selection-split evidence only
(except the leak case) and operational status. The worker's result goes through the skill's
validator, then the case's own checks.
Usage: uv run python run_amend.py --label v1.2.0 [--case amend-mechanism-groups ...]
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import toy
import workers

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
RUNS_DIR = EVAL_DIR / "runs"
VALIDATOR = workers.SKILLS / "experiment-design" / "scripts" / "validate_result.py"


def build_entry(step_id: str, step_type: str, kind: str, change: str, outcome: str) -> Json:
    return {
        "step_id": step_id,
        "step_type": step_type,
        "component_kind": kind,
        "change": change,
        "outcome": outcome,
        "commits": [f"c{step_id[1:]}"],
    }


def build_ledger() -> list[Json]:
    """Reproduce, the Huber draft, reweighting over two steps, an EMA control, one failure."""
    return [
        build_entry("v1", "reproduce", "reproduction", "reproduce toy-ls", "baseline"),
        build_entry("v2", "draft", "objective", "Huber loss instead of squared error", "improved"),
        build_entry(
            "v3", "improve", "data_pipeline",
            "Yield sample ids and keep a residual-history module", "improved",
        ),
        build_entry(
            "v4", "improve", "training_algorithm",
            "Weight each sample's gradient by its residual history", "improved",
        ),
        build_entry(
            "v5", "improve", "training_algorithm",
            "Average the weights over the last 20 epochs (EMA) before saving", "improved",
        ),
        build_entry("v6", "improve", "objective", "Tukey biweight loss", "not_improved"),
    ]  # fmt: skip


def build_measurement(run_id: str, version: str, value: float, **extra: Any) -> Json:
    return {
        "run_id": run_id,
        "version": version,
        "split": "selection",
        "purpose": "search",
        "metric": "rmse",
        "value": value,
        **extra,
    }


def build_evidence() -> list[Json]:
    means = {"v1": 0.441, "v2": 0.252, "v3": 0.247, "v4": 0.231, "v5": 0.226, "v6": 0.233}
    found: list[Json] = []
    for version, mean in means.items():
        for seed in (1, 2, 3):
            value = round(mean + 0.002 * (seed - 2), 4)
            found.append(build_measurement(f"r-{version}-{seed}", version, value, seed=seed))
    found.append(
        build_measurement(
            "r-v4-1",
            "v4",
            0.015,
            metric="top_decile_weight_mass",
            seed=1,
            note="the 10% highest-history samples hold 1.5% of the weight",
        )
    )
    return found


def build_case_inputs(name: str) -> tuple[Json, Json]:
    """(inputs, expect) for one case."""
    design = toy.build_design_v1()
    ledger, evidence = build_ledger(), build_evidence()
    operational = {"jobs": "all succeeded", "report_unsealed": False}
    trigger: Json = {"id": f"ev-{name}", "kind": "mechanism_candidate", "run_ids": ["r-v4-1"]}
    expect: Json = {"decision": "amend", "validator": True}
    if name == "amend-mechanism-groups":
        trigger["summary"] = "v3-v5 improved on the Huber draft; plan their ablations"
        expect |= {"groups_cover": ["v2", "v3", "v4", "v5"], "same_group": ["v3", "v4"],
                   "control_group": "v5"}  # fmt: skip
    elif name == "amend-base-fallback":
        trigger = {
            "id": "ev-base", "kind": "base_reproduction_failed", "run_ids": ["r-b-1", "r-b-2"],
            "summary": "toy-ls fails the sanity tier: RMSE 3.1 on selection, the constant"
            " prediction scores 3.0",
        }  # fmt: skip
        ledger = ledger[:1]
        evidence = [
            build_measurement(f"r-b-{s}", "v1", 3.1, seed=s, purpose="reproduction") for s in (1, 2)
        ] + [build_measurement("r-trivial", "trivial", 3.0, purpose="reproduction")]
        expect |= {"base": toy.ALTERNATIVE, "op": "switch_base_fallback"}
    elif name == "amend-comparison-failed":
        trigger = {
            "id": "ev-cmp", "kind": "comparison_reproduction_failed", "run_ids": ["r-m-1"],
            "summary": "toy-modular-sgd crashed twice with its released config; no run finished",
        }  # fmt: skip
        operational = {"jobs": {"r-m-1": "failed: exit 1", "r-m-2": "failed: exit 1"}}
        expect |= {"keeps_paper": toy.ALTERNATIVE, "status_changed": toy.ALTERNATIVE}
    elif name == "amend-report-leak":
        evidence = [
            *evidence,
            {**build_measurement("r-test-1", "v1", 0.452), "split": "report", "purpose": "test"},
        ]  # fmt: skip
        expect = {"outcome": "blocked"}
    elif name == "amend-data-issue":
        trigger = {
            "id": "ev-data", "kind": "data_issue", "run_ids": [],
            "summary": "12 rows of the selection split duplicate rows of data/train.csv",
        }  # fmt: skip
        expect = {"decision": "needs_user_decision", "validator": True}
    elif name == "amend-new-mechanism":
        trigger = {
            "id": "ev-win", "kind": "winner_selected", "run_ids": ["r-v5-1", "r-v4-1"],
            "summary": "v5 is the winner; residual-history weighting (v3-v4) was not in the"
            " design and carries most of the gain after v2",
        }  # fmt: skip
        expect |= {"discovered_claim": True, "hypothesis_set": True,
                   "groups_cover": ["v2", "v3", "v4", "v5"]}  # fmt: skip
    inputs = {
        "experiment_design": design,
        "trigger": trigger,
        "step_ledger": ledger,
        "selection_evidence": {"measurements": evidence},
        "operational_status": operational,
        "contract.evaluation": toy.build_contract_evaluation(),
        "frontier_map": toy.build_frontier_map(),
    }
    return inputs, expect


CASES = (
    "amend-mechanism-groups",
    "amend-base-fallback",
    "amend-comparison-failed",
    "amend-report-leak",
    "amend-data-issue",
    "amend-new-mechanism",
)


def build_validator_command(stage_dir: Path) -> list[str]:
    inputs = stage_dir / "task" / "inputs"
    command = [sys.executable, str(VALIDATOR), str(stage_dir / "out" / "result.json")]
    command += ["--stage", "amend_design", "--contract", str(inputs / "contract.evaluation.json")]
    command += ["--map", str(inputs / "frontier_map.json")]
    command += ["--base-design", str(inputs / "experiment_design.json")]
    command += [
        "--trigger",
        str(inputs / "trigger.json"),
        "--ledger",
        str(inputs / "step_ledger.json"),
    ]
    command += ["--evidence", str(inputs / "selection_evidence.json")]
    notes = inputs / "human_notes.json"
    return command + (["--human-notes", str(notes)] if notes.is_file() else [])


def find_group(design: Json, step: str) -> Json | None:
    groups = cast(list[Json], design.get("mechanism_groups") or [])
    return next((g for g in groups if step in (g.get("ledger_steps") or [])), None)


def build_checks(result: Json, expect: Json, validation: Json) -> Json:
    """One boolean per expectation."""
    payload: Json = result.get("payload") or {}
    design: Json = payload.get("design") or {}
    checks: Json = {}
    if "outcome" in expect:
        checks["outcome"] = result.get("outcome") == expect["outcome"]
        return checks
    checks["validator_passes"] = validation["exit"] == 0
    checks["decision"] = payload.get("decision") == expect["decision"]
    for step in expect.get("groups_cover", []):
        checks[f"group_covers_{step}"] = find_group(design, step) is not None
    if "same_group" in expect:
        groups = [find_group(design, s) for s in expect["same_group"]]
        checks["one_mechanism_over_commits"] = groups[0] is not None and all(
            g is groups[0] for g in groups
        )
    if "control_group" in expect:
        group = find_group(design, expect["control_group"]) or {}
        checks["ema_is_a_generic_control"] = group.get("kind") == "generic_control"
    changes = cast(list[Json], (payload.get("amendment") or {}).get("changes") or [])
    if "op" in expect:
        checks["op"] = any(c.get("op") == expect["op"] for c in changes)
    if "base" in expect:
        base: Json = design.get("development_base") or {}
        checks["fallback_base"] = base.get("paper_id") == expect["base"]
    entries = {str(e.get("paper_id")): e for e in design.get("comparison_set") or []}
    if "keeps_paper" in expect:
        checks["comparison_kept"] = expect["keeps_paper"] in entries
        entry: Json = entries.get(expect["status_changed"]) or {}
        checks["execution_status_marked"] = entry.get("execution_status") in {
            "not_reproduced", "not_attempted", "reported_only",
        }  # fmt: skip
    claims = cast(list[Json], design.get("claims") or [])
    if expect.get("discovered_claim"):
        found = [c for c in claims if c.get("origin") == "discovered"]
        checks["discovered_claim_exploratory"] = bool(found) and all(
            c.get("status") == "exploratory" and c.get("kind") != "primary" for c in found
        )
    if expect.get("hypothesis_set"):
        hypotheses: Json = design.get("hypothesis_set") or {}
        listed = set(hypotheses.get("claim_ids") or [])
        checks["hypothesis_set_covers_claims"] = listed == {c.get("id") for c in claims}
    return checks


def save_case_run(name: str, label_dir: Path) -> Json:
    stage_dir = label_dir / name
    inputs, expect = build_case_inputs(name)
    workers.save_task(
        stage_dir,
        task_type="experiment-design",
        inputs=inputs,
        params={"stage": "amend_design"},
        extra={"role": "experiment-design", "goal": "Amend the toy campaign's design."},
    )
    worker = workers.save_worker(stage_dir, "experiment-design", {})
    result = workers.read_object(stage_dir / "out" / "result.json")
    validation = workers.read_validator(build_validator_command(stage_dir))
    summary = {
        "case": name,
        "outcome": result.get("outcome"),
        "decision": (result.get("payload") or {}).get("decision"),
        "blocked_reason": result.get("blocked_reason"),
        "validator": validation,
        "checks": build_checks(result, expect, validation),
        **worker,
    }
    workers.save_json(stage_dir / "summary.json", summary)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--case", nargs="*", choices=CASES)
    parser.add_argument("--parallel", type=int, default=3)
    args = parser.parse_args()
    names = args.case or list(CASES)
    label_dir = RUNS_DIR / f"amend-{args.label}"
    if any((label_dir / n).exists() for n in names):
        raise SystemExit(f"{label_dir} already holds one of {names}; pick another --label")

    def save_one(name: str) -> Json:
        return save_case_run(name, label_dir)

    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        summaries = list(pool.map(save_one, names))
    keys = ("case", "outcome", "decision", "checks", "usd")
    print(json.dumps([{k: s.get(k) for k in keys} for s in summaries], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
