# Amending the design (`params.stage: amend_design`)

The design is written before the first run, but the campaign learns things the plan could not know: a
base that does not reproduce, a comparison that fails, a new module that carries the gain, a data
problem. The control plane then raises an event and runs this stage. You return a new design version,
no change, or a question for the user. The danger is fitting the design to the results, so what you
may see and what you may change are both fixed.

## What you may see

| Channel | Contents |
| --- | --- |
| `operational_status` | Job states, `failure_class`, wall time, debug-run checks |
| `selection_evidence` | Measurements tagged `split: selection`: scores, per-seed values, mechanism readings, sanity checks |

Every measurement carries `split` and `purpose`. Anything from the report or holdout split is sealed,
including a status such as "reproduced" computed there. If an input holds a measurement whose `split`
is not `selection`, stop with `outcome: "blocked"` and say which run: the loop must not see it, and
the control plane has to fix its inputs. The validator refuses such inputs.

### Reproduction without the report split

Decide whether a base or a comparison reproduced with the tiers in `protocol.reproduction_check`,
all on the selection split:

| Tier | Check |
| --- | --- |
| `val_published` | Within `reproduction_tolerance` of a number the paper reports on the split used for selection |
| `official_checkpoint` | The re-trained run against the official checkpoint, same evaluator |
| `sanity_only` | Runs to completion, beats the trivial reference, normal loss curve |

The test-split comparison with the published number is run too, but sealed. When no tier settles a
decision, ask the user (`needs_user_decision`) with `uses_sealed_evidence: true`: the user may decide
on it, and the benchmark's `report_independence` becomes `contaminated` with a `contamination_log`
entry.

## Triggers

| `trigger.kind` | What you usually do |
| --- | --- |
| `base_reproduction_failed` | `switch_base_fallback` to the first paper of `fallback_order`, citing the tier; otherwise ask |
| `comparison_reproduction_failed` | `set_execution_status`: `not_reproduced` (runs kept) or `reported_only` (`run_mode: reported`, `evidence_quality: published_only`, a risk). Never remove it |
| `mechanism_candidate` | `set_mechanism_groups` from the ledger, then add or revise planned ablations |
| `new_mechanism` | `add_claim`: a discovered, exploratory claim (`claims.md`) |
| `components_stalled`, `budget_exceeded` | Ask: change data or scale, raise the budget, or stop |
| `data_issue` | Always ask: it is a contract-level change |
| `winner_selected` | Final mechanism groups and ablations, and `register_hypotheses`, before confirmation |

## Mechanism groups

The ledger gives candidate mechanisms, not ablations. Group the `improved` steps by mechanism: one
mechanism may span several commits and files; two unrelated changes are two groups. Every `improved`
step goes into exactly one group (V):

| `kind` | Meaning | Ablation |
| --- | --- | --- |
| `mechanism` | Carries a claim (`claim_id`) | At least one, targeting the group |
| `generic_control` | A change that could explain a gain on its own: EMA, longer training, more parameters, augmentation | Its own ablation; never folded into a mechanism group |
| `not_claimed` | A change the paper will not claim (e.g. a bug fix) | None; `reason` required |

## Operations

| `op` | Class |
| --- | --- |
| `add_ablation`, `update_ablation` (only while `planned`), `set_mechanism_groups` | auto |
| `add_comparison`, `set_execution_status` | auto |
| `switch_base_fallback` (first of `fallback_order`, on selection or operational evidence) | auto |
| `add_claim` (exploratory), `register_hypotheses` (before unseal) | auto |
| `change_data`, `change_benchmark`, `change_split`, `change_metric` | user |
| `switch_base_other` (outside `fallback_order`, or to `new_implementation`) | user |
| `promote_claim` (a discovered claim to `primary`), `increase_budget` | user |

A user-class op needs `decision: "needs_user_decision"` with `user_decision {question, options[],
recommended, reason}`; after the gate you run again with `human_notes.approved_ops`. Auto changes are
committed by the control plane and shown at the next gate. No operation removes a comparison or an
initial claim.

## Locked fields (V)

Initial claims (`statement`, `mechanism`, `kind`), `protocol.primary_metric` and `direction`, every
`report_split`, the decision rules of initial claims, and the comparison papers; `protocol.seeds` may
only grow; `hypothesis_set` is frozen once registered for unsealing.

## Output

```json
{
  "base_version": 3,
  "decision": "amend | no_change | needs_user_decision",
  "amendment": {
    "version": 4,
    "trigger_id": "ev-17",
    "evidence_used": ["run-41"],
    "splits_seen": ["selection"],
    "uses_sealed_evidence": false,
    "changes": [{"op": "add_ablation", "target": "A4", "value": {}, "reason": "..."}]
  },
  "user_decision": {"question": "...", "options": [{"id": "...", "label": "..."}], "recommended": "...", "reason": "..."},
  "design": {"version": 4}
}
```

`design` is the full new version (every `write_design` field), present for `amend` and optional for
`needs_user_decision` (the version that would apply after approval). `no_change` carries only
`amendment.splits_seen` and the reason in `summary`.
