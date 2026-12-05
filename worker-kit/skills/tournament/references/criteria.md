# The five criteria

Each criterion gets its own verdict (`X`, `Y` or `tie`), `strength` (`clear` or `slight`), reason,
evidence and best point for the losing side. Read one section, decide, then read the next. The first
two criteria measure **value** and are judged as if both directions succeed. The next two measure
**feasibility**. `risk` is kept apart, so the overall score can weigh it on its own (the weights are
TBD in `method.md`).

## 1. `significance` (value)

**Question.** If both directions succeed exactly as their hypotheses predict, which result would give
the field more valuable scientific understanding?

Weigh:
- **Reach of the problem.** How many researchers, systems or questions depend on the answer? A
  constraint the whole line of work shares outweighs one benchmark's quirk.
- **Understanding over numbers.** Does success explain why something works or fails, or does it only
  add a better score? A result that changes what people believe about a mechanism outweighs a
  comparable gain without an explanation.
- **What it unlocks.** Which follow-up work becomes possible or unnecessary if it holds?
- **Fit to the venue.** Would this venue's community see the question as central (`taste_profile`)?

Ignore: cost, probability of success, how polished the bundle is, the contribution level label.

`clear`: one direction answers a question the field's central assumption rests on, the other improves a
setting few depend on. `slight`: both matter to the same community; one reaches further.

## 2. `contribution_potential` (value)

**Question.** If both succeed, which reaches a higher, better-supported level on the Contribution
Ladder, given what refutation-scan left standing?

Weigh:
- The **re-rated level** from refutation-scan, not the generator's target level.
- How much of the delta survives the closest papers (`surviving_delta`, the closest quotes). A delta
  that survives only as a new dataset, scale or setting is not a contribution.
- **Generality**: would the mechanism hold across scales and domains (the L4 requirement), or only in
  the setting tested?
- Whether the level's required evidence is reachable within the contract's benchmarks.

Ignore: cost and probability of success. A bold L4 attempt beats a safe L2 here even if it is likely to
fail; `risk` captures the failure chance.

`clear`: different re-rated levels, or the same level with one delta visibly eroded by a quoted paper.
`slight`: same level; one has a more general mechanism.

## 3. `scientific_grounding` (feasibility)

**Question.** Which direction rests on firmer scientific reasoning?

Weigh:
- **Its own assumption.** Is the condition the mechanism needs supported by map claims with an
  experimental `basis`, or only by authors' assertions or none?
- **Mechanism plausibility.** Is there a causal story from the change to the effect, with an
  intermediate quantity that should move (`mechanism_prediction`)?
- **Rival explanations.** Are the strongest alternatives named, and can the experiment tell them apart?
- **Contradicting evidence.** Does a `contradicts` relation or a negative result in the inputs cut
  against it, and does the bundle answer it?

Ignore: how surprising the idea is. A bold idea can be well grounded; a safe one can rest on nothing.

## 4. `experiment_quality` (feasibility)

**Question.** Which direction can be tested more decisively?

Weigh, in this order:
1. **Falsifier**: is there a stated result that would show the claim wrong?
2. **Isolation**: does one ablation separate the mechanism from generic training controls and extra
   compute?
3. **Mechanism measurement**: will the run show whether the gain came for the stated reason?
4. **Information in both outcomes**: would a negative result also teach something worth recording?
5. **Cost of the experiment** relative to the contract's resources (`idea_run`): a tiebreaker only,
   never decisive between a sharp expensive experiment and a vague cheap one.

## 5. `risk` (kept apart)

**Question.** Which direction is less likely to fail or be overtaken? The verdict names the **lower-risk**
direction.

Weigh:
- **Execution**: dependencies on unavailable code, data or compute beyond the contract's resources.
- **Scientific**: how much of the hypothesis rests on an untested assumption.
- **Scoop**: concurrent papers and quick-check suspects in the refutation result; crowding of the
  opening.

A high-risk direction is not a worse direction. How risk weighs in the overall score is decided in
code; your job is only to say which of the two carries less risk and why.

## Evidence

Every verdict cites at least one field for each side, as a path into the inputs:
`direction_x.hypothesis.falsifier`, `refutation_y.surviving_delta`, `refutation_x.candidates[P3]`,
`contract.problem.hidden_assumptions[A2]`. A verdict with no cited field is invalid.
