# Judging originality and results

Use this rubric for every paper you keep, and as a gate for preprints. Read two places, as an experienced
reviewer does: the contribution list at the end of the introduction, and the overview (framework) figure
with its caption. Most incremental papers give themselves away in one of the two. Record the
contribution level (PRD §7.1) with a quote from the contribution list.

## Signs of an incremental paper (L0 to L1)

- The contributions are "we combine A and B", "we integrate X into Y", or "we propose a plug-in module or
  loss" added to an existing method.
- The overview figure is a known pipeline (name it) with one or two new boxes, and the new boxes are
  existing components.
- Several contributions are engineering: a new training recipe, more data, a bigger model, tuned
  hyperparameters, prompt changes.
- The gain over the strongest baseline is within the spread between recent top methods on that
  benchmark, or within the reported standard deviation.
- The paper never says why the method works; it only shows that a number went up.

## Signs of an original paper (L2 to L4)

- L2: a method moved to a new domain or problem, with an analysis of why the transfer works.
- L3: a new mechanism or component whose role an ablation isolates, with an explanation of why it helps.
- L4: a new formulation of the problem, or a change of backbone, that holds across scales or domains.
- It drops or tests an assumption the field takes for granted (check the contract's hidden assumptions).
- It reports an unexpected finding that contradicts common practice, with evidence.
- Its overview figure cannot be described as an existing pipeline plus a box.

If you cannot decide between two levels, take the lower one and say why.

## Judging a result as outstanding

Compare only like with like: the same benchmark, metric, split and evaluation protocol as a `ResultRow`
from a `recent` A\* paper in your map.

| Label | Meaning |
| --- | --- |
| `outstanding` | Beats the best recent A\* result by more than the spread between the top recent methods on that benchmark (or more than the reported standard deviation, whichever is larger) |
| `on_par` | Within that spread |
| `below` | Worse than the best recent A\* result |
| `not_comparable` | Different protocol, split, compute budget or metric; say which |

A preprint's numbers are claimed, not reviewed. Write them as claims with quotes and locators, check for
ablations and several seeds, and note anything that makes the comparison unfair (more data, more compute,
tuned baselines missing). Never put a preprint's number into the state-of-the-art table.
