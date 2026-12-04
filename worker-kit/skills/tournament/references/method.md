# Where each rule comes from, and what happens after the match

"[Dnn]" is ARF skill-definition doc nn (`skill_definitions/`); "[PRD]" is PRD v0.2.

## Rules and their evidence

| Rule | Evidence |
| --- | --- |
| Pairwise, not absolute scores | Absolute LLM scores are uncalibrated across batches; Elo/BTL over pairwise outcomes is the best-supported ranking in the corpus (Co-Scientist, Robin, EvoScientist: Elo "can produce a stable ranking under noisy judgments without requiring calibrated absolute scores") [D03 §6.4, D07 §3.9] |
| Both orders, fresh contexts; disagreement is a tie | Co-Scientist measured "second player advantage" with a simple prompt over 2,000 matches, using 2 AB and 2 BA predictions per pair [D03 §3.15]; [D03 §6.4] match protocol; ARF-21 done-when: the verdict holds when the pair swaps places |
| Debate prompt for top pairs | Co-Scientist: the debate prompt "almost eliminated this bias" and was "significantly more effective when comparing high Elo rating top ideas" [D03 §3.15] |
| One verdict per criterion from the judge; the overall score is computed in code | Team decision (2026-12-02): the MVP runs the eligible idea with the highest overall score, and keeps per-criterion scores to show why it won; a judge asked for one overall verdict is pulled by position and length (Co-Scientist's second-player advantage [D03 §3.15]) |
| `significance` separate from `contribution_potential` | Team decision: a new mechanism can answer an unimportant question; the ladder measures the kind of change, significance the value of what is learned |
| Value judged as if both succeed; risk kept apart | Team decision: ranking by success probability and cheap probes selects safe, incremental work; [PRD] §3.4 (single-number objectives drift to tuning) |
| Novelty not judged here; refutation verdict as evidence | "The tournament allocates probe slots; it does not certify novelty" [D03 §6.4] (in the MVP: which idea runs); Co-Scientist's Reflection agent without search rated known ideas novel (6.14 vs 2.38 with search) [D03 §3.15] |
| Ignore embedded scores | Co-Scientist: "Disregard these scores … they may not be directly comparable across reviews" [D03 §3.15] |
| Evidence path per verdict, best point for the loser | K-Dense `scholar-evaluation`: each rating carries evidence ids, and raters "document disagreement" [D07 §3.7]; a verdict without evidence cannot be audited |
| Strict parsing; an unparsable verdict is rerun, never a default winner | AutoResearchClaw scores all candidates in one prompt and defaults to candidate 0; Robin always presents the lower index first [D03 §5.2 item 7] |
| Information in both outcomes inside experiment quality | [D03 §6.4] draft criterion "information value" |

## What the control plane does with the verdicts

This is control-plane code (DirectionAllocator, ARF-16), not part of the worker. A reference
implementation lives in `evals/tournament/aggregate.py`.

1. **Combine the two orders.** Per criterion, a side wins the match only if both orders name it;
   otherwise the match is a tie flagged `position_inconsistent`. Track each judge's inconsistency
   rate; above about 20%, switch to the debate prompt or another judge.
2. **Rate per criterion.** Fit Bradley–Terry per criterion (order-independent), with bootstrap
   intervals. New ideas added to the pool after a kill start at the pool mean and are matched against
   the existing ideas; earlier verdicts are kept.
3. **Overall score.** Combine the five per-criterion ratings into one overall score per idea.
   **TBD:** the formula, the weights (including how `risk` counts), and how close scores are handled
   (for example overlapping intervals). Until decided, the overall score is an input to the reference
   code, never computed by it.
4. **Eligibility.** An idea is eligible when its refutation verdict is `DELTA_HOLDS`, or `DELTA_THIN`
   with a re-rated level at or above `minimum_contribution_level`, and it has not been run or killed.
5. **Selection.** Run the eligible idea with the highest overall score. Record every eligible idea's
   overall score and per-criterion ratings, so the reason the winner won can be read off.
6. **Matchmaking.** Swiss rounds pairing similar ratings; debate prompt for the top pairs.
