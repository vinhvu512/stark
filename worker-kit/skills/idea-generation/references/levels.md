# Arguing a target level

The level is a claim about what the results could support if the prediction holds. refutation-scan may
lower it before execution; contribution-grading sets the real level after execution, and only that level
counts (PRD §7.1).

| Level | Contribution | Evidence the paper will need | Typical operator |
| --- | --- | --- | --- |
| L0 | Tuning, config, scale | Not a contribution; never an idea | — |
| L1 | A motivated combination of existing techniques | Per-component ablations; baselines tuned with equal effort | `merge_lines` |
| L2 | A known mechanism moved to a new domain, problem or setting | Strong baselines from the target domain; an analysis of why the transfer works | `transfer_mechanism`, lenses |
| L3 | A new mechanism or component | An ablation that isolates the mechanism; holds on a held-out evaluator and at least 2 benchmarks | `break_assumption`, `oracle_gap`, `extreme_regime`, `transfer_mechanism` with a new component |
| L4 | A new formulation or backbone change | All of L3, plus holds across scales and domains, with an explanation of why | `invert_formulation`, `unify_abstract`, `extreme_regime`, `break_assumption` |

## Minimum and aspiration

The contract's `minimum_contribution_level` is the floor; the aspiration is one level above it, at most
L4, unless `params.aspiration_level` says otherwise.

| Minimum | Aspiration | What aiming at the aspiration means |
| --- | --- | --- |
| L2 | L3 | Look for the part a transfer still lacks in the new setting: a component no covering paper has, which the ablation can isolate. A plain transfer, argued well, is a valid L2 idea |
| L3 | L4 | Look for a change in how the problem is posed; a new mechanism argued well is a valid L3 idea |
| L4 | L4 | No level above; aim at L4 |

The aspiration changes where you look, never what you claim: the level rules below and the covered
mechanism rule apply unchanged. A candidate that falls short of the aspiration but reaches the minimum
is bundled after the aspiration candidates (`SKILL.md` step 6) with no risk flag.

## Covered mechanisms

refutation-scan rates a mechanism that any paper already uses, in this problem or another one, at most
L2. Apply the same rule before you claim a level:

- For each nearest neighbour, set `mechanism_match`: `same`, `other_setting` or `different`. A suspect
  from the prior-art check whose `matches` include `mechanism` counts as covering too.
- If any neighbour or suspect covers the mechanism, the idea is L2 unless it adds a component that no
  covering paper has and the ablation can isolate. Then fill `contribution.new_component`:
  `description` (that part, in one sentence) and `absent_from` (every covering id). The validator
  rejects L3 or above over a covered mechanism without it.
- A `similar_work` flag records a doubt; it does not keep a covered mechanism at L3. Lower the level
  or name the new component.
- Moving a mechanism to KV cache from video, retrieval or compression is a transfer (L2), even when the
  map has no paper doing it in this problem.

## Writing `level_argument`

Answer three questions in at most four sentences:

1. Why is it not the level below? For L3: what part is new, rather than an existing component placed in a
   new spot? For L4: what changes in how the problem is posed, rather than in the method?
2. Which evidence from the table would the paper show, and is it affordable within the contract's
   resources?
3. Which nearest neighbour comes closest to this level, and what separates the idea from it?

## Signs of an inflated level

- The contribution list would read "we combine A and B" or "we add a module to X": L1.
- The method works only when a second new module is added: argue each module, or it is packaging.
- The only difference from the closest neighbour is the dataset, the scale or the setting: at most L2,
  and only with an analysis of why the transfer works.
- A neighbour or suspect has `mechanism_match` `same` or `other_setting` and no `new_component` is
  named: L2.
- The gain would be within the spread between recent top methods on the benchmark: the probe cannot tell
  it from noise, so the level cannot be shown.
- The argument relies on the method being "more general" without a second domain in the plan.

When you cannot decide between two levels, take the lower one and say what would justify the higher.
