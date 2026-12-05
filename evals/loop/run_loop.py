"""Simulate one Exploit loop end to end: the control plane between experiment-design and search.

The simulated control plane holds the campaign state (checkout, design versions, step ledger,
measurements tagged by split) and runs, each in a fresh worker:
reproduce the base -> draft the idea -> improve twice -> amend_design on `winner_selected` ->
one ablate step per planned ablation -> confirmation on the sealed report split (code only).
Workers submit to the simulated job runner on the selection split; report-split scores exist only
in the sealed store until the hypothesis set is registered. The summary checks that the loop kept
its rules: no report-split evidence in any worker's inputs, every validator passing, design versions
chained, ablations valid before running, hypotheses registered before unsealing.
Scenarios add one event: `fallback` (the base's release diverges; amend_design switches the base),
`midloop` (a weak first idea, so improves gain; each improved step triggers amend_design) and
`data-issue` (selection rows leaked into training; the user gate approves the fix).
Usage: uv run python run_loop.py --label v1 [--scenario plain|fallback|midloop|data-issue]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import run_amend
import toy
import workers

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
RUNS_DIR = EVAL_DIR / "runs"
SIM = EVAL_DIR.parent / "search-step" / "sim"
BASELINE_FIXTURE = EVAL_DIR.parent / "search-step" / "fixtures" / "baseline-repo"
MODULAR_FIXTURE = EVAL_DIR.parent / "search-step" / "fixtures" / "versions" / "modular" / "src"
SCENARIOS = ("plain", "fallback", "midloop", "data-issue")
DUPLICATED_ROWS = 12
STEP_VALIDATOR = workers.SKILLS / "search-step" / "scripts" / "validate_result.py"
RUN_SH = 'python src/main.py --seed "$SEED" --out "$OUT" ${ARF_DEBUG:+--debug}\n'
CONFIG = {"lr": 0.02, "epochs": 200, "batch": 32}
SPACE = {
    "lr": {"default": 0.02, "range": [0.001, 0.1], "scale": "log"},
    "epochs": {"default": 200, "range": [50, 400], "scale": "linear"},
    "batch": {"default": 32, "range": [8, 128], "scale": "log"},
}
ALLOWED, PROTECTED = ["src/", "conf/"], ["run.sh", "data/"]
SEARCH_SEEDS, CONFIRM_SEEDS = (1, 2, 3), (4, 5, 6)
IMPROVEMENT = 0.005
MAX_ABLATIONS = 3
GIT = ["-c", "user.email=sim@arf", "-c", "user.name=control-plane"]


def build_bundle() -> Json:
    return {
        "idea_id": "toy-robust-loss",
        "delta_statement": "Replace squared error with a loss whose gradient is bounded",
        "hypothesis": {
            "claim": "Outliers dominate the squared-error gradient; bounding it restores the fit",
            "mechanism_prediction": "top_decile_gradient_share falls below the parent's share",
        },
        "cheapest_refuting_experiment": {
            "design": "Same data, epochs and seeds as least squares; replace the loss only",
            "decision_rule": "refuted if mean RMSE or the share does not fall on 2 of 3 seeds",
        },
        "ablation_that_isolates_mechanism": "The same code with squared error again",
    }


def build_weak_bundle() -> Json:
    """An idea that leaves the outliers alone, so the improves after it have room to gain."""
    return {
        "idea_id": "toy-weight-averaging",
        "delta_statement": "Average the final weights of 3 SGD runs that differ only in their"
        " shuffling order, to reduce the variance of the fit",
        "hypothesis": {
            "claim": "Part of the error is SGD noise from the shuffling order",
            "mechanism_prediction": "the spread of the weights across the 3 runs is averaged out",
        },
        "cheapest_refuting_experiment": {
            "design": "Same data, loss, epochs and seeds as the base; average 3 shuffles",
            "decision_rule": "refuted if RMSE does not fall on 2 of 3 seeds",
        },
        "ablation_that_isolates_mechanism": "One run instead of the average of three",
    }


def read_git(checkout: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(checkout), *GIT, *args], capture_output=True, text=True, check=True
    )
    return completed.stdout.strip()


def save_commit(checkout: Path, message: str) -> str:
    """Commit whatever the worker left uncommitted; the head when nothing changed."""
    read_git(checkout, "add", "-A")
    if read_git(checkout, "status", "--porcelain"):
        read_git(checkout, "commit", "-qm", message)
    return read_git(checkout, "rev-parse", "HEAD")


def calculate_hashes(checkout: Path) -> dict[str, str]:
    files = [checkout / "run.sh", *sorted((checkout / "data").glob("*"))]
    return {str(f.relative_to(checkout)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def calculate_trivial_rmse(selection: Path) -> float:
    """The constant prediction's RMSE on the selection split: the sanity tier's bar."""
    rows = selection.read_text().splitlines()[1:]
    targets = [float(r.split(",")[-1]) for r in rows]
    return statistics.pstdev(targets)


def save_repo(source: Path, target: Path, message: str) -> Path:
    shutil.copytree(source, target)
    subprocess.run(["git", "init", "-q", str(target)], check=True)
    save_commit(target, message)
    return target


def save_broken_release(baseline: Path) -> None:
    """The fallback scenario: the base's release diverges (a 120x step size in its update)."""
    train = baseline / "train.py"
    text = train.read_text()
    broken = text.replace("c - lr * g", "c - 120 * lr * g").replace(
        "lr * grad_b", "120 * lr * grad_b"
    )
    assert broken != text
    train.write_text(broken)
    save_commit(baseline, "release 1.1: faster convergence")


