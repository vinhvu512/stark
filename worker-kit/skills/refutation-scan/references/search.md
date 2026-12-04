# How to search for a refutation

The paper that refutes an idea usually does not use the idea's words. PRD §15.1 describes the typical
miss: the closest work was a workshop paper under different terminology, found later by a reviewer. The
search is built to find that paper.

## Query patterns per component (step 4)

At least 3 per component, 3 to 6 words each, at most 60% of words shared with earlier queries. Pass
`--kind refutation` and a `--qid` such as `K2-Q3`.

| Pattern | How to write it | Example for "per-head memory budgets that move during generation" |
| --- | --- | --- |
| Name-free mechanism | What the mechanism does, in plain words | "reallocate cache budget during decoding" |
| Other-field vocabulary | The same mechanism as another subfield names it (2 variants) | "dynamic memory allocation attention heads", "adaptive buffer allocation streaming" |
| Setting-specific | The mechanism plus the contract's setting | "long context generation budget allocation" |
| Effect as a result | The claimed effect stated as a finding | "head budget adaptation improves long context" |
| Inverse | The negative version of the effect | "uniform budget sufficient long context" |
| Newest | One of the above with `--source arxiv --sort date --since <recent_months ago>` | |

For `transfer_mechanism`, add one query in the source field's vocabulary: if the source field already
applied the mechanism to this kind of problem, the transfer is not new. For `break_assumption`, add one
query phrased as "<problem> without <assumption>".

Do not use `--venues`: refutation counts every venue, workshops and preprints included. Do not sort by
citations.

## Graph moves

1. `cited-by <neighbour> --query "<mechanism words>" --since <neighbour year>` for each nearest
   neighbour in the bundle and the 3 closest in the map. A later paper that already made the move cites
   the paper it builds on.
2. `refs <strongest candidate>`: its own related work names what it builds on and what it competes with.
3. `author <group lead id> --since <24 months ago> --query "<mechanism words>"` for the group leads
   behind the nearest neighbours: the people closest to the idea are the most likely to have done it.
4. In `recheck` mode, start from `params.trigger_ids`: read each trigger paper first, then rerun the
   watch queries saved by the last scan.

## Reading

- Screen from abstracts; read the full text of the 3 to 6 strongest candidates, method section first.
- Record each label with a quote and a locator (`abstract`, `§3.2`, `Table 2`).
- A candidate's limitations and future-work paragraphs often state the idea as an open problem: quote
  them as `related`, not `same`, and note them as support for the delta.

## The search boundary

The verdict is only as strong as the search behind it. Record, in `search_boundary`:

- every query with its component, source, filters and hit count (copy the `lit.py` ledger);
- the sources searched and the ones not searched (OpenReview, Semantic Scholar without a key);
- the date range and the frontier scan's data cutoff;
- counts: titles screened, abstracts read, full texts read, candidates labelled;
- every outage, budget stop and breaker stop.

The result states what was searched, never that nothing exists: "not located within the documented
search boundary".
