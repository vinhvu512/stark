# Records, screening tiers and summary layout

The result's shape belongs to `arf.schemas` (`arf.result.frontier-scan.v1`). This file says what each
record means. Until the schema exists, use these names; once it exists, the schema wins wherever the two
differ.

## Records

Ids: `Q1`... for review questions, `P1`... for papers, `C1`... for paper claims, `F1`... for families,
`R1`... for results, `O1`... for openings, `G1`... for gaps, `K1`... for key groups. Assumption ids come
from the contract (`A1`, `A2`...).

### `ReviewQuestion`

| Field | Meaning |
| --- | --- |
| `id`, `question` | `Q<n>` and the question, written before the first search |
| `kind` | `closest`, `sota`, `assumption`, `roots`, `concurrent` or `bar` |
| `answer` | Claim ids that answer it |
| `status` | `answered`, or `open` with the gap id that substantiates it |

### `Paper`

One per kept or excluded paper, copied from a `lit.py` record. Never type these fields by hand.

| Field | Meaning |
| --- | --- |
| `id` | `P<n>` |
| `openalex_id`, `doi`, `arxiv_id` | As printed by `lit.py`; at least one is set |
| `title`, `year`, `publication_date`, `venue`, `venue_type`, `authors` | As printed by `lit.py` |
| `cited_by_count`, `citations_per_month`, `is_retracted` | As printed by `lit.py` (arXiv records have no count) |
| `venue_class`, `venue_acronym`, `venue_evidence`, `core_rank` | As printed by `lit.py venue`; see `venues.md`. When you checked a `not found` venue yourself, say how in `venue_evidence` |
| `last_author`, `institutions`, `trusted_orgs` | As printed by `lit.py` |
| `band` | `recent`, `foundation`, `credible_preprint`, `concurrent`, `overlap` or `excluded` (see bands below) |
| `preprint_anchors` | Credible preprints only: each anchor (`source`, `code`, `result`) with its evidence |
| `own_repo` | From `lit.py repo`: repository, stars, stars per month, where the link was found |
| `result_label` | `outstanding`, `on_par`, `below` or `not_comparable` (`originality.md`), with the `ResultRow` compared against |
| `band_reason` | One line, required for every band including `excluded`, e.g. "astar ICLR 2025, 9 months", "root: cited by 6 of 14 core papers", "excluded: general model, not about the problem" |
| `contribution_level` | `L0`–`L5` (PRD §7.1) with a `level_quote` that shows it |
| `key_group` | The `K<n>` it belongs to, if any |
| `found_by` | The query id, the graph edge (`ref_of:W...`, `cites:W...`, `expand:...`), or `intake:<found_by>` for an `intake_papers` record |
| `tier` | `core`, `adjacent`, `spark` or `noise` (see screening) |
| `score` | 0 to 10 against the inclusion rubric |
| `bears_on` | `problem`, `variant`, or the assumption ids it states, relies on, tests or breaks (a list) |
| `screen_quote` | At most 30 words from the abstract that justify the tier |
| `read_depth` | `abstract` or `fulltext` |
| `status` | Update mode only: `added`, `unchanged` or `superseded` |

### `PaperClaim`

The unit of evidence. Every statement in the summary points to one or more claims.

| Field | Meaning |
| --- | --- |
| `id`, `paper` | `C<n>` and the `P<n>` it comes from |
| `statement` | What the paper does, finds or assumes, in your words |
| `quote` | Verbatim text from the paper that supports the statement |
| `locator` | `abstract`, or a section or table, e.g. `§4.2`, `Table 3` |
| `read_depth` | `abstract` or `fulltext` |

### `KeyGroup`

| Field | Meaning |
| --- | --- |
| `id`, `lead`, `author_id`, `institution` | `K<n>`, the group lead (usually a last author) and where they work |
| `papers` | Kept paper ids from this group |
| `why` | Why the group matters for this question (what it owns) |

### `MethodFamily`

| Field | Meaning |
| --- | --- |
| `id`, `name` | `F<n>` and a short name |
| `mechanism` | What the family does, described without method names |
| `root` | The foundation paper that introduced the mechanism |
| `members` | Paper ids, strongest first |
| `limits` | Where it stops working, with claim ids |
| `recent_levels` | For papers from the last 2 years at the target tier: `{paper, level: L0-L5, claim}` |
| `is_below_bar` | True when recent work is only L0 to L1 moves |

### `ResultRow`

| Field | Meaning |
| --- | --- |
| `id`, `benchmark`, `metric`, `value`, `setting` | One reported number and the setting it holds in (data split, scale, compute) |
| `paper`, `claim` | Where the number comes from; the claim's locator names the table |
| `is_plateau` | True when several recent results are within noise of each other |

### `AssumptionStatus`

One per hidden assumption in the contract.

| Field | Meaning |
| --- | --- |
| `assumption` | The contract's id |
| `relied_on_by` | Papers that take it for granted, each with a claim |
| `broken_by` | Papers that drop or test it, each with a claim; empty if none were found |
| `status` | `unbroken`, `partly broken` or `broken` |