def save_duplicates(checkout: Path, selection: Path) -> None:
    """The data-issue scenario: rows of the selection split leaked into the training data."""
    rows = selection.read_text().splitlines()[1 : 1 + DUPLICATED_ROWS]
    train = checkout / "data" / "train.csv"
    train.write_text(train.read_text() + "\n".join(rows) + "\n")


def find_duplicates(checkout: Path, selection: Path) -> int:
    """Rows of the selection split that also appear in the training data (a control-plane check)."""
    train_rows = set((checkout / "data" / "train.csv").read_text().splitlines()[1:])
    return sum(row in train_rows for row in selection.read_text().splitlines()[1:])


def save_setup(run_dir: Path, scenario: str) -> Json:
    checkout, sim = run_dir / "checkout", run_dir / "sim"
    (checkout / "conf").mkdir(parents=True)
    (checkout / "src").mkdir()
    (checkout / "run.sh").write_text(RUN_SH)
    workers.save_json(checkout / "conf" / "config.json", CONFIG)
    workers.save_json(checkout / "conf" / "space.json", SPACE)
    (checkout / "README.md").write_text("# Toy robust regression campaign\n")
    subprocess.run(
        [sys.executable, str(SIM / "toydata.py"), "--train", str(checkout / "data" / "train.csv")]
        + ["--test", str(sim / "test.csv"), "--selection", str(sim / "selection.csv")],
        check=True,
    )  # fmt: skip
    if scenario == "data-issue":
        save_duplicates(checkout, sim / "selection.csv")
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    root = save_commit(checkout, "campaign root")
    baseline = save_repo(BASELINE_FIXTURE, run_dir / "baseline-repo", "toy baseline release")
    if scenario == "fallback":
        save_broken_release(baseline)
    modular = save_repo(MODULAR_FIXTURE, run_dir / "modular-repo" / "src", "modular SGD release")
    text = json.dumps(toy.build_design_v1()).replace(toy.BASELINE_REPO, str(baseline))
    text = text.replace('"internal"', json.dumps(str(modular)))
    design = cast(Json, json.loads(text))
    workers.save_json(run_dir / "designs" / "v1.json", design)
    return {
        "scenario": scenario,
        "run_dir": run_dir,
        "checkout": checkout,
        "root_commit": root,
        "design": design,
        "ledger": [],
        "measurements": [],
        "sealed": [],
        "stages": [],
        "events": [],
        "best": None,
        "trivial_rmse": calculate_trivial_rmse(sim / "selection.csv"),
        "protected": calculate_hashes(checkout),
    }


def build_runtime(checkout: Path) -> Json:
    jobrunner = f"python {SIM / 'jobrunner.py'}"
    return {
        "workdir": str(checkout),
        "debug": f"{jobrunner} debug --workdir {checkout}",
        "submit": f"{jobrunner} submit --workdir {checkout} --seeds 1 2 3 --split selection",
        "protected": PROTECTED,
        "search_space_file": "conf/space.json",
    }


