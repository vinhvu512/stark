# The step ledger

The ledger is the direction's memory: one entry per earlier step, written by the control plane from
each step's protocol and the evaluator's results. Without it a search repeats itself: AutoSOTA's idea
library and MLEvolve's plateau rule exist because agents retry the same move.

## Entry fields

| Field | Meaning |
| --- | --- |
| `step_id` | The version this step produced |
| `step_type` | `reproduce`, `draft`, `repair`, `improve` or `ablate`; `ablate` entries are records only and never count toward the rules below |
| `component_kind` | The protocol's `component_kind`: one of the five structural kinds (or `reproduction`) |
| `component` | The named component the step changed, for readers (the protocol's `components_touched[0]`) |
| `change` | The protocol's one-sentence change |
| `outcome` | `improved`, `not_improved`, `failed` (implementation could not be finished) or `infrastructure`, set by the control plane from the evaluator's scores |

## Rules the validator checks (`--ledger`)

1. **No repeats of an answered change.** The planned change must not repeat a change recorded as
   `not_improved` on the same component kind: that run finished and the idea did not help.
   Rewording does not make it new; say in `prior_attempts` what differs and why it should now work.
2. **Stalled components.** When the last three answered `improve` entries on a component kind are all
   `not_improved`, that kind is stalled: the next `improve` must change another kind, or the
   step stops with `stop_reason: "component_stalled"` so kill-review sees it. This is MLEvolve's
   plateau rule and AutoSOTA's forced Leap, applied per component.
3. **Only answers count.** `infrastructure` and `failed` (the implementation could not be finished)
   are never evidence against a change (`failures.md`): retrying the same change after them is allowed,
   and they do not count toward a stall. Two `failed` entries for the same change mean the plan or the
   environment is suspect: stop with `stop_reason: "plan_or_environment_suspect"` instead of a
   third attempt.

## In the protocol

`prior_attempts` lists the ledger entries on the component kind you plan to change, each with one
line on how this change differs. Empty when there are none.
