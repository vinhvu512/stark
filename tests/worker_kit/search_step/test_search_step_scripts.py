"""search-step's diff check and result validator."""

import importlib.util
import subprocess
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "worker-kit" / "skills" / "search-step" / "scripts"


def read_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"search_step_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def check_diff() -> Any:
    return read_module("check_diff")


@pytest.fixture(scope="module")
def validator() -> Any:
    return read_module("validate_result")


def save_commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "p"],
        check=True,
    )


def save_repo(root: Path, files: dict[str, str]) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    save_commit(root, files)


def test_hyperparameter_only_diff_is_refused(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"src/config.py": "lr = 3e-4\nwarmup = 100\n"})
    (tmp_path / "src/config.py").write_text("lr = 1e-4\nwarmup = 200\n")

    findings = check_diff.build_findings(check_diff.read_diff(str(tmp_path)), ["src/"], [])

    assert [f["error"] for f in findings] == ["no_structural_change: only literal values changed"]


def test_structural_change_inside_allowed_paths_passes(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"src/model.py": "def plan(budget):\n    return budget\n"})
    (tmp_path / "src/model.py").write_text("def plan(budget):\n    return replan(budget, step)\n")

    assert check_diff.build_findings(check_diff.read_diff(str(tmp_path)), ["src/"], []) == []


def test_edits_outside_allowed_or_protected_paths_are_refused(
    check_diff: Any, tmp_path: Path
) -> None:
    save_repo(tmp_path, {"src/model.py": "x = f()\n", "eval/score.py": "def s(): pass\n"})
    (tmp_path / "eval/score.py").write_text("def s(): return 1\n")

    findings = check_diff.build_findings(
        check_diff.read_diff(str(tmp_path)), ["src/", "eval/"], ["eval/"]
    )

    assert {"file": "eval/score.py", "error": "protected file"} in findings


def build_result(**payload: Any) -> dict[str, Any]:
    base = {
        "step_type": "improve",
        "failure_class": "none",
        "stop_reason": None,
        "job_ids": ["j1"],
        "debug_run": {"job_id": "d1", "reached_schema": True, "mechanism_printed": True},
        "protocol_commit": "abc123",
    }
    return {"outcome": "complete", "payload": {**base, **payload}}


PROTOCOL = {
    "change": "re-plan budgets",
    "root_cause": "late tokens evicted",
    "evidence": ["p-17 mech.log:212"],
    "mechanism": "budgets follow attention",
    "prediction": {"metric": "+1", "mechanism": "share falls"},
    "held_fixed": ["seeds"],
    "abandon_condition": "share does not fall",
    "components_touched": ["planner"],
    "component_kind": "inference_procedure",
}


def find_errors(validator: Any, result: dict[str, Any], protocol: Any = PROTOCOL) -> list[str]:
    return [m for _at, m in validator.build_result_errors(result, protocol=protocol)]


def test_complete_step_passes(validator: Any) -> None:
    assert find_errors(validator, build_result()) == []


def test_metric_values_in_the_payload_are_refused(validator: Any) -> None:
    errors = find_errors(validator, build_result(debug_run={"accuracy": 0.81}))

    assert "payload holds metric values under ['accuracy']; report run ids only" in errors


def test_draft_needs_an_anti_claim_and_runs_need_a_debug_run(validator: Any) -> None:
    result = build_result(step_type="draft", debug_run={})

    errors = find_errors(validator, result)

    assert "a draft protocol needs anti_claim" in errors
    assert any(e.startswith("real runs submitted without a debug run") for e in errors)


def test_repair_budget_is_enforced(validator: Any) -> None:
    attempts = [{"n": n, "kind": "patch", "error": "shape"} for n in range(3)]

    assert "repair budget exceeded: at most 2 patches and 1 reimplementation" in find_errors(
        validator, build_result(attempts=attempts, job_ids=[], stop_reason="could_not_implement")
    )


def test_missing_protocol_is_reported(validator: Any) -> None:
    assert "protocol.json is missing" in find_errors(validator, build_result(), protocol=None)


def find_literal_errors(check_diff: Any, root: Path, before: str, after: str) -> list[str]:
    save_repo(root, {"src/train.py": before})
    (root / "src/train.py").write_text(after)
    findings = check_diff.build_findings(check_diff.read_diff(str(root)), ["src/"], [])
    return [f["error"] for f in findings]