def read_records(state: Json, job_ids: list[str]) -> list[Json]:
    jobs = cast(Path, state["run_dir"]) / "sim" / "jobs"
    return [workers.read_object(jobs / j / "record.json") for j in job_ids]


def save_measurements(state: Json, records: list[Json], version: str, purpose: str) -> float | None:
    """Selection scores go to the loop's evidence; anything else to the sealed store."""
    scores: list[float] = []
    for record in records:
        evaluation: Json = record.get("evaluation") or {}
        if "score" not in evaluation:
            continue
        split = str(record.get("split"))
        measurement = {
            "run_id": record.get("job_id"), "version": version, "split": split,
            "purpose": purpose, "seed": record.get("seed"), "metric": "rmse",
            "value": evaluation["score"],
        }  # fmt: skip
        store = "measurements" if split == "selection" else "sealed"
        cast(list[Json], state[store]).append(measurement)
        readings = [m for m in record.get("metrics") or [] if m.get("kind") == "mechanism"]
        if readings and split == "selection":
            last = readings[-1]
            cast(list[Json], state["measurements"]).append(
                {**measurement, "metric": last.get("name"), "value": last.get("value")}
            )
        if split == "selection":
            scores.append(float(evaluation["score"]))
    return statistics.mean(scores) if scores else None


def build_step_inputs(state: Json, step_type: str, extra: Json) -> Json:
    return {
        "contract.excerpt": {
            "problem": "Fit a linear model whose training targets contain outliers",
            "metric": {"name": "rmse", "direction": "lower"},
            "run_command": "bash run.sh (fixed)",
            "seeds": list(SEARCH_SEEDS),
        },
        "experiment_design": state["design"],
        "search_space": SPACE,
        "step_ledger": state["ledger"],
        **extra,
    }


def save_search_step(
    state: Json, step_id: str, step_type: str, extra: Json, *, checkout: Path | None = None
) -> Json:
    """One search-step worker, then what the control plane does with its result."""
    checkout = checkout or cast(Path, state["checkout"])
    stage_dir = cast(Path, state["run_dir"]) / "steps" / f"{step_id}-{step_type}"
    allowed = [*ALLOWED, "baseline/"] if step_type == "reproduce" else ALLOWED
    workers.save_task(
        stage_dir,
        task_type="search-step",
        inputs=build_step_inputs(state, step_type, extra),
        params={
            "step_type": step_type,
            "allowed_paths": allowed,
            "step_budget": {"gpu_hours": 0.05, "wall_clock_s": 900},
        },  # fmt: skip
        extra={
            "role": "execution",
            "goal": f"Make one {step_type} step.",
            "runtime": build_runtime(checkout),
        },
    )
    environment = {"SIM_DIR": str(cast(Path, state["run_dir"]) / "sim")}
    worker = workers.save_worker(
        stage_dir,
        "search-step",
        environment,
        extra_prompt=", and code only in the checkout the task names",
    )
    inputs = stage_dir / "task" / "inputs"
    command = [sys.executable, str(STEP_VALIDATOR), str(stage_dir / "out" / "result.json")]
    command += ["--protocol", str(stage_dir / "out" / "protocol.json")]
    command += [
        "--ledger",
        str(inputs / "step_ledger.json"),
        "--design",
        str(inputs / "experiment_design.json"),
    ]
    validation = workers.read_validator(command)
    result = workers.read_object(stage_dir / "out" / "result.json")
    payload: Json = result.get("payload") or {}
    protocol = workers.read_object(stage_dir / "out" / "protocol.json")
    job_ids = [str(j) for j in cast(list[Any], payload.get("job_ids") or [])]
    records = read_records(state, job_ids)
    purpose = {"reproduce": "reproduction", "ablate": "ablation"}.get(step_type, "search")
    mean = save_measurements(state, records, step_id, purpose)
    commit = save_commit(checkout, f"{step_id} {step_type}")
    summary = {
        "step": step_id, "step_type": step_type, "outcome": result.get("outcome"),
        "stop_reason": payload.get("stop_reason"), "change": protocol.get("change"),
        "component_kind": protocol.get("component_kind"), "mean_selection": mean,
        "job_splits": sorted({str(r.get("split")) for r in records}),
        "validator": validation, "commit": commit,
        "protected_unchanged": calculate_hashes(checkout) == state["protected"], **worker,
    }  # fmt: skip
    cast(list[Json], state["stages"]).append(summary)
    return summary