### `Opening`

An assumption or problem variant where a contribution at the tier's level still looks possible. An
opening is not an idea and names no method.

| Field | Meaning |
| --- | --- |
| `id`, `assumption` | `O<n>` and the assumption id (or `variant`) |
| `statement` | What has not been done, in one sentence |
| `nearest_attempts` | Every kept paper, in any band, that partly breaks the assumption (all of its `broken_by` papers), and why it does not close the opening, each `{paper, why, claim}` |
| `gap` | The `Gap` record that substantiates it |
| `crowding` | Count of arXiv preprints in the last 6 months on this opening, and the closest ones |

### `Gap`

| Field | Meaning |
| --- | --- |
| `id`, `statement` | `G<n>` and the absence claim |
| `queries` | Query ids run to find counter-evidence (at least 3) |
| `forward_checked` | Papers whose citing works were checked |
| `closest` | The closest paper found and why it does not close the gap |
| `confidence` | `high`, `medium` or `low` |
| `label` | `substantiated` or `unverified` (fewer than 3 queries) |

## Payload

Every list sits directly under `payload`, with these names: `review_questions`, `papers`, `claims`,
`key_groups`, `method_families`, `result_rows`, `assumption_status`, `openings`, `gaps`. Also:
`screening_log`, `must_screen` (the ids of every candidate in `$ARF_SCRATCH/lit/must_screen.json`, the
pool `lit.py pool` computed; each has a `Paper` record, kept or `excluded` with its `band_reason`,
except candidates `lit.py` marked `auto_excluded` as known background works),
`query_ledger`, `data_cutoff`, `funnel`.
`outcome` is `complete`, `partial` or `blocked`. `scripts/validate_result.py` checks this.

## Bands

| Band | Admits | Cap | Used for |
| --- | --- | --- | --- |
| `recent` | Published in the last 24 months at an `astar`, `a`, `top_journal` or `extra_approved` venue, confirmed by `lit.py venue` | 30 | Everything: families, state of the art, bar, closest work |
| `foundation` | Older than 24 months and cited by at least 3 core papers (`lit.py roots`), or the paper that introduced a mechanism, benchmark or assumption the contract names, or first stated, tested or broke a hidden assumption. Prefer A\* and A venues and high citations | 15, plus every assumption origin | Roots of families and assumptions; never the state of the art |
| `credible_preprint` | Last `preprint_months` months, not yet confirmed at a listed venue, level L2 or above, and at least one anchor (source, code with `min_repo_stars`, or an outstanding result) | 8 | Concurrent work, crowding, idea sparks, a baseline if its own code exists; never the state of the art or the bar |
| `concurrent` | Other recent preprints overlapping the lifted problem or an opening | 8 | Scoop risk and refutation only |
| `overlap` | Any venue and age: directly addresses the lifted problem, tests or breaks a hidden assumption, reports failures of the main line, or partly closes an opening, and fits no band above | none | Must be reported; never the state of the art or the bar |
| `excluded` | Everything else, with the reason | — | Screening log only |

Within `recent`, rank by: (1) venue confirmed in proceedings over claimed; (2) key group for this question
or a trusted organization; (3) `citations_per_month`. Within `foundation`, rank by `cited_by_core`, then
`cited_by_count`, and keep the origin of each mechanism rather than its later variants. Within
`credible_preprint`, rank by source, then own-repository stars, then originality, then result.

## Screening tiers

| Tier | Meaning |
| --- | --- |
| `core` | Addresses the lifted problem or a close variant, or breaks or tests a hidden assumption |
| `adjacent` | Same mechanism in another setting, a key baseline, or a benchmark source |
| `spark` | A distant field with a transferable mechanism; keep it for idea generation |
| `noise` | Off topic, or no quote supports a higher tier |

## Summary layout (`files/summary.md`)

Every statement carries its claim ids, e.g. `[C12]`.

1. **Scope and coverage**: review questions and their status; sources, queries, rounds, titles scanned,
   abstracts read, full texts read, papers kept per band; data cutoff; gaps in coverage.
2. **Key groups**: who owns the question, with their kept papers.
3. **Roots**: the foundation papers and what each started.
4. **Method families**: per family, the mechanism, strongest papers, limits, and recent levels.
5. **State of the art**: a table per named benchmark (method, value, setting, paper), with headroom and
   plateau notes.
6. **Closest work**: a table of the papers nearest to the lifted problem (paper, what it does, how it
   differs from the problem, read depth).
7. **Assumptions**: a table of each hidden assumption, the papers that rely on it, the papers that break
   it, and its status.
8. **Convergences and disagreements**: where papers agree, and where results or claims conflict.
9. **For the target tier**: openings, with crowding; below-bar zones; the bar the venue applies now.
10. **Credible preprints, concurrent work and overlap outside the bar**: each paper, its anchors or
    reason, and which opening it threatens or informs.
11. **Open gaps**: each gap with its queries, closest paper, confidence and label.
