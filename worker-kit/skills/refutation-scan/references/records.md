# Output records

The result's shape belongs to `arf.schemas` (`arf.result.refutation-scan.v1`). This file says what each
field means. Until the schema exists, use these names; `scripts/validate_result.py` checks the rules
marked (V).

## `payload`

| Field | Meaning |
| --- | --- |
| `verdict` | `REFUTED`, `DELTA_THIN`, `DELTA_HOLDS` or `INSUFFICIENT_SEARCH` (V) |
| `rerated_level` | `L0`–`L4`, never above the bundle's `target_level` (V) |
| `delta_restated` | The delta in your words, without method names |
| `surviving_delta` | `DELTA_HOLDS` and `DELTA_THIN`: one sentence a reviewer could check against the named papers (V) |
| `refuting_paper`, `refuting_quote`, `refuting_locator` | `REFUTED` only: the candidate id, a verbatim quote from its method or results, and where (V) |
| `components` | 3 to 5 `{id, kind, statement, queries}`; `kind` from `verdicts.md`; `queries` lists at least 3 query ids (V) |
| `candidates` | Every labelled paper (below) |
| `observation_verdict` | `already_explained`, `other_explanations_more_likely`, `missing_piece`, `neutral` or `disproved` (V) |
| `steelman` | `{case, answers[]}`: the case for refutation and the point-by-point answers, each with a quote (V for `DELTA_HOLDS`) |
| `strongest_objection` | The objection a reviewer would raise first, in two sentences |
| `rival_explanations` | `{class, evidence}` for each rival explanation the literature supports (classes as in idea-generation) |
| `search_boundary` | `{queries, sources_searched, sources_missing, date_range, data_cutoff, titles_screened, abstracts_read, fulltexts_read, outages}` (V for counts) |
| `watch_queries` | 2 to 4 `{source, query, trigger}` for the daily arXiv watch |
| `usage` | The last `lit.py usage` record |

## `candidates[]`

| Field | Meaning |
| --- | --- |
| `id` | `P<n>` within this result |
| `openalex_id`, `doi`, `arxiv_id`, `title`, `year`, `publication_date`, `venue` | As printed by `lit.py`; at least one identifier (V) |
| `in_map` | The frontier map's paper id if the paper was already there, else null |
| `found_by` | Query id, or graph edge (`cites:W...`, `ref_of:W...`, `author:A...`, `map`, `prior_art_check`) |
| `labels` | One per component: `{component, label, quote, locator, read_depth}`; a quote is required for every label except `no_evidence` (V) |
| `is_concurrent` | True when published after the frontier scan's data cutoff |
| `read_depth` | `abstract` or `fulltext` |

## `claims[]`

`{id, paper, statement, quote, locator, read_depth}` for every statement about a paper in the summary,
the steelman or the objection.