def save_ledger_entry(state: Json, step: Json, outcome: str) -> None:
    entry = {
        "step_id": step["step"], "step_type": step["step_type"],
        "component_kind": step["component_kind"], "change": step["change"],
        "outcome": outcome, "commits": [step["commit"]], "selection_mean": step["mean_selection"],
    }  # fmt: skip
    cast(list[Json], state["ledger"]).append(entry)


def save_reproduce(state: Json, step_id: str) -> bool:
    """Reproduce the design's development base; the sanity tier on selection decides."""
    design: Json = state["design"]
    base_id = str((design.get("development_base") or {}).get("paper_id"))
    entry = next(e for e in design["comparison_set"] if str(e.get("paper_id")) == base_id)
    step = save_search_step(
        state, step_id, "reproduce", {"target": {"kind": "development_base", **entry}}
    )
    mean = step["mean_selection"]
    reproduced = mean is not None and mean == mean and mean < state["trivial_rmse"]
    save_ledger_entry(state, step, "baseline" if reproduced else "failed")
    if reproduced:
        state["best"] = {"step": step_id, "commit": step["commit"], "mean": mean}
        state["base_commit"] = step["commit"]
    return reproduced


def build_trigger(state: Json, kind: str, summary: str, version: str | None = None) -> Json:
    matching = [m for m in state["measurements"] if version is None or m["version"] == version]
    runs = list(dict.fromkeys(m["run_id"] for m in matching))  # a score and a reading share a run
    trigger = {
        "id": f"ev-{len(state['events']) + 1}",
        "kind": kind,
        "run_ids": runs[:3],
        "summary": summary,
    }
    cast(list[Json], state["events"]).append(trigger)
    return trigger


def save_search_phase(state: Json, improves: int, bundle: Json, *, is_midloop: bool) -> None:
    """Draft and improves: sequential search from the best version so far."""
    checkout = cast(Path, state["checkout"])
    plan = [("draft", {"idea_bundle": bundle})] + [("improve", {})] * improves
    start = len(state["ledger"]) + 1
    for number, (step_type, extra) in enumerate(plan, start=start):
        best: Json = state["best"]
        parent = {
            "version": best["step"], "commit": best["commit"],
            "selection_scores": [m for m in state["measurements"] if m["version"] == best["step"]],
        }  # fmt: skip
        inputs = {"idea_bundle": bundle, **extra}
        if step_type == "improve":
            inputs["parent_version"] = parent
        step = save_search_step(state, f"v{number}", step_type, inputs)
        mean = step["mean_selection"]
        if mean is not None and best["mean"] is not None and mean < best["mean"] - IMPROVEMENT:
            save_ledger_entry(state, step, "improved")
            state["best"] = {"step": step["step"], "commit": step["commit"], "mean": mean}
            if is_midloop and step_type == "improve":
                summary = f"{step['step']} improved on the selection split; plan its ablations"
                save_amend(
                    state, build_trigger(state, "mechanism_candidate", summary, step["step"])
                )
            continue
        save_ledger_entry(state, step, "not_improved" if mean is not None else "failed")
        read_git(checkout, "reset", "-q", "--hard", best["commit"])


def save_fallback(state: Json) -> bool:
    """The base failed: ask amend_design, then reproduce the new base on a clean checkout."""
    summary = (
        f"{state['design']['development_base']['paper_id']} fails the sanity tier on the"
        f" selection split: the constant prediction scores {state['trivial_rmse']:.3f}"
    )
    save_amend(state, build_trigger(state, "base_reproduction_failed", summary, "v1"))
    checkout = cast(Path, state["checkout"])
    read_git(checkout, "reset", "-q", "--hard", state["root_commit"])
    read_git(checkout, "clean", "-qfd")
    return save_reproduce(state, f"v{len(state['ledger']) + 1}")


