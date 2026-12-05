# Instrumenting the mechanism

The idea bundle says what quantity the mechanism should move (`hypothesis.mechanism_prediction`): "if
the idea says it reduces X, measure X" (system design §4.3). No surveyed system instruments the claimed
mechanism; without it a gain cannot be attributed, and the integrity audit cannot check that the paper's
explanation is what happened. A `reproduce` step logs no mechanism; it adds only the shared hook the
later drafts will fill.

## Rules

1. **Name one primary mechanism reading** and at most two secondary ones in the protocol, each with the
   predicted direction.
2. **Shared code path.** Put the measurement where both the parent (or baseline) and the child execute
   it, under the same seeds, so the comparison is like for like. If the parent cannot compute it (the
   quantity does not exist there), log the closest defined counterpart and say so.
3. **The parent is re-run, never edited.** A version that produced an answer is frozen. When the
   parent's runs do not carry the reading, set the payload's `instrument_parent` to
   `{"needed": true, "reason": "..."}`: the control plane re-runs the parent's code with the new
   measurement hook, as its own job under the same seeds, and charges it to this direction. The hook
   must not change what the parent computes.
4. **Structured channel.** Emit one JSON line per reading on stdout:

   ```text
   ARF_METRIC {"kind": "mechanism", "name": "late_attended_evicted_share", "value": 0.31, "step": 500, "seed": 1}
   ```

   The job runner collects these lines; you never copy their values into your result.
5. **Cheap.** The measurement must cost under 5% of the run's time; sample steps or batches if needed,
   and say how in the protocol.
6. **Diagnostic, not a score.** It informs kill-review and the paper's analysis, and the integrity audit
   re-checks it. It is never optimised.

## Examples

| Mechanism claim | Reading |
| --- | --- |
| Keeps tokens that later queries need | Share of evicted tokens that receive attention above a threshold later |
| Reduces gradient interference between tasks | Cosine similarity of per-task gradients on shared parameters |
| Stops attention-logit growth that causes loss spikes | Max attention logit per head per step |