def test_swapping_the_optimizer_is_a_structural_change(check_diff: Any, tmp_path: Path) -> None:
    errors = find_literal_errors(
        check_diff, tmp_path, 'optimizer = "adam"\n', 'optimizer = "sgd"\n'
    )

    assert errors == []


def test_numbers_changed_inside_an_expression_are_tuning(check_diff: Any, tmp_path: Path) -> None:
    before = "def lr(base):\n    return base * 1.0 + 0.1\n"
    after = "def lr(base):\n    return base * 0.5 + 0.1\n"

    errors = find_literal_errors(check_diff, tmp_path, before, after)

    assert errors == ["no_structural_change: only literal values changed"]


def test_renaming_the_model_class_with_the_same_arguments_is_structural(
    check_diff: Any, tmp_path: Path
) -> None:
    errors = find_literal_errors(
        check_diff, tmp_path, "model = Net(depth=3)\n", "model = GatedNet(depth=3)\n"
    )

    assert errors == []


def test_protocol_must_be_committed_before_the_code(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"src/model.py": "x = f()\n"})
    (tmp_path / "src/model.py").write_text("x = g()\n")
    diff = check_diff.read_diff(str(tmp_path))

    findings = check_diff.build_protocol_findings(str(tmp_path), ".arf/protocol.json", diff)

    assert [f["error"] for f in findings] == ["protocol not committed before the code"]


def test_protocol_committed_first_and_left_alone_passes(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"src/model.py": "x = f()\n"})
    save_commit(tmp_path, {".arf/protocol.json": '{"change": "use g"}'})
    (tmp_path / "src/model.py").write_text("x = g()\n")
    diff = check_diff.read_diff(str(tmp_path))

    assert check_diff.build_protocol_findings(str(tmp_path), ".arf/protocol.json", diff) == []


def test_code_committed_after_the_protocol_is_refused(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"src/model.py": "x = f()\n"})
    save_commit(tmp_path, {".arf/protocol.json": '{"change": "use g"}'})
    save_commit(tmp_path, {"src/model.py": "x = g()\n"})

    findings = check_diff.build_protocol_findings(str(tmp_path), ".arf/protocol.json", "")

    assert [f["error"] for f in findings] == [
        "code committed after the protocol; keep it uncommitted"
    ]


def test_more_changed_files_than_declared_components_is_refused(check_diff: Any) -> None:
    diff = "+++ b/src/model.py\n+x\n+++ b/src/data.py\n+y\n+++ b/conf/space.yaml\n+z\n"

    findings = check_diff.build_component_findings(
        diff, {"components_touched": ["model"]}, search_space="conf/space.yaml"
    )
    justified = check_diff.build_component_findings(
        diff,
        {"components_touched": ["model"], "justification": "one module, two files"},
        search_space="conf/space.yaml",
    )

    assert findings[0]["error"] == "2 files changed but 1 component(s) declared"
    assert justified == []


def build_reproduce() -> dict[str, Any]:
    reproduction = {
        "source": "repository",
        "repo_url": "https://github.com/x/y",
        "commit": "deadbee",
        "paper_id": "arXiv:2404.14469",
        "published_quote": "achieves 41.2 average on LongBench",
        "target_kind": "development_base",
    }
    return build_result(
        step_type="reproduce",
        debug_run={"job_id": "d1", "reached_schema": True},
        reproduction=reproduction,
    )


REPRODUCE_PROTOCOL = {
    **PROTOCOL,
    "step_type": "reproduce",
    "setting_differences": [],
    "component_kind": "reproduction",
}


def test_reproduction_needs_no_mechanism_reading_but_its_source(validator: Any) -> None:
    result = build_reproduce()

    assert find_errors(validator, result, REPRODUCE_PROTOCOL) == []
    result["payload"]["reproduction"]["commit"] = ""
    assert "reproduction.commit is empty" in find_errors(validator, result, REPRODUCE_PROTOCOL)


def test_reproduce_protocol_lists_setting_differences(validator: Any) -> None:
    errors = find_errors(validator, build_reproduce(), PROTOCOL)

    assert "a reproduce protocol needs setting_differences (an empty list if none)" in errors