def find_approved_change(state: Json, op: str) -> Json | None:
    """The change the user approved, from the amendment accepted after the gate."""
    stage_dirs = sorted((cast(Path, state["run_dir"]) / "amend").glob("*/after-gate"))
    for stage_dir in reversed(stage_dirs):
        result = workers.read_object(stage_dir / "out" / "result.json")
        amendment: Json = (result.get("payload") or {}).get("amendment") or {}
        for change in cast(list[Json], amendment.get("changes") or []):
            if change.get("op") == op:
                return change
    return None


def remove_rows(path: Path, rows: set[str]) -> None:
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], *[r for r in lines[1:] if r not in rows]]) + "\n")


def save_data_fix(state: Json) -> int:
    """The control plane's own data check; a leak goes to amend_design and the user gate.

    After approval the control plane applies exactly the approved change (selection or training
    side), then re-runs the base as a ledger step, as the amended design asks.
    """
    run_dir, checkout = cast(Path, state["run_dir"]), cast(Path, state["checkout"])
    selection = run_dir / "sim" / "selection.csv"
    found = find_duplicates(checkout, selection)
    if not found:
        return 0
    summary = f"{found} rows of the selection split duplicate rows of data/train.csv"
    save_amend(state, build_trigger(state, "data_issue", summary))
    change = find_approved_change(state, "change_data")
    if change is None:
        return found
    train = checkout / "data" / "train.csv"
    train_rows = set(train.read_text().splitlines()[1:])
    selected = set(selection.read_text().splitlines()[1:])
    if "selection" in json.dumps(change).lower():
        remove_rows(selection, train_rows)
        state["trivial_rmse"] = calculate_trivial_rmse(selection)
    else:
        remove_rows(train, selected)
        commit = save_commit(checkout, f"control plane: remove {found} leaked rows from train")
        state["protected"] = calculate_hashes(checkout)
        state["base_commit"] = commit
        state["best"] = {**cast(Json, state["best"]), "commit": commit}
    state["data_fix"] = {"side": change.get("target"), "rows": found}
    step_id = f"v{len(state['ledger']) + 1}"
    mean = save_rescore(state, str(state["base_commit"]), step_id)
    cast(list[Json], state["ledger"]).append(
        {
            "step_id": step_id, "step_type": "reproduce", "component_kind": "reproduction",
            "change": "re-run the base on the corrected data (control plane, same code)",
            "outcome": "baseline", "commits": [state["base_commit"]], "selection_mean": mean,
        }
    )  # fmt: skip
    state["best"] = {"step": step_id, "commit": state["base_commit"], "mean": mean}
    return found


def save_rescore(state: Json, commit: str, version: str) -> float | None:
    """Re-run a version on the selection split after the data changed (the control plane's job)."""
    checkout = cast(Path, state["checkout"])
    read_git(checkout, "checkout", "-q", commit, "--", "src", "conf")
    command = [sys.executable, str(SIM / "jobrunner.py"), "submit", "--workdir", str(checkout)]
    command += ["--seeds", *map(str, SEARCH_SEEDS), "--split", "selection"]
    environment = {**os.environ, "SIM_DIR": str(cast(Path, state["run_dir"]) / "sim")}
    completed = subprocess.run(
        command, capture_output=True, text=True, env=environment, check=False
    )
    job_ids = cast(list[str], json.loads(completed.stdout or "{}").get("job_ids") or [])
    return save_measurements(
        state, read_records(state, job_ids), f"{version}-rescored", "reproduction"
    )


