# The user's setting and the questions

The user often knows their field better than the literature review shows: they may have a benchmark
their community uses, data they own, or the method they want to beat. A reviewer, though, will still
ask for the strongest published result and the closest method. So the proposal puts both in front of
the user and lets them decide, field by field.

## The user's setting (`user_setting`)

Read from `user_inputs` (what the user gave at intake), the contract's `benchmark_scope` and its
`named_papers`:

| Field | Items |
| --- | --- |
| `benchmarks` | Benchmark names as the user or the contract named them |
| `datasets` | Datasets and splits the user gave (their own data, or a named split) |
| `baselines` | Methods or papers the user wants compared |
| `code` | Code the user wants the idea built on (their own repository or a paper's) |

An empty field means the user gave nothing; its question then has no `keep_user` option.

## Candidates (`candidates`)

One list per field. Every user item appears, with `origin: user` or `both`, and a `concern` when a
reviewer would object (a weak baseline, a benchmark outside the scope, a split used for both selection
and report). Every literature item has `origin: literature`, its evidence (a `result_rows` id, a claim
quote or the refutation candidate). The lists are `benchmarks`, `datasets`, `development_base` (2 or 3
ranked base candidates, each with `mode` and, for `build_on`, the five-criteria `assessment` in
`baselines.md`; the user's `code` items go here) and `comparison_set` (entries with `roles`, the
user's `baselines` go here).

## Questions (`open_questions[]`, one per field)

| Field | Meaning |
| --- | --- |
| `id` | `Q-benchmarks`, `Q-datasets`, `Q-development_base`, `Q-comparison_set` |
| `field` | `benchmarks`, `datasets`, `development_base` or `comparison_set` |
| `question` | One plain sentence for the user, naming what differs between the options |
| `options` | `[{id, label, items}]`: `keep_user` (the user's items, when there are any), `agent` (your choice from the literature), `combined` (the user's items plus what the literature adds), each with the candidate ids it would use |
| `recommended` | The option id you recommend |
| `reason` | Why, in at most two sentences a researcher would accept (e.g. "Your baseline is the plain model; reviewers at ICIP will expect the strongest published counter (P11, 88.5 on CountBench)") |
| `default_if_unanswered` | `keep_user` when the user gave items, else `agent` |

`development_base` has `keep_user` when the user gave `code`; `comparison_set` when they gave
`baselines`. Ask the two separately: the base is chosen for building on, the comparisons for what a
reviewer expects (`baselines.md`). The base question names the ranked candidates and what each
criterion found; the comparison question names which roles each option covers and what is waived.

The user answers with an option id or free text (`user_custom`), plus optional edits (drop or add an
item). Do not ask about anything else: ablations and the protocol follow from the chosen setting and
the contract.