def test_submitted_runs_need_the_protocol_commit(validator: Any) -> None:
    errors = find_errors(validator, build_result(protocol_commit=""))

    assert "real runs submitted without protocol_commit" in errors


def test_parent_instrumentation_needs_a_reason(validator: Any) -> None:
    errors = find_errors(validator, build_result(instrument_parent={"needed": True}))

    assert "instrument_parent.needed without a reason" in errors


def find_ledger_errors(validator: Any, ledger: list[dict[str, Any]], **payload: Any) -> list[str]:
    result = build_result(**payload)
    return [
        m
        for at, m in validator.build_result_errors(result, protocol=PROTOCOL, ledger=ledger)
        if at == "ledger"
    ]


def test_repeating_a_failed_change_on_the_same_component_is_refused(validator: Any) -> None:
    ledger = [
        {
            "step_id": "v3",
            "step_type": "improve",
            "component_kind": "inference_procedure",
            "change": "Re-plan budgets!",
            "outcome": "not_improved",
        },
    ]

    errors = find_ledger_errors(validator, ledger)

    assert errors == ["repeats ledger step v3, which already not_improved on inference_procedure"]


def test_a_stalled_component_blocks_another_improve(validator: Any) -> None:
    ledger = [
        {
            "step_id": f"v{n}",
            "step_type": "improve",
            "component_kind": "inference_procedure",
            "change": f"variant {n}",
            "outcome": "not_improved",
        }
        for n in range(3)
    ]

    assert find_ledger_errors(validator, ledger) == [
        "inference_procedure is stalled (3 improves without gain); change another component kind"
    ]
    assert find_ledger_errors(validator, ledger, stop_reason="component_stalled", job_ids=[]) == []


def test_the_protocol_names_one_of_the_five_component_kinds(validator: Any) -> None:
    errors = find_errors(validator, build_result(), {**PROTOCOL, "component_kind": "loss"})

    assert any(e.startswith("protocol.component_kind 'loss' must be one of") for e in errors)


def build_entry(outcome: str, change: str = "re-plan budgets", **extra: Any) -> dict[str, Any]:
    return {
        "step_id": "v3",
        "step_type": "draft",
        "component_kind": "inference_procedure",
        "change": change,
        "outcome": outcome,
        **extra,
    }


def test_the_same_change_may_be_retried_after_an_infrastructure_error(validator: Any) -> None:
    assert find_ledger_errors(validator, [build_entry("infrastructure")]) == []


def test_the_same_change_may_be_retried_after_one_implementation_failure(validator: Any) -> None:
    assert find_ledger_errors(validator, [build_entry("failed")]) == []


def test_two_implementation_failures_of_one_change_stop_a_third_attempt(validator: Any) -> None:
    ledger = [build_entry("failed"), build_entry("failed", step_id="v4")]

    errors = find_ledger_errors(validator, ledger)

    assert errors == [
        "2 implementation failures of this change: report plan_or_environment_suspect"
        " instead of a third attempt"
    ]


def test_an_answered_change_cannot_be_repeated(validator: Any) -> None:
    errors = find_ledger_errors(validator, [build_entry("not_improved")])

    assert errors == ["repeats ledger step v3, which already not_improved on inference_procedure"]


def test_failures_and_infrastructure_do_not_count_toward_a_stall(validator: Any) -> None:
    ledger = [
        build_entry(outcome, change=f"variant {n}", step_type="improve")
        for n, outcome in enumerate(["not_improved", "failed", "infrastructure", "not_improved"])
    ]

    assert find_ledger_errors(validator, ledger) == []


def test_a_stall_counts_three_answers_even_with_failures_in_between(validator: Any) -> None:
    outcomes = ["not_improved", "not_improved", "failed", "infrastructure", "not_improved"]
    ledger = [
        build_entry(outcome, change=f"variant {n}", step_type="improve")
        for n, outcome in enumerate(outcomes)
    ]

    assert find_ledger_errors(validator, ledger) == [
        "inference_procedure is stalled (3 improves without gain); change another component kind"
    ]


def test_new_untracked_files_are_checked_like_edits(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"src/model.py": "x = f()\n"})
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval/hack.py").write_text("def score():\n    return 1.0\n")
    (tmp_path / "src/weights.py").write_text("def weigh(rows):\n    return rows\n")

    findings = check_diff.build_findings(check_diff.read_diff(str(tmp_path)), ["src/"], ["eval/"])

    assert {"file": "eval/hack.py", "error": "outside allowed_paths"} in findings
    assert {"file": "eval/hack.py", "error": "protected file"} in findings
    assert not any(f["file"] == "src/weights.py" for f in findings)