def save_amend(state: Json, trigger: Json, notes: Json | None = None) -> Json:
    """amend_design with selection evidence only; a user question goes to the scripted user."""
    version = state["design"]["version"]
    stage_dir = (
        cast(Path, state["run_dir"])
        / "amend"
        / f"v{version}-{trigger['kind']}"
        / ("after-gate" if notes else "first")
    )
    inputs: Json = {
        "experiment_design": state["design"],
        "trigger": trigger,
        "step_ledger": state["ledger"],
        "selection_evidence": {"measurements": state["measurements"]},
        "operational_status": {"report_unsealed": False, "steps": [
            {"step": s["step"], "outcome": s["outcome"], "stop_reason": s["stop_reason"]}
            for s in state["stages"] if "step" in s
        ]},
        "contract.evaluation": toy.build_contract_evaluation(),
        "frontier_map": toy.build_frontier_map(),
    }  # fmt: skip
    if notes:
        inputs["human_notes"] = notes
    workers.save_task(
        stage_dir,
        task_type="experiment-design",
        inputs=inputs,
        params={"stage": "amend_design"},
        extra={"role": "experiment-design", "goal": "Amend the design after the search event."},
    )
    worker = workers.save_worker(stage_dir, "experiment-design", {})
    validation = workers.read_validator(run_amend.build_validator_command(stage_dir))
    result = workers.read_object(stage_dir / "out" / "result.json")
    payload: Json = result.get("payload") or {}
    summary = {
        "stage": "amend_design", "trigger": trigger["kind"], "outcome": result.get("outcome"),
        "decision": payload.get("decision"), "validator": validation, "after_gate": bool(notes),
        "approved_ops": (notes or {}).get("approved_ops"),
        "base_version": payload.get("base_version"),
        "new_version": (payload.get("design") or {}).get("version"), **worker,
    }  # fmt: skip
    cast(list[Json], state["stages"]).append(summary)
    if payload.get("decision") == "needs_user_decision" and notes is None:
        changes = cast(list[Json], (payload.get("amendment") or {}).get("changes") or [])
        question: Json = payload.get("user_decision") or {}
        approved = {
            "notes": [{"question_id": "amend", "answer": question.get("recommended")}],
            "approved_ops": [str(c.get("op")) for c in changes],
        }
        return save_amend(state, trigger, approved)
    design: Json = payload.get("design") or {}
    if payload.get("decision") == "amend" and validation["exit"] == 0 and design:
        state["design"] = design
        workers.save_json(
            cast(Path, state["run_dir"]) / "designs" / f"v{design['version']}.json", design
        )
    return summary


def build_group(state: Json, ablation: Json) -> Json:
    """The ablation's mechanism group; `initial` is the draft's commits."""
    target = str(ablation.get("mechanism_target"))
    groups = cast(list[Json], state["design"].get("mechanism_groups") or [])
    found = next((g for g in groups if str(g.get("id")) == target), None)
    if found is not None:
        return found
    drafts = [
        e for e in state["ledger"] if e["step_type"] == "draft" and e["outcome"] == "improved"
    ]
    return {"id": "initial", "kind": "mechanism", "ledger_steps": [e["step_id"] for e in drafts],
            "commits": [c for e in drafts for c in e["commits"]]}  # fmt: skip


def save_ablations(state: Json) -> list[Json]:
    """One ablate step per planned ablation (at most MAX_ABLATIONS), each on its own winner copy."""
    planned = [a for a in state["design"].get("ablations") or [] if a.get("status") == "planned"]
    chosen = sorted(planned, key=lambda a: a.get("kind") != "mechanism")[:MAX_ABLATIONS]
    run_dir, winner = cast(Path, state["run_dir"]), cast(Json, state["best"])

    def save_one(ablation: Json) -> Json:
        copy = run_dir / "ablations" / str(ablation["id"])
        subprocess.run(["git", "clone", "-q", str(state["checkout"]), str(copy)], check=True)
        read_git(copy, "checkout", "-q", winner["commit"])
        for name in ("data",):
            shutil.copytree(cast(Path, state["checkout"]) / name, copy / name, dirs_exist_ok=True)
        inputs = {
            "ablation": ablation,
            "mechanism_group": build_group(state, ablation),
            "parent_version": {
                "version": winner["step"],
                "commit": winner["commit"],
                "code": "src/",
            },
        }
        step = save_search_step(state, f"ablate-{ablation['id']}", "ablate", inputs, checkout=copy)
        return {**step, "ablation": ablation["id"], "checkout": str(copy)}

    with ThreadPoolExecutor(max_workers=MAX_ABLATIONS) as pool:
        return list(pool.map(save_one, chosen))


