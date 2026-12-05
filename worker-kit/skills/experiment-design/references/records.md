# Output records

The result's shape belongs to `arf.schemas` (`arf.result.experiment-design.v1`); until it exists, use
these names and add none. `scripts/validate_result.py --stage <stage>` checks every rule marked (V).

## `propose_design`

| Field | Meaning |
| --- | --- |
| `user_setting` | `{benchmarks[], datasets[], baselines[], code[]}`: what the user gave, as names (`questions.md`) (V) |
| `candidates` | `{benchmarks[], datasets[], development_base[], comparison_set[]}`; each item has `id`, `origin` (`user`, `literature` or `both`), `why`, optional `concern`; base candidates carry `mode`, `paper_id` and `assessment`, comparison candidates the entry fields in `baselines.md` (V) |
| `open_questions` | One per field, fields in `questions.md`; `keep_user` exactly when the user gave items; `recommended` is an option id; option items are candidate ids (V) |
| `new_sources`, `gaps` | As below |

Rules (V): every user item appears among the candidates; `comparison_set` has at least one
literature candidate with role `strongest`, searched even when the user gave baselines; every
`build_on` base candidate has an `assessment`.

## `write_design`

| Field | Meaning |
| --- | --- |
| `decisions` | One per field: `{question_id, field, answer, source}`; `source` is `user_input`, `agent`, `combined` or `user_custom` (V) |
| `claims` | 1 or 2 `primary` claims plus optional `supporting` ones, fields in `claims.md` (V) |
| `anti_claim` | `{statement, ruled_out_by}`; `ruled_out_by` is an ablation id (V) |
| `development_base` | `build_on` with `paper_id`, `code` and the five-criteria `assessment` (each with evidence; a license that does not permit use is an error), or `new_implementation` with `reason_code`, `evidence` and `sanity_check`; among the proposal's candidates unless the user wrote their own (`baselines.md`) (V) |
| `comparison_set` | Entries with `roles`, `run_mode`, `published.quote`, `why`; the base is in it; per benchmark a `strongest`, and a `closest`, or a waiver; at least 2 distinct papers, 2 families when the map has them, 1 executed entry besides the base, at most 4 executed; `reported` only for `strongest`, with `reimplement_reason` and a risk naming it; a best published result is never only a `reference`; when the user kept their own comparisons (`source: user_input`), the breadth rules give way to a `risks[]` entry (V) |
| `role_waivers` | `{role, benchmark?, reason_code, evidence}`; reason codes per role in `baselines.md`; evidence names a map id, the refutation result or a `lit.py` query (V) |
| `sota_gap` | One per benchmark where the base is not the strongest: `assessment` (`material`/`immaterial`), `rationale`, `expected_gain`; a `threshold_ref` needs `protocol.gap_threshold` (V) |
| `transfer_test` | `required` (target a `strongest` entry) or `not_feasible` (with `reason_code` and `alternative`) when a gap is material; a compatible target with code that fits the budget is `required` (V) |
| `datasets` | One per benchmark used, fields in `protocol.md`; in the contract's `benchmark_scope` unless `contract_change: true`; `selection_split` differs from `report_split` (V) |
| `ablations` | At least one `mechanism` ablation that is not optional; every `claim_id` names a claim; fields and validity check in `ablations.md` (V) |
| `protocol` | Fields in `protocol.md`; metric and direction equal the contract's; `seeds` at least the seed budget; `tuning.equal_budget` true; one decision rule per primary claim (V) |
| `cost` | `{runs, gpu_hours_total, api_usd_total, fits, dropped}` (V) |
| `risks` | Each `{risk, mitigation}`: reproduction, compute, data access |
| `gaps` | What the inputs lacked (e.g. no published result for a benchmark) |
| `new_sources` | Papers resolved with `lit.py` that are not in the map, each with ids, title and year |
| `version` | `1` at `write_design`; each amendment adds 1 (V) |
| `claims[].origin`, `claims[].status` | `initial` and `confirmatory` here; discovered claims come from `amend_design` with provenance, a confirmatory protocol and a novelty check (`claims.md`) (V) |
| `mechanism_groups`, `hypothesis_set`, `contamination_log` | Empty or absent at `write_design`; filled by `amend_design` (`amendments.md`, `claims.md`) (V when present) |

Every ablation has `claim_id`, `mechanism_target`, `intervention`, `validity_check`,
`expected_observation`, `interpretation_rule` and `status` (`ablations.md`); every dataset has
`report_independence`; the protocol has `ablation_tuning` and `reproduction_check`; every comparison
has `execution_status` (V).

## `amend_design`

Fields in `amendments.md`. Rules (V): `amendment.version` and `design.version` are `base_version + 1`;
locked fields and comparison papers unchanged; every op in the enum, and user-class ops only with
`needs_user_decision` or the user's approval; `evidence_used` only from selection evidence; an input
measurement outside the selection split is refused; sealed evidence needs the user and a
`contamination_log` entry; a `data_issue` always asks; every `improved` ledger step in exactly one
mechanism group, and every claimed group ablated; a discovered claim is exploratory, traced and not
primary without approval; `winner_selected` registers a `hypothesis_set` covering every claim; a base
fallback takes the first paper of `fallback_order` and cites a selection tier. The new design is
then checked with every `write_design` rule.
