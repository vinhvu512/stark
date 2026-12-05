# Quick prior-art check (step 9)

A cheap screen run once per finished bundle. It removes ideas that a short search already shows were
done, and hands everything uncertain to `refutation-scan`. It never decides that an idea is new: it has
no full texts, no citation graph and no contradiction pass, so "nothing found" here is no evidence.

## Budget

Per idea: exactly 4 searches (`--limit 10`, abstracts only) and at most 1 `get`. No `fulltext`, `refs`,
`cited-by`, `author` or `venue`; those belong to `refutation-scan`. With `k` = 3 this uses at most
15 of the 20 requests and leaves the rest for `new_sources`. Check the count with `lit.py usage` before each
idea. If the budget or an outage stops a check, set `status: "incomplete"` and move on; never retry
past the budget.

## The four queries

Write each from the bundle, never from the generator's notes. Pass `--qid` and `--kind prior_art`.

| `kind` | Built from | Example for "per-head memory budgets re-planned at every decoding step" |
| --- | --- | --- |
| `mechanism` | The mechanism in plain words, no method names | `reallocate cache memory across attention heads during decoding` |
| `cross_field` | The mechanism alone, with no word naming the problem, task, data or model family | `reallocate a fixed memory budget among parallel consumers online` |
| `terminology` | The same mechanism in another subfield's words | `dynamic resource allocation per head online token eviction` |
| `effect` | The claimed effect phrased as a published result | `adaptive per-step budgets improve long-context accuracy at fixed memory` |

Use `--sort relevance` with no venue filter and no date limit. Never sort by citations: the closest work
is often recent and lightly cited.

## Screening

Read the titles and abstracts the four searches return (about 40). Ignore papers already listed in the
bundle's `nearest_neighbours`; their difference is already argued. For every other paper, ask which
parts of the bundle its abstract matches: `problem`, `mechanism`, `effect`.

| What the abstract shows | Decision |
| --- | --- |
| Same problem and same mechanism, in a quote of at most 30 words | **Obvious duplicate.** Move the idea to `discarded[]` with `reason: "prior_art"`, `paper_id` and `quote`; resolve the paper into `new_sources[]` |
| Same mechanism in another setting, or same problem and same effect with an unclear mechanism | **Suspect.** Keep the idea; add the paper to `suspects[]`. If `matches` includes `mechanism`, lower the level to L2 or name the part it lacks in `contribution.new_component` (`levels.md`) |
| Only related | Not recorded |

When unsure between duplicate and suspect, choose suspect: a wrong kill here is final, while a suspect
is checked properly by `refutation-scan`. If an obvious duplicate removes an idea and budget remains,
bundle the next `reserve[]` candidate and check it; otherwise return
`outcome: "partial"`.

## The `prior_art_check` field

| Field | Meaning |
| --- | --- |
| `status` | `not_found_in_quick_check`, `suspected_duplicate` (at least one suspect) or `incomplete` (budget or outage) |
| `queries` | Exactly 4 `{qid, kind, text}`, one of each kind |
| `screened` | Titles read |
| `suspects` | `{id, matches, quote, why_unsure}`; `matches` lists `problem`, `mechanism`, `effect`; `id` is in `new_sources[]` |
| `gaps` | Any `gap` record from `lit.py` during the check |

`status` never says more than what was searched. Do not rewrite the delta to dodge a suspect: the bundle
goes to `refutation-scan` as it was checked.

## What `refutation-scan` does with it

It reads `suspects[]` as its first candidates and does not rerun the four queries verbatim. It treats
`not_found_in_quick_check` as no evidence either way, and still runs its full search, graph moves and
full-text reads.