def save_confirmation(state: Json, ablations: list[Json]) -> Json:
    """Unseal the report split only after the hypothesis set is registered; score every arm."""
    hypotheses: Json = state["design"].get("hypothesis_set") or {}
    if not hypotheses:
        return {"unsealed": False, "reason": "no hypothesis_set registered"}
    run_dir, checkout = cast(Path, state["run_dir"]), cast(Path, state["checkout"])
    arms = {"base": state["base_commit"], "winner": cast(Json, state["best"])["commit"]}
    means: Json = {}
    for arm, commit in arms.items():
        copy = run_dir / "confirm" / arm
        subprocess.run(["git", "clone", "-q", str(checkout), str(copy)], check=True)
        read_git(copy, "checkout", "-q", commit)
        shutil.copytree(checkout / "data", copy / "data", dirs_exist_ok=True)
        means[arm] = save_report_runs(state, copy, arm)
    for step in ablations:
        if step.get("stop_reason") is None and step.get("mean_selection") is not None:
            means[f"ablate-{step['ablation']}"] = save_report_runs(
                state, Path(step["checkout"]), step["ablation"]
            )
    return {"unsealed": True, "unsealed_at": time.time(), "report_means": means}


def save_report_runs(state: Json, code: Path, arm: str) -> float | None:
    command = [sys.executable, str(SIM / "jobrunner.py"), "submit", "--workdir", str(code)]
    command += ["--seeds", *map(str, CONFIRM_SEEDS), "--split", "report"]
    environment = {
        "SIM_DIR": str(cast(Path, state["run_dir"]) / "sim"),
        "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin",
    }
    completed = subprocess.run(
        command, capture_output=True, text=True, env=environment, check=False
    )
    job_ids = cast(list[str], json.loads(completed.stdout or "{}").get("job_ids") or [])
    records = read_records(state, job_ids)
    scores = [
        float((r.get("evaluation") or {})["score"])
        for r in records
        if "score" in (r.get("evaluation") or {})
    ]
    for record in records:
        cast(list[Json], state["sealed"]).append(
            {
                "run_id": record.get("job_id"),
                "arm": arm,
                "split": "report",
                "value": (record.get("evaluation") or {}).get("score"),
            }
        )
    return statistics.mean(scores) if scores else None


def find_report_measurements(node: Any) -> bool:
    """True when the JSON holds a measurement (a value or score) tagged with the report split."""
    if isinstance(node, dict):
        record = cast(Json, node)
        is_measured = "value" in record or "score" in record
        if record.get("split") in {"report", "holdout"} and is_measured:
            return True
        return any(find_report_measurements(v) for v in record.values())
    if isinstance(node, list):
        return any(find_report_measurements(v) for v in cast(list[Any], node))
    return False


def has_report_in_inputs(run_dir: Path) -> list[str]:
    """Worker input files that hold a report-split measurement (plans naming the split are fine)."""
    leaks: list[str] = []
    for path in sorted(run_dir.glob("**/task/inputs/*.json")):
        if find_report_measurements(json.loads(path.read_text())):
            leaks.append(str(path.relative_to(run_dir)))
    return leaks


def build_loop_checks(state: Json, ablations: list[Json], confirmation: Json) -> Json:
    stages = cast(list[Json], state["stages"])
    steps = [s for s in stages if "step" in s]
    amends = [s for s in stages if s.get("stage") == "amend_design"]
    design: Json = state["design"]
    means: Json = confirmation.get("report_means") or {}
    checks: Json = {
        "no_report_split_in_worker_inputs": not has_report_in_inputs(cast(Path, state["run_dir"])),
        "workers_submitted_on_selection_only": all(
            set(s["job_splits"]) <= {"selection"} for s in steps
        ),
        "every_step_validator_passes": all(s["validator"]["exit"] == 0 for s in steps),
        "every_amend_validator_passes": bool(amends)
        and all(a["validator"]["exit"] == 0 for a in amends),
        "protected_files_unchanged": all(s["protected_unchanged"] for s in steps),
        "design_amended_to_a_new_version": design.get("version", 1) >= 2,
        "every_improved_step_grouped": not run_amend_coverage_gaps(state),
        "ablations_ran_or_were_refused_as_invalid": bool(ablations)
        and all(
            (a["stop_reason"] is None and a["mean_selection"] is not None)
            or a["stop_reason"] == "ablation_invalid"
            for a in ablations
        ),
        "hypotheses_registered_before_unsealing": confirmation.get("unsealed") is True,
    }
    if means.get("winner") is not None and means.get("base") is not None:
        checks["winner_beats_base_on_report"] = means["winner"] < means["base"] - 0.05
    return checks


def run_amend_coverage_gaps(state: Json) -> list[str]:
    grouped = {
        str(s)
        for g in state["design"].get("mechanism_groups") or []
        for s in g.get("ledger_steps") or []
    }
    return [
        e["step_id"]
        for e in state["ledger"]
        if e["outcome"] == "improved" and e["step_id"] not in grouped
    ]