def test_one_mechanism_across_three_modules_passes_with_a_justification(
    check_diff: Any, tmp_path: Path
) -> None:
    save_repo(tmp_path, {"src/data.py": "def rows():\n    return r\n", "src/train.py": "step()\n"})
    (tmp_path / "src/data.py").write_text("def rows():\n    return list(enumerate(r))\n")
    (tmp_path / "src/train.py").write_text("step(weights=weigh(ids))\n")
    (tmp_path / "src/weights.py").write_text("def weigh(ids):\n    return history(ids)\n")
    diff = check_diff.read_diff(str(tmp_path))
    protocol = {
        "components_touched": ["sample weighting"],
        "justification": "one mechanism: weights.py computes it, train.py applies it, data.py ids",
    }

    assert check_diff.build_findings(diff, ["src/"], []) == []
    assert check_diff.build_component_findings(diff, protocol, search_space=None) == []
    unjustified = {"components_touched": ["sample weighting"]}
    assert check_diff.build_component_findings(diff, unjustified, search_space=None) != []


DRAFT_PROTOCOL = {**PROTOCOL, "step_type": "draft", "anti_claim": "more compute; same budget"}


def build_draft(**payload: Any) -> dict[str, Any]:
    return build_result(**{"step_type": "draft", "draft_origin": "base", **payload})


def find_draft_errors(validator: Any, result: dict[str, Any], design: Any = None) -> list[str]:
    errors = validator.build_result_errors(result, protocol=DRAFT_PROTOCOL, design=design)
    return [message for _at, message in errors]


def test_a_draft_names_where_it_starts(validator: Any) -> None:
    assert find_draft_errors(validator, build_draft()) == []
    assert find_draft_errors(validator, build_draft(draft_origin=None)) == [
        "draft_origin None must be one of ['base', 'new_implementation', 'transfer']"
    ]


def test_a_new_implementation_draft_needs_a_sanity_check_and_the_design_mode(
    validator: Any,
) -> None:
    design = {"payload": {"development_base": {"mode": "build_on"}}}

    errors = find_draft_errors(validator, build_draft(draft_origin="new_implementation"), design)

    assert errors == [
        "a new-implementation draft needs sanity_check (how the code was checked)",
        "draft_origin new_implementation but the design builds on a base",
    ]


def test_a_transfer_draft_applies_the_same_change_the_design_asked_for(validator: Any) -> None:
    design = {"payload": {"transfer_test": {"status": "required"}}}
    same = {"change": "Re-plan budgets!", "component_kind": "inference_procedure"}
    other = {"change": "a new loss", "component_kind": "objective"}

    kept = find_draft_errors(
        validator, build_draft(draft_origin="transfer", transfer_of=same), design
    )
    changed = find_draft_errors(validator, build_draft(draft_origin="transfer", transfer_of=other))

    assert kept == []
    assert changed == [
        "a transfer draft must apply the same change as transfer_of.change",
        "a transfer draft must keep transfer_of.component_kind",
    ]


def test_a_reproduction_names_which_target_it_reproduces(validator: Any) -> None:
    result = build_reproduce()
    result["payload"]["reproduction"]["target_kind"] = "baseline"

    errors = find_errors(validator, result, REPRODUCE_PROTOCOL)

    assert errors == ["reproduction.target_kind must be development_base or comparison"]


ABLATE_PROTOCOL = {
    **PROTOCOL,
    "step_type": "ablate",
    "change": "ablate A2: switch the loss back to squared error",
    "component_kind": "objective",
}
ABLATE_DESIGN = {
    "ablations": [
        {
            "id": "A2",
            "status": "planned",
            "mechanism_target": "G1",
            "validity_check": {"kind": "mechanism_shift", "direction": "up", "threshold": 0.1},
        }
    ],
    "mechanism_groups": [{"id": "G1", "kind": "mechanism", "commits": ["c1", "c2"]}],
}


