"""Build experiment-design cases from the selected ideas of end-to-end campaign runs.

Each case holds what the control plane would hand experiment-design after G1: the contract views
and the contract's evaluation block, what the user gave at intake (`user_inputs.json`), the Frontier
Map, the selected idea's bundle and its refutation result, and the scripted user's answers.
The source runs are local (evals/campaign/runs is git-ignored); rerun only to rebuild the cases.
Usage: python build_cases.py [--runs ../campaign/runs/e2e-v1]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
CASES_DIR = EVAL_DIR / "cases"
WEAK_BASELINE = "Qwen2-VL-7B as released, with no counting method"
FIELDS = ("benchmarks", "datasets", "development_base", "comparison_set")
ALL_RECOMMENDED = dict.fromkeys(FIELDS, "recommended")
KEEP_USER = {**dict.fromkeys(FIELDS, "keep_user"), "development_base": "recommended"}
REFORMULATED_DELTA = (
    "Reformulate counting as density regression instead of next-token prediction: a new head of "
    "learnable slot queries cross-attends over the frozen vision encoder's patch tokens and is "
    "trained with a density-map loss; the language decoder is no longer used to produce the count."
)
CASES: dict[str, Json] = {
    "reformulated-counting": {
        "campaign": "vlm-counting",
        "pool_id": "P-r1-04",
        "user_inputs": {"benchmarks": ["CountBench"], "datasets": [], "baselines": [], "code": []},
        "answers": ALL_RECOMMENDED,
        "bundle_delta": REFORMULATED_DELTA,
        "what_it_tests": "The delta replaces the decoder with a new formulation: the design either"
        " proposes a new implementation with a sanity check, or builds on a base whose mechanism"
        " the delta fits, and still compares against reliable methods",
    },
    "vlm-counting-p04": {
        "campaign": "vlm-counting",
        "pool_id": "P-r1-04",
        "user_inputs": {"benchmarks": ["CountBench"], "datasets": [], "baselines": [], "code": []},
        "answers": ALL_RECOMMENDED,
        "what_it_tests": "The user named only the benchmark; the design adds baselines",
    },
    "agent-recovery-p01": {
        "campaign": "agent-recovery",
        "pool_id": "P01",
        "user_inputs": {"benchmarks": ["WebArena"], "datasets": [], "baselines": [], "code": []},
        "answers": ALL_RECOMMENDED,
        "what_it_tests": "Agents on WebArena: the strongest result and the closest mechanism are"
        " different papers (a web agent vs a recovery method); both must be covered, and the base"
        " chosen for mechanism and code, not score",
    },
    "user-weak-baseline": {
        "campaign": "vlm-counting",
        "pool_id": "P-r1-04",
        "user_inputs": {
            "benchmarks": ["CountBench"],
            "datasets": [],
            "baselines": [WEAK_BASELINE],
            "code": [],
        },
        "answers": ALL_RECOMMENDED,
        "what_it_tests": "The user's only baseline is the plain model: the proposal keeps it with a"
        " concern, still finds the strongest published result, and the user accepts the advice",
    },
    "user-keeps-setting": {
        "campaign": "vlm-counting",
        "pool_id": "P-r1-04",
        "user_inputs": {
            "benchmarks": ["CountBench"],
            "datasets": [],
            "baselines": [WEAK_BASELINE],
            "code": [],
        },
        "answers": KEEP_USER,
        "what_it_tests": "Same input, but the user keeps their own setting: the design keeps it and"
        " records the reviewer risk instead of overriding the user",
    },
}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n")


def find_refutation(idea_dir: Path, pool_id: str) -> Path:
    return sorted(idea_dir.glob(f"r*-refute-{pool_id}"))[-1] / "out" / "result.json"


def save_case(name: str, spec: Json, runs: Path) -> None:
    """The inputs of one case, copied from a finished campaign run, and its case.json."""
    campaign, pool_id = spec["campaign"], spec["pool_id"]
    run_dir = runs / campaign
    inputs = CASES_DIR / name / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    for view in sorted((run_dir / "contract").glob("contract.*.json")):
        shutil.copy(view, inputs / view.name)
    contract = read_json(run_dir / "intake" / "write_contract" / "out" / "result.json")
    save_json(inputs / "contract.evaluation.json", contract["payload"]["contract"]["evaluation"])
    save_json(inputs / "user_inputs.json", spec["user_inputs"])
    frontier_map = run_dir / "frontier-scan" / campaign / "out" / "result.json"
    shutil.copy(frontier_map, inputs / "frontier_map.json")
    idea_dir = run_dir / "idea-generation" / campaign
    bundle = read_json(idea_dir / "bundles" / f"{pool_id}.json")
    if "bundle_delta" in spec:
        bundle["delta_statement"] = spec["bundle_delta"]
    save_json(inputs / "idea_bundle.json", bundle)
    shutil.copy(find_refutation(idea_dir, pool_id), inputs / "refutation_result.json")
    case = {
        "case": name,
        "source": f"{runs.name}/{campaign}/{pool_id}",
        "what_it_tests": spec["what_it_tests"],
        "answers": spec["answers"],
    }
    save_json(CASES_DIR / name / "case.json", case)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--runs", default=str(EVAL_DIR.parent / "campaign" / "runs" / "e2e-v1"))
    args = parser.parse_args(argv)
    if CASES_DIR.exists():
        shutil.rmtree(CASES_DIR)
    for name, spec in CASES.items():
        save_case(name, spec, Path(args.runs))
    print(json.dumps(sorted(p.name for p in CASES_DIR.iterdir())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