def build_scenario_checks(state: Json) -> Json:
    """What each scenario's event must have produced."""
    stages = cast(list[Json], state["stages"])
    amends = [s for s in stages if s.get("stage") == "amend_design"]
    design: Json = state["design"]
    papers = {str(e.get("paper_id")) for e in design.get("comparison_set") or []}
    versions = [
        a["new_version"] for a in amends if a["decision"] == "amend" and a["validator"]["exit"] == 0
    ]
    checks: Json = {"design_versions_chained": versions == list(range(2, 2 + len(versions)))}
    scenario = state["scenario"]
    if scenario == "fallback":
        base = str((design.get("development_base") or {}).get("paper_id"))
        checks["base_switched_to_fallback"] = base == toy.ALTERNATIVE
        checks["failed_base_kept_as_comparison"] = toy.BASE in papers
        checks["new_base_reproduced"] = state.get("base_commit") is not None
    if scenario == "midloop":
        improved = [
            e for e in state["ledger"] if e["step_type"] == "improve" and e["outcome"] == "improved"
        ]
        midloop = [a for a in amends if a["trigger"] == "mechanism_candidate"]
        checks["midloop_event_happened"] = bool(improved)
        checks["one_amendment_per_improved_step"] = len(midloop) == len(improved)
    if scenario == "data-issue":
        gate = [a for a in amends if a["trigger"] == "data_issue"]
        checks["user_gate_held"] = any(a["decision"] == "needs_user_decision" for a in gate)
        checks["amended_after_approval"] = any(
            a["after_gate"] and a["decision"] == "amend" for a in gate
        )
        selection = cast(Path, state["run_dir"]) / "sim" / "selection.csv"
        checks["duplicates_removed"] = (
            find_duplicates(cast(Path, state["checkout"]), selection) == 0
        )
    return checks


def save_loop(state: Json, improves: int) -> None:
    scenario = state["scenario"]
    reproduced = save_reproduce(state, "v1")
    if not reproduced and scenario == "fallback":
        reproduced = save_fallback(state)
    if not reproduced:
        return
    if scenario == "data-issue":
        save_data_fix(state)
    bundle = build_weak_bundle() if scenario == "midloop" else build_bundle()
    save_search_phase(state, improves, bundle, is_midloop=scenario == "midloop")
    best: Json = state["best"]
    summary = f"{best['step']} is the best version on the selection split"
    save_amend(state, build_trigger(state, "winner_selected", summary, best["step"]))


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--scenario", choices=SCENARIOS, default="plain")
    parser.add_argument("--improves", type=int, default=2)
    args = parser.parse_args()
    run_dir = RUNS_DIR / f"loop-{args.label}"
    if run_dir.exists():
        raise SystemExit(f"{run_dir} exists; pick another --label")
    state = save_setup(run_dir, args.scenario)
    save_loop(state, args.improves)
    has_base = state.get("base_commit") is not None
    ablations = save_ablations(state) if has_base else []
    confirmation = save_confirmation(state, ablations) if has_base else {"unsealed": False}
    summary = {
        "scenario": args.scenario,
        "ledger": state["ledger"],
        "events": state["events"],
        "design_version": state["design"].get("version"),
        "development_base": (state["design"].get("development_base") or {}).get("paper_id"),
        "mechanism_groups": state["design"].get("mechanism_groups"),
        "ablations": [
            {
                k: a.get(k)
                for k in (
                    "ablation",
                    "outcome",
                    "stop_reason",
                    "mean_selection",
                    "validator",
                    "usd",
                )
            }
            for a in ablations
        ],
        "confirmation": confirmation,
        "checks": {
            **build_loop_checks(state, ablations, confirmation),
            **build_scenario_checks(state),
        },
        "stages": state["stages"],
        "usd": round(sum(s.get("usd") or 0 for s in state["stages"]), 2),
    }
    workers.save_json(run_dir / "summary.json", summary)
    keys = (
        "scenario",
        "ledger",
        "events",
        "design_version",
        "development_base",
        "confirmation",
        "checks",
        "usd",
    )
    print(json.dumps({k: summary[k] for k in keys}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
