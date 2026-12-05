# Datasets, splits and the experimental protocol

The protocol is pre-registered: the control plane commits it before the first result, and every later
step reads it. "Lock evaluation criteria upfront to prevent unconscious metric gaming"
(AI-Research-SKILLs).

## Datasets and splits (`datasets[]`)

| Field | Meaning |
| --- | --- |
| `benchmark` | A benchmark from the contract's `benchmark_scope`, as its paper names it |
| `selection_split` | The split the campaign may look at to choose versions and tune (a validation split, or a held-in part of train) |
| `report_split` | The split the paper reports; never used for selection or tuning |
| `holdout` | The held-out data the contract's `holdout_policy` asks for, or `deferred` with the reason when the policy allows it (L2 needs no holdout) |
| `source` | Where the data and its official splits come from (paper or repository) |
| `report_independence` | `independent` (the report split is used once, at confirmation, and no decision saw it), `public_test_only` (a public test split the field already tunes on; claims are worded accordingly), or `contaminated` (a decision used it; needs a `contamination_log` entry). result-analysis and contribution-grading cap claim wording from it |

Selection and report splits must differ. When a benchmark has only a test split, carve the selection
split out of training data and say how.

## Protocol (`protocol`)

| Field | Meaning |
| --- | --- |
| `primary_metric`, `direction` | Exactly the contract's `preregistration` values |
| `seeds` | Per reported number; at least the contract's `seed_budget` |
| `minimum_effect` | The contract's minimum effect, restated against the strongest comparison |
| `gap_threshold` | Optional: `{benchmark, value, rationale}` when this campaign fixes what base-to-strongest gap counts as material; there is no global default (`baselines.md`) |
| `reproduction_tolerance` | How close a reproduced baseline must come to its published number to count as reproduced: by default within the published spread, else 2% relative; a reimplementation gets half that, and a miss is reported, never adjusted |
| `compute_matching` | What is held equal across method and baselines: steps or wall-clock, batch size, model size, inference compute |
| `tuning` | `{equal_budget: true, trials, space}`: every baseline and the method get the same tuning budget on the selection split (FR-X3) |
| `ablation_tuning` | `inherit_winner` (default: ablations keep the winner's tuned values) or `equal_budget_retune` |
| `reproduction_check` | The tiers used to decide reproduction inside the loop, in order: `val_published`, `official_checkpoint`, `sanity_only` (`amendments.md`); the test-split comparison with the published number is sealed |
| `decision_rules` | Per claim: the outcome that supports it and the outcome that refutes it, stated before any run (e.g. "C1 supported if the method beats the strongest baseline by at least the minimum effect on the report split, mean over seeds, and A1 loses at least half of the gain") |

## Cost (`cost`)

| Field | Meaning |
| --- | --- |
| `runs` | Each planned run: arm (comparison paper id, method, ablation id, or `transfer` for the delta on the strongest), benchmark, seeds, GPU-hours per seed |
| `gpu_hours_total` | The sum of GPU-hours |
| `api_usd_total` | The sum of LLM API cost, for runs whose compute is API calls (agents); 0 otherwise |
| `fits` | `true` when it fits `contract.resources`; else `false`, with the optional runs already dropped listed in `dropped` |
