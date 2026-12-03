# Components, labels and verdicts

## Components (step 2)

A delta is new only if the combination of its parts is new. Split it into the parts a paper could match,
3 to 5 in all.

| Component | Write it as | Always? |
| --- | --- | --- |
| `problem` | The problem and setting the idea addresses | yes |
| `mechanism` | What the method does, without method names | yes |
| `claimed_effect` | The predicted effect and the quantity it moves | yes |
| `evaluation` | The benchmark, metric and comparison that would show it | when the delta depends on it |
| `dropped_assumption` | The assumption the idea drops and what replaces it | `break_assumption`, `invert_formulation` |
| `source_mapping` | The source mechanism and its structural mapping to the target | `transfer_mechanism` |

## Candidate labels (steps 5–6)

One label per candidate and component, each with a quote and its locator.

| Label | Meaning |
| --- | --- |
| `same` | The candidate states this component in substance, possibly under other names |
| `subsumes` | The candidate's version is more general and covers this component |
| `same_mechanism_other_setting` | Same mechanism, applied to a different problem, data or scale |
| `related` | Similar aim or family, different in substance; say how |
| `contradicts_effect` | The candidate reports a result against the claimed effect |
| `no_evidence` | The candidate does not address this component |

Read the method before labelling `same`: abstracts describe aims, not mechanisms.

## Observation verdict on the hypothesis (step 7)

| Verdict | Meaning |
| --- | --- |
| `already_explained` | Existing results already predict and explain the claimed effect |
| `other_explanations_more_likely` | A rival explanation (tuning, compute, generic controls, leakage) better explains the expected gain |
| `missing_piece` | The idea explains something the literature leaves open |
| `neutral` | The literature neither supports nor undercuts the hypothesis |
| `disproved` | Published experiments contradict the claimed effect |

## Verdict rules (step 9)

Apply the rules in this order; the first that holds decides.

1. **`INSUFFICIENT_SEARCH`** when fewer than `min_screened` candidates were screened, fewer than
   `min_fulltext` read in full, a component has fewer than 3 queries, the main source (OpenAlex) failed,
   or a paper behind the verdict did not resolve with `lit.py verify`. This is never a pass: the control
   plane retries once with more budget, then escalates.
2. **`REFUTED`** when one named paper is labelled `same` or `subsumes` on both `problem` and `mechanism`,
   and is not contradicted on `claimed_effect`; for `break_assumption`, also on `dropped_assumption`. The
   result names the paper and quotes it from its method or results (not only the abstract). If the
   paper is a concurrent preprint (newer than the frontier scan's data cutoff), say so: it is still a
   refutation of novelty, and the control plane decides between repositioning and stopping.
3. **`DELTA_THIN`** when the mechanism is covered (`same`, `subsumes` or `same_mechanism_other_setting`
   on `mechanism` in some paper) and what remains of the delta is only a setting, a dataset, a scale, a
   combination of covered parts, or a dropped assumption that another paper already dropped for a
   neighbouring problem. Also when the observation verdict is `already_explained` or `disproved`.
   Re-rate the level (below). When the bundle names `contribution.new_component`, judge it as part of
   `mechanism`: if every paper read labels it only `related` or `no_evidence`, the mechanism is not
   covered and rule 4 applies.
4. **`DELTA_HOLDS`** otherwise. The result must name the 3 closest papers, state the surviving delta in
   one sentence a reviewer could check against them, and include the steelman.

When torn between two verdicts, choose the one that asks for more evidence before a pass, without
killing on doubt: between `DELTA_HOLDS` and `DELTA_THIN`, choose `DELTA_THIN`; between `DELTA_THIN` and
`REFUTED`, choose `DELTA_THIN` and name the candidate. A kill cannot be undone, and a thin delta still
gets a cheap probe if it stays above the bar.

## Re-rating the level

`rerated_level` is never above the bundle's `target_level`.

| What the search found | Re-rated level |
| --- | --- |
| Nothing covers the mechanism; the delta holds | The target level, unless the steelman shows a lower one |
| The mechanism exists elsewhere; the idea moves it to this problem with an analysis of why | At most L2 |
| The idea combines covered parts with no new interaction mechanism | L1 |
| The difference is only data, scale, tuning or setting without analysis | L0 |
| Refuted | The level of what remains, usually L0 or L1 |

If `rerated_level` falls below the contract's `minimum_contribution_level`, say so in the summary: the
control plane stops the direction (PRD FR-N6).

## The steelman (step 8)

Write, in at most 5 sentences, the strongest case that the closest candidate already does this idea, as
its authors would make it. Then give a point-by-point answer, each point citing a quote. A `DELTA_HOLDS`
verdict whose steelman is weak because the search was weak is an `INSUFFICIENT_SEARCH`.
