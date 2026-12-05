# Ablations

An ablation is a run that removes or replaces one part, so the gain can be attributed. ScientistTwo's
ablation critic rejected a winner whose gain "was primarily driven by general training controls (EMA and
label smoothing) rather than the multi-core architectural innovation itself"; ablations are how a design
prevents that verdict.

## Required ablations

| `kind` | What it removes or changes | Required when |
| --- | --- | --- |
| `mechanism` | The component that carries the claimed mechanism (the bundle's `ablation_that_isolates_mechanism`), everything else equal | Always |
| `generic_control` | One control that could explain the gain on its own: parameter count, training length, EMA, label smoothing, data augmentation, extra compute at inference | One per control the method adds or changes |
| `component` | Each separable component, when the method has more than one | The method has two or more new parts (L1 needs per-component ablations) |
| `second_benchmark` | Not an ablation but a required run: the method and the strongest baseline on a second benchmark | Level L3 or above |
| `transfer_analysis` | A measurement of why the transfer works in the new setting (the mechanism reading under both settings) | Level L2 transfers |

## For each ablation

| Field | Meaning |
| --- | --- |
| `id` | `A1`, `A2`, ... |
| `kind` | One of the kinds above |
| `claim_id` | The claim it supports or refutes |
| `mechanism_target` | `initial` (the bundle's mechanism) or a `mechanism_groups` id (`amendments.md`) |
| `intervention` | `{type: disable\|replace\|revert\|remove_control, description}`: what is removed or replaced, in one sentence |
| `validity_check` | How search-step proves, on its debug run, that the intervention removed or replaced the mechanism (below) |
| `expected_observation` | What the claim predicts (e.g. "the gain disappears; the share returns toward the base's") |
| `interpretation_rule` | How result-analysis reads the outcome, stated now: e.g. "supports C1 if at least half the gain is lost, mean over seeds" |
| `status` | `planned`, `run` or `invalid` (search-step found the intervention did not work) |
| `optional` | `true` only for runs that may be dropped when over budget; `mechanism` ablations are never optional |

## Validity check (`validity_check`)

Chosen for the intervention; nothing requires a return to the parent's level.

| `kind` | Passes when | Fields |
| --- | --- | --- |
| `component_inactive` | An instrumented counter or the bypass path shows the module did not run, or its output is the declared null | `criterion` |
| `mechanism_shift` | The mechanism reading moves the declared way, by at least the threshold, against the winner | `criterion`, `direction`, `threshold` |
| `replacement_matched` | The replacement matches the original's compute and parameter count | `criterion`, `tolerance` |
| `structural` | The diff or config proves the intervention (EMA off, smoothing off) | `criterion` |

## Ablations after the search

Ablations planned at `write_design` target the bundle's mechanism. After the search, the winner may
hold more: `amend_design` groups the ledger's `improved` steps into mechanism groups and gives every
`mechanism` and `generic_control` group its own ablation (`amendments.md`). The ablations keep the
winner's tuned values (`protocol.ablation_tuning: inherit_winner`).