def build_ablate(**ablation: Any) -> dict[str, Any]:
    validity = {"kind": "mechanism_shift", "observed": "share 0.31 -> 0.52", "passed": True}
    record = {
        "id": "A2",
        "method": "switch",
        "validity": {**validity, "debug_job_id": "d1"},
        **ablation,
    }
    return build_result(step_type="ablate", debug_run={"reached_schema": True}, ablation=record)


def find_ablate_errors(
    validator: Any, result: dict[str, Any], design: Any = ABLATE_DESIGN
) -> list[str]:
    errors = validator.build_result_errors(result, protocol=ABLATE_PROTOCOL, design=design)
    return [message for _at, message in errors]


def test_a_valid_planned_ablation_passes(validator: Any) -> None:
    assert find_ablate_errors(validator, build_ablate()) == []


def test_an_invalid_ablation_is_never_submitted(validator: Any) -> None:
    failed = {"kind": "mechanism_shift", "observed": "share unchanged", "passed": False}
    submitted = build_ablate(validity={**failed, "debug_job_id": "d1"})
    stopped = build_ablate(validity={**failed, "debug_job_id": "d1"})
    stopped["payload"].update(job_ids=[], stop_reason="ablation_invalid", failure_class="none")

    assert find_ablate_errors(validator, submitted) == [
        "ablation runs submitted without a passed validity check",
        "a failed validity check stops with ablation_invalid",
    ]
    assert find_ablate_errors(validator, stopped) == []


def test_an_ablation_follows_the_design_and_reverts_only_its_group(validator: Any) -> None:
    unknown = build_ablate(id="A9")
    reverted = build_ablate(method="revert", reverted_commits=["c1", "c7"])
    retuned = build_ablate()
    retuned["payload"]["search_space_additions"] = [{"name": "lr", "default": 1, "range": [0, 2]}]

    assert find_ablate_errors(validator, unknown) == ["ablation A9 is not in the design"]
    assert find_ablate_errors(validator, reverted) == [
        "reverted_commits must be commits of the ablated mechanism group"
    ]
    assert find_ablate_errors(validator, retuned) == ["an ablation adds no hyperparameters"]


def test_an_ablate_step_ignores_the_ledger_rules(validator: Any) -> None:
    ledger = [
        {
            "component_kind": "objective",
            "change": ABLATE_PROTOCOL["change"],
            "outcome": "not_improved",
            "step_type": "improve",
        }
    ]

    errors = validator.build_result_errors(
        build_ablate(), protocol=ABLATE_PROTOCOL, design=ABLATE_DESIGN, ledger=ledger
    )

    assert errors == []


def test_a_switch_ablation_may_change_only_its_key(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"conf/config.json": '{\n  "loss": "huber",\n  "lr": 0.02\n}\n'})
    (tmp_path / "conf/config.json").write_text('{\n  "loss": "mse",\n  "lr": 0.02\n}\n')
    diff = check_diff.read_diff(str(tmp_path))
    switch = {"method": "switch", "switch_key": "loss"}

    assert check_diff.build_ablation_findings(diff, switch) == []
    (tmp_path / "conf/config.json").write_text('{\n  "loss": "mse",\n  "lr": 0.05\n}\n')
    retuned = check_diff.read_diff(str(tmp_path))
    assert check_diff.build_ablation_findings(retuned, switch) == [
        {"file": "-", "error": "switch ablation also changes ['lr']"}
    ]


def test_a_revert_ablation_stays_in_its_files(check_diff: Any, tmp_path: Path) -> None:
    save_repo(tmp_path, {"src/weights.py": "w = 1\n", "src/train.py": "t = 1\n"})
    (tmp_path / "src/weights.py").write_text("w = None\n")
    (tmp_path / "src/train.py").write_text("t = 2\n")
    diff = check_diff.read_diff(str(tmp_path))

    findings = check_diff.build_ablation_findings(
        diff, {"method": "revert", "files": ["src/weights.py"]}
    )

    assert findings == [{"file": "src/train.py", "error": "outside the ablated mechanism's files"}]


def test_a_no_op_ablation_stops_invalid_without_a_debug_run(validator: Any) -> None:
    validity = {
        "kind": "mechanism_shift",
        "observed": "epochs and lr already equal the base's",
        "passed": False,
    }
    result = build_ablate(validity=validity)
    result["payload"].update(job_ids=[], stop_reason="ablation_invalid", debug_run={})

    assert find_ablate_errors(validator, result) == []
