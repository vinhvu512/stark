"""The toy campaign's upstream artefacts: contract excerpt, Frontier Map stub and design version 1.

The campaign is the simulated robust-regression task of evals/search-step/sim: least squares is the
base and strongest result, a modular SGD release is a second method family, and the idea is a loss
with a bounded gradient. Version 1 passes every write_design rule of experiment-design, so the
amendments and the loop start from a design the skill itself would accept.
"""

from __future__ import annotations

from typing import Any

Json = dict[str, Any]
BENCHMARK = "toy robust regression"
BASE, ALTERNATIVE = "toy-ls", "toy-modular-sgd"
BASELINE_REPO = "{BASELINE_REPO}"


def build_contract_evaluation() -> Json:
    return {
        "mode": "benchmark",
        "benchmark_scope": [{"name": BENCHMARK}],
        "evaluator": "RMSE of the saved linear model on a clean split, scored by the evaluator",
        "holdout_policy": "deferred: L2 needs no holdout",
        "preregistration": {"primary_metric": "rmse", "direction": "lower", "seed_budget": 3},
    }


def build_frontier_map() -> Json:
    return {
        "payload": {
            "papers": [{"id": BASE}, {"id": ALTERNATIVE}],
            "result_rows": [
                {"paper": BASE, "benchmark": BENCHMARK, "metric": "rmse", "value": 0.45},
                {"paper": ALTERNATIVE, "benchmark": BENCHMARK, "metric": "rmse", "value": 0.44},
            ],
            "method_families": [
                {"id": "F1", "members": [BASE]},
                {"id": "F2", "members": [ALTERNATIVE]},
            ],
        }
    }


def build_assessment() -> Json:
    return {
        "mechanism_compatibility": {
            "level": "same_module",
            "evidence": "the loss is one function, residual_gradient, that the delta replaces",
        },
        "delta_feasibility": {
            "insertion_points": ["src/main.py:residual_gradient"],
            "evidence": "a single function; the training loop already calls it per sample",
        },
        "reproducibility": {
            "published": {
                "quote": "least squares reaches RMSE 0.45 on the clean test split",
                "locator": "README",
                "setting": "200 epochs, lr 0.02, batch 32",
            },
            "evidence": "train.py and its README command reproduce the quoted setting",
        },
        "code_quality": {"evidence": "one script, configuration by command-line flags"},
        "license": {"name": "MIT", "permits_use": True, "evidence": "README states MIT"},
    }


def build_comparisons() -> list[Json]:
    published = {
        BASE: "least squares reaches RMSE 0.45 on the clean test split",
        ALTERNATIVE: "modular SGD reaches RMSE 0.44 on the clean test split",
    }
    roles = {BASE: ["development_base", "strongest", "closest"], ALTERNATIVE: ["alternative"]}
    return [
        {
            "paper_id": paper,
            "roles": roles[paper],
            "benchmarks": [BENCHMARK],
            "run_mode": "rerun",
            "why": "the base and its strongest published result"
            if paper == BASE
            else "a second method family",
            "published": {"quote": published[paper], "locator": "README", "setting": "200 epochs"},
            "code": {"repo_url": BASELINE_REPO if paper == BASE else "internal", "official": True},
            "reproduction_risk": "none known",
            "execution_status": "planned",
        }
        for paper in (BASE, ALTERNATIVE)
    ]


def build_ablation(ablation_id: str, kind: str, **fields: Any) -> Json:
    return {
        "id": ablation_id,
        "kind": kind,
        "claim_id": "C1",
        "mechanism_target": "initial",
        "status": "planned",
        **fields,
    }


def build_ablations() -> list[Json]:
    mechanism = build_ablation(
        "A1",
        "mechanism",
        intervention={"type": "replace", "description": "the bounded loss back to squared error"},
        validity_check={
            "kind": "mechanism_shift",
            "criterion": "top_decile_gradient_share against the winner's",
            "direction": "up",
            "threshold": 0.05,
        },
        expected_observation="the gain over least squares disappears; the share rises",
        interpretation_rule="supports C1 if at least half the gain is lost, mean over seeds",
    )
    control = build_ablation(
        "A2",
        "generic_control",
        intervention={"type": "remove_control", "description": "epochs and lr as least squares"},
        validity_check={"kind": "structural", "criterion": "config equals the base's"},
        expected_observation="the gain stays: it is not from longer training",
        interpretation_rule="the anti-claim is ruled out if the gain stays within noise",
    )
    return [mechanism, control]


def build_design_v1() -> Json:
    """Design version 1, as write_design would return it for the toy campaign."""
    decisions = [
        {"question_id": f"Q-{f}", "field": f, "answer": "agent", "source": "agent"}
        for f in ("benchmarks", "datasets", "development_base", "comparison_set")
    ]
    return {
        "version": 1,
        "decisions": decisions,
        "claims": [
            {
                "id": "C1",
                "kind": "primary",
                "statement": "A bounded-gradient loss lowers clean RMSE when 10% of targets are"
                " outliers",
                "mechanism": "top_decile_gradient_share: gradient share of the 10% largest"
                " residuals",
                "evidence_needed": "lower mean RMSE than least squares over 3 seeds",
                "origin": "initial",
                "status": "confirmatory",
            }
        ],
        "anti_claim": {"statement": "the gain comes from longer training", "ruled_out_by": "A2"},
        "development_base": {
            "mode": "build_on",
            "paper_id": BASE,
            "code": {"repo_url": BASELINE_REPO, "commit": "HEAD", "license": "MIT"},
            "assessment": build_assessment(),
            "candidates_considered": [
                {"paper_id": ALTERNATIVE, "rejected_because": "its loss is split over modules"}
            ],
            "fallback_order": [ALTERNATIVE],
        },
        "comparison_set": build_comparisons(),
        "role_waivers": [],
        "sota_gap": [],
        "transfer_test": {"status": "not_needed"},
        "datasets": [
            {
                "benchmark": BENCHMARK,
                "selection_split": "selection.csv: 200 clean rows, held by the evaluator",
                "report_split": "test.csv: 200 clean rows, sealed until confirmation",
                "holdout": "deferred: L2 needs no holdout",
                "source": "evals/search-step/sim/toydata.py",
                "report_independence": "independent",
            }
        ],
        "ablations": build_ablations(),
        "protocol": {
            "primary_metric": "rmse",
            "direction": "lower",
            "seeds": 3,
            "minimum_effect": "0.05 RMSE below least squares",
            "reproduction_tolerance": "within 10% relative",
            "compute_matching": "same epochs, batch and data",
            "tuning": {"equal_budget": True, "trials": 0},
            "decision_rules": [
                {"claim": "C1", "supports": "mean RMSE below least squares by 0.05", "refutes": "-"}
            ],
            "ablation_tuning": "inherit_winner",
            "reproduction_check": ["sanity_only"],
        },
        "cost": {"runs": [{"arm": "method"}], "gpu_hours_total": 0, "fits": True},
        "risks": [],
        "gaps": [],
        "new_sources": [],
    }
