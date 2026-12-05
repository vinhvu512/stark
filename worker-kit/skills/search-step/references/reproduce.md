# Reproducing the base or a comparison (`step_type: reproduce`)

Every comparison in a campaign is against a baseline that ran on the same evaluator, under the same
command and seeds, as the method. A number copied from a paper is never a re-run: ScientistOne's
"ESTIMATED" baselines and AI-Researcher's literature numbers made their comparisons meaningless.

The `target` input says what you reproduce:

| `target.kind` | What the run becomes |
| --- | --- |
| `development_base` | The first version of the campaign's code: every direction's draft builds on it |
| `comparison` | A stand-alone run of one comparison-set entry, compared in the tables; nothing builds on it, except a transfer draft when the design requires one |

An entry with `run_mode: "reported"` is never sent to you: its published number is cited as such.

## What you get and what you do

The target names one entry from the experiment design: the repository and commit, the published result
as a quote with its table or figure, and the setting it was reported in (model size, data, steps).
experiment-design chose it; you never swap it for another. Record `reproduction.target_kind`.

1. Clone the repository at the named commit into `allowed_paths`; record the URL and commit.
2. Write the protocol (`protocol.md`) with `change: "reproduce <paper id>"`, the published quote as
   `evidence`, `held_fixed` (the evaluator, split, seeds and command), and every setting you cannot
   match in `setting_differences` (for example fewer steps because of the step budget).
3. Add only an adapter: the entry point the fixed run command calls, the output schema the job runner
   reads, and the hooks that log intermediate curves. Change no part of the method, its loss or its
   hyperparameters; the defaults are the paper's.
4. Debug run, then submit with the contract's seeds. The control plane compares the evaluator's score
   with the published one, within the tolerance in the experiment design, and records the target as
   `reproduced` or `not_reproduced`. You never make that call.

## When there is no runnable code

| Situation | What you do |
| --- | --- |
| No public code, or the code does not run after the repair budget | Stop with `stop_reason: "baseline_unavailable"` and say why. For the base, the control plane moves to the next paper in the design's `development_base.fallback_order`; for a comparison, experiment-design picks a replacement or approves a reimplementation |
| A reimplementation is approved (`target.run_mode: "reimplement"`) | Implement from the paper's method section, cite each component's source sentence in the protocol's `evidence`, and set `reproduction.source: "reimplementation"`; the tolerance is stricter, and a miss is reported, never adjusted |
| Weights or data the paper used are not available | Stop with `baseline_unavailable`; never substitute synthetic data |
