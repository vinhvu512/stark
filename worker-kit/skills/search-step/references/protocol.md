# The step protocol

"Protocol commits MUST precede result commits. The git history is your lightweight pre-registration"
(AI-Research-SKILLs). Write `.arf/protocol.json` in the checkout, commit it alone, and only then edit
code. `scripts/check_diff.py --protocol-path .arf/protocol.json` refuses a diff when the protocol was
not committed first, or when the uncommitted changes edit the protocol again. Copy the committed file
to `$ARF_OUT/protocol.json` and its commit hash to the payload's `protocol_commit`.

| Field | Meaning |
| --- | --- |
| `step_type` | `reproduce`, `draft`, `repair` or `improve` |
| `change` | The single change, in one sentence, naming the component (architecture, objective, data pipeline, training algorithm or inference procedure); `reproduce <baseline>` for a reproduction |
| `root_cause` | `improve`: what limits the parent, with evidence; `repair`: the failure; `draft`: the bundle's hypothesis; `reproduce`: the baseline the design names |
| `evidence` | Log lines, per-seed results or mechanism readings of the parent, by run id and line; for `reproduce`, the published quote with its table or figure |
| `mechanism` | Why this change should help, as a causal chain from the change to the effect; for `reproduce`, `none` |
| `prediction.metric` | Direction and rough size on the primary metric against the parent (the baseline for a draft); for `reproduce`, "matches the published result within the design's tolerance" |
| `prediction.mechanism` | Direction of the mechanism measurement (`instrumentation.md`); for `reproduce`, `none` |
| `held_fixed` | Seeds, split, run command, evaluator, environment, and the tuned hyperparameter values in force |
| `abandon_condition` | The outcome after which this line of change stops: e.g. "the mechanism reading does not move on 2 of 3 seeds" |
| `anti_claim` | `draft` only: the cheapest alternative explanation of a gain, and how this run rules it out |
| `component_kind` | Exactly one of `architecture`, `objective`, `data_pipeline`, `training_algorithm`, `inference_procedure` (`reproduction` for a reproduce step); the ledger rules match on it, so naming a component differently never makes a change new (V) |
| `components_touched` | Named components the diff will change; more than one needs `justification` |
| `prior_attempts` | Ledger entries on the same component kind, each with how this change differs (`ledger.md`); empty when there are none |
| `setting_differences` | `reproduce` only: every way the run differs from the published setting, with the reason |

## Example (`improve`)

```json
{
  "step_type": "improve",
  "change": "Re-plan per-head cache budgets every 64 decoding steps instead of once after prefill (inference procedure).",
  "root_cause": "The parent's retrieval heads lose tokens they attend to later in generation.",
  "evidence": ["run p-17 seed 1: 31% of evicted tokens receive >1% attention after step 500 (mech.log:212)"],
  "mechanism": "Budgets that follow attention keep tokens later queries need, so fewer needed tokens are evicted.",
  "prediction": {"metric": "+0.5 to +1.5 LongBench average vs parent", "mechanism": "late-attended evicted share falls below 15%"},
  "held_fixed": ["seeds 1-3", "LongBench subset v1", "run.sh", "evaluator hash", "budget=512, window=32"],
  "abandon_condition": "late-attended evicted share does not fall on 2 of 3 seeds",
  "component_kind": "inference_procedure",
  "components_touched": ["budget planner"],
  "prior_attempts": [{"step_id": "v4", "change": "fixed per-head budgets from prefill attention", "differs": "re-plans during decoding instead of once"}]
}
```

Two outcomes are informative and must be distinguishable: the mechanism did not move (the change did
not do what it claims), or it moved but the metric did not (the mechanism may not matter at this
scale).
