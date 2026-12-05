# Development base and comparison set

Two different decisions, often confused under the word "baseline":

| Decision | What it is | Chosen for |
| --- | --- | --- |
| `development_base` | The code search-step builds the idea on: idea = base + delta, and the base's own run is the cleanest ablation of the delta | Mechanism compatibility, reproducibility, code quality, license, room for the delta |
| `comparison_set` | The methods the paper's tables compare against, each re-run on the campaign's evaluator under the same command, seeds, compute and tuning budget | What a reviewer of the venue will ask for: the strongest result, the closest mechanism, more than one method family |

A base does not have to be the strongest method: the cleanest code that the delta fits is usually the
better base. But a gain on a weak base may not hold on a strong one, the most common objection to
AI-scientist papers (11 of the 13 with public reviews were criticised for weak or unfair baselines, ARF
pain-point study). So the comparison set always carries the strongest result, and the gap between base
and strongest is assessed (`sota_gap`) and, where feasible, tested (`transfer_test`).

## `development_base`

| Field | Meaning |
| --- | --- |
| `mode` | `build_on` (extend an existing method's code) or `new_implementation` (the idea changes the architecture or formulation so much that no existing code can carry it) |
| `paper_id` | `build_on`: the base paper (Frontier Map or `new_sources` id) |
| `code` | `build_on`: `{repo_url, commit, license, official}` from `python scripts/lit.py repo <paper id>` |
| `assessment` | `build_on`: the five criteria below, each with `evidence` |
| `candidates_considered` | The other base candidates, each `{paper_id, rejected_because}` |
| `fallback_order` | Paper ids to try next if search-step cannot reproduce the base (`stop_reason: baseline_unavailable`) |
| `new_implementation` | `new_implementation` only: `{reason_code, evidence, reused_components[], sanity_check}`; `reason_code` is `architecture_change` or `formulation_change`; `sanity_check` is how the new code is shown correct before any comparison (e.g. it reproduces a published component's number) |

### The five criteria, in order of weight

| Criterion | What to record in `evidence` |
| --- | --- |
| `mechanism_compatibility` | `level`: `same_module`, `adjacent` or `different`, and where the delta attaches (the base's module that the idea changes). A base whose mechanism the delta does not touch cannot isolate the delta's gain |
| `delta_feasibility` | `insertion_points[]`: the files or functions the delta changes, read from the repository, and what else would have to change |
| `reproducibility` | The published number as a quote (`{quote, locator, setting}`), whether training and evaluation scripts and weights exist, and what is missing |
| `code_quality` | Configuration separate from code, an evaluation entry point, documented commands that reproduce the paper's table, dependencies pinned |
| `license` | `{name, permits_use}`; a license that does not permit research use rules the base out |

Stars and the date of the last commit are not criteria: a small, quiet repository with a clean
evaluation script is a better base than a popular one that does not reproduce. Rank 2 or 3 candidates
in the proposal and let the user choose.

## `comparison_set`

One entry per paper. One paper may hold several roles.

| Field | Meaning |
| --- | --- |
| `paper_id` | The Frontier Map id, or a `new_sources` id resolved with `lit.py get` |
| `roles` | Any of `development_base`, `strongest`, `closest`, `alternative`, `reference` |
| `benchmarks` | The design's benchmarks this entry is compared on |
| `run_mode` | `rerun` (its code), `reimplement` (no usable code; built from the paper), or `reported` (the published number only; see below) |
| `why` | One sentence: why a reviewer of the venue expects this comparison |
| `published` | `{quote, locator, setting}`: the result as quoted text, where it is, and the setting it was reported in |
| `code` | `{repo_url, stars, official}` from `lit.py repo`; `null` when none is found |
| `reimplement_reason` | Required for `reimplement` and `reported`: why the code cannot be used |
| `reproduction_risk` | What could make the published number unreachable here |
| `execution_status` | `planned` at `write_design`; later `reproduced`, `not_reproduced`, `not_attempted`, `reimplemented` or `reported_only` (`amendments.md`) |
| `evidence_quality` | Once executed: `rerun_matched`, `rerun_unmatched`, `reimplemented` or `published_only` |
| `measured_runs` | The runs of this entry; kept when it is `not_reproduced`, since a failed reproduction is itself a result |

| Role | How to find it |
| --- | --- |
| `development_base` | The base above; always in the set, so the delta's own gain is visible |
| `strongest` | The best published result on each benchmark: the map's `result_rows`, cross-checked with the method families |
| `closest` | The paper the refutation result names first, or the nearest neighbour with `mechanism_match` `same` or `other_setting`: the comparison the strongest objection asks for |
| `alternative` | The strongest method of another method family, added when the set would otherwise compare against one family only |
| `reference` | A deliberately simple comparison (the plain model, no method); never replaces a required role |

### Breadth

- At least two distinct papers, even when one paper holds every role: one comparison does not convince
  a reviewer.
- At least two method families when the map has two or more families with results on the design's
  benchmarks; add an `alternative` if needed.
- At least one entry run on the evaluator (`rerun` or `reimplement`) besides the base.
- At most four executed entries; more go to `cost.dropped` with the reason.

### When a comparison fails to reproduce

It stays in the set. Mark it `not_reproduced` with its runs, or `reported_only` with `run_mode:
"reported"`, `evidence_quality: "published_only"` and a risk naming it. A `closest` entry that is only
reported also goes into the limitations: the comparison a reviewer cares most about was not re-run.
Never drop a comparison because its result is inconvenient.

### When the strongest has no code

Prefer `reimplement` with the reason, plus the strongest result that has code as a second `strongest`
entry, so the campaign can start. When reimplementation is not feasible either, `run_mode: "reported"`
is allowed for a `strongest` entry only, with `reimplement_reason` and a `risks[]` entry naming the
paper; the paper reports it as a published number, never as a re-run. Never demote the best published
result to `reference` because it has no code.

## `role_waivers`

A required role may be missing only with a waiver: `{role, benchmark?, reason_code, evidence}`, where
the evidence names a checkable source (a map id, the refutation result, a `lit.py` query).

| `role` | Allowed `reason_code` |
| --- | --- |
| `strongest` (per benchmark) | `no_result_on_benchmark`, `user_kept_setting` |
| `closest` | `no_mechanism_neighbour`, `user_kept_setting` |
| `comparison_set` (breadth) | `single_method_field`, `user_kept_setting`; `single_method_field` also needs a `reference` entry so the table has a second point |

`user_kept_setting` needs the user's decision to keep their own comparisons and a `risks[]` entry about
the missing comparison.

## `sota_gap` (one per benchmark where the base is not the strongest)

| Field | Meaning |
| --- | --- |
| `benchmark`, `metric` | As in the design |
| `base_published`, `strongest_published` | The two published values (quotes are in the entries) |
| `expected_gain` | The gain the idea predicts, from the bundle and the protocol's `minimum_effect` |
| `assessment` | `material` when the gap could change whether the gain holds on the strongest method, else `immaterial` |
| `rationale` | Why, in terms of this metric, benchmark and field: e.g. a gap larger than the expected gain, a plateau in `result_rows`, a different regime |
| `threshold_ref` | Optional: when the campaign fixes a threshold, it lives in `protocol.gap_threshold` and this field names it |

There is no global threshold; what counts as material depends on the metric, the benchmark, the
expected gain and the field.

## `transfer_test`

Whether the delta is also applied to the strongest method, to show the gain does not depend on a weak
base.

| Field | Meaning |
| --- | --- |
| `status` | `required`, `not_feasible` or `not_needed` (`not_needed` only when no gap is `material`) |
| `target` | The `strongest` paper the delta is applied to |
| `compatibility` | `{level, evidence}`: `compatible` when the strongest method has the module the delta changes |
| `feasibility` | `{gpu_hours, fits}`; the runs are in `cost.runs` |
| `reason_code` | `not_feasible` only: `incompatible_mechanism`, `no_code` or `over_budget` |
| `alternative` | `not_feasible` only: the experiment that addresses the same doubt instead (e.g. the delta on a second base from another family, or a scaling run of the base toward the strongest's setting) |

A compatible strongest method with code whose transfer runs fit the budget is `required`.
