# The first draft of a new direction

A direction's first version is the shortest experiment that could refute its hypothesis: the bundle's
`cheapest_refuting_experiment`, built on the reproduced development base so that the only difference
between the two runs is the idea. Spend as little as the decision needs; more compute comes later, and
only when the control plane approves it.

1. **Refutation first, metric second.** Start from the bundle's `cheapest_refuting_experiment` and its
   decision rule. Pair the primary metric with the mechanism measurement, so the draft can fail in two
   distinguishable ways: the mechanism did not move (a strong kill signal), or it moved but the metric
   did not (the mechanism may not matter at this scale; not a kill on its own).
2. **Start where the design says** (`draft_origin`, (V)):

   | `draft_origin` | When | Starts from |
   | --- | --- | --- |
   | `base` | The design's `development_base.mode` is `build_on` | The reproduced base's checkout, which a `reproduce` step already ran under the fixed command. If none exists, stop with `blocked`: the control plane schedules it first |
   | `new_implementation` | The design's `development_base.mode` is `new_implementation` | An empty `allowed_paths`, plus the `reused_components` the design names. Run the design's `sanity_check` before the real runs and describe it in the payload's `sanity_check`; without it the comparison is not trusted |
   | `transfer` | The design's `transfer_test.status` is `required` | The reproduced strongest method's checkout. Apply the same change as `transfer_of` (same `change` and `component_kind`), adapted to that code only where its structure differs; the point is to show the gain does not depend on a weak base |

   Never compare with a number from a paper.
3. **Same command, seeds and budget as the baseline.** The comparison is compute-matched because the
   wall-clock or step budget sits in a file you may not edit.
4. **Log what helps the next decision.** Emit intermediate curves (metric and mechanism reading every N
   steps), so analysis can test whether early curves predict longer runs.
5. **The ablation that isolates the mechanism** is in the experiment design. Implement it in the same
   draft when it is a switch on the new code (a flag that turns the component off); its runs are
   scheduled by the control plane, not chosen by you.
6. **Generic controls held equal.** EMA, label smoothing, longer schedules or more parameters must be
   identical between the method and the baseline (ScientistTwo's ablation critic rejected a winner
   whose gain came from them).
