# The Research Contract

The contract is the campaign's source of truth, versioned in git and locked at G0 (PRD §9). Stage 4
(`write_contract`, `interaction.md`) writes it from the accepted form and the user's lifting choice. It
has seven blocks, the seven of the PRD. The MVP contract has no `stop_rules` block: kill rules belong to
kill-review and the idea loop, both defined later, and the critical stops are in block 7. The result's
shape belongs to `arf.schemas` (`arf.result.intake.v2`); until that schema exists, use these names and add none.
`scripts/validate_result.py` checks every rule marked (V); rules marked (V, form) need `--form` and
`--venue-record`.

## Block 1: `problem`

| Field | Meaning |
| --- | --- |
| `research_question` | The question accepted at stage 1, copied verbatim from the form (V, form) |
| `scope` | What is in and out: model families, data regimes, settings. Name what is out explicitly |
| `lifted_problem` | The lifted problem of the option the user chose, with the user's edits, stated without any method name (`lifting.md`) (V) |
| `hidden_assumptions` | 3 to 8 `{id, statement, class, source, if_false}`; ids `A1`, `A2`... are stable for the whole campaign; `class` is `hard`, `soft` or `hidden`; `source` is a quote with locator, or `field practice` with paper ids (V) |
| `benchmarks` | Benchmark names as their papers name them |
| `metric` | `{name, direction}`; `direction` is `higher` or `lower` (V) |
| `named_papers` | The user's reference papers, as `lit.py` record ids |

## Block 2: `target`

| Field | Meaning |
| --- | --- |
| `venue` | Acronym and year from `venue_record`, e.g. "ICLR 2027"; never `null` (V, form) |
| `tier` | The venue's CORE rank from `venue_record`: `B`, `A` or `A*`, never chosen by you. ARF never targets CORE `C` venues or workshops, even in the MVP (V; V, form) |
| `field`, `fields` | Main field and the venue-list fields frontier-scan searches: `ml`, `cv`, `ai`, `data`, `systems`, `security`, `graphics`, `hci`, `se_pl`, `theory`. Start from `venue_record.fields` and keep those that cover the question (V) |
| `deadline` | `{date, status}`: the user's answer to the deadline question; `status` is `given` or `unknown`, `date` is `null` when unknown (V) |
| `extra_venues_approved` | Venues outside the A\* list the user accepts as evidence, by acronym |

## Block 3: `contribution_bar`

| Field | Meaning |
| --- | --- |
| `minimum_contribution_level` | At least the tier minimum below (V) |
| `required_evidence` | The evidence that level requires, copied from the ladder |
| `general_l3_argument` | Only for an A\* campaign at L3: why the expected mechanism is general enough (V) |

Tier minimums (PRD §7.1, starting hypotheses to be calibrated): `B` L2, `A` L3, `A*` L4, or L3 with a
`general_l3_argument`. `B` is the lowest tier, so L1 is never a campaign bar.

| Level | Contribution | Required evidence |
| --- | --- | --- |
| L0 | Hyperparameter tuning, config changes | Not a contribution |
| L1 | A motivated combination of existing techniques | Per-component ablations; baselines tuned with equal effort |
| L2 | Transfer of a method to a new domain or problem | Strong target-domain baselines; analysis of why the transfer works |
| L3 | A new mechanism or component | Ablation isolating the mechanism; holds on the holdout evaluator and at least 2 benchmarks |
| L4 | A backbone change or a new formulation | All of L3, plus holds across scales and domains; an explanation of why |

## Block 4: `taste`

Built as in `taste.md`. Later tasks filter and rank by `ruled_out` and `preferred`.

| Field | Meaning |
| --- | --- |
| `venue` | The profile of `venue_record.taste_cluster` from `scripts/venue_tastes.json`, copied with `cluster` and `version` (V, form) |
| `user` | `{is_empty, deprioritized[], preferred[], contribution_models[], writing_models[]}` from the stage 2 answers; each model `{paper, researcher, record_id, what_to_emulate}`, `record_id` from `lit.py` or `null` with a gap (V) |
| `ruled_out` | The floor, the venue's and the user's points, without duplicates; contains every floor and venue point (V) |
| `preferred` | The venue's and the user's preferred points, without duplicates |
| `exemplars` | Papers resolved with `lit.py`: the user's contribution models. Never from memory |
| `conflicts` | `{user_point, venue_point, note}` for each user point that contradicts the venue's; flagged at G0, never resolved by you |

## Block 5: `evaluation` (problem level)

At G0 there is no idea yet, so intake fixes only how the **problem** is judged: what is measured, in
which direction, on which kind of benchmark, and what would count as an answer. Everything that depends
on the idea is decided after an idea is selected and before it runs, in the idea's experimental
protocol, and is listed in `deferred` so no later task mistakes it for missing.

| Field | Meaning |
| --- | --- |
| `mode` | `fixed_by_user` (the user fixed the benchmarks and metric) or `arf_explores` (ARF may add benchmarks and metrics for the paper, approved at G0) (V) |
| `benchmark_scope` | The benchmarks or task families the problem is judged on, as their papers name them, with why each fits the question; no splits |
| `evaluator` | `{name, metric, direction, source}`; `source` is the benchmark's paper or code that defines the metric (V) |
| `holdout_policy` | That a held-out evaluator or data the campaign never tunes on will be used, and what kind; the exact choice is deferred |
| `success_criterion` | What result on the primary metric would answer the research question, in one or two sentences (V) |
| `preregistration` | `{primary_metric, direction, seed_budget, minimum_effect}` (V) |
| `deferred` | Exactly `baselines`, `datasets_and_splits`, `ablations`, `experimental_protocol`: set after an idea is selected, before execution (V) |

`seed_budget` is the number of random seeds each reported number is averaged over. `minimum_effect` is
the smallest gain worth reporting on the primary metric, with its reason (the benchmark's seed noise,
or the gap between recent accepted papers). Direction mismatches downstream are a known failure
(ScientistOne `metric_mismatch`), so `preregistration.direction`, `metric.direction` and
`evaluator.direction` must agree (V).

## Block 6: `resources`

`{user_hardware, max_budget, estimate, fits, options_if_not}`, from the stage 3 resource answers:

- `user_hardware`: `{gpus, status}`; `gpus` as the user wrote it (e.g. "2x H200 141 GB"), `status`
  `given` or `unknown` (V).
- `max_budget`: `{usd, covers, status}`; the total the user will spend on LLM API and rented compute,
  `status` `given` or `unknown`, `usd` `null` when unknown (V).

The MVP has no scaling rungs: `estimate` has `idea_run` and `idea_round` (V), each with a `basis`, made
with `resources.md`. `fits` is `true`, `false`, or `"unknown"` when the hardware, budget or deadline it
depends on is unknown (V). When it is `false`,
`options_if_not` lists smaller version, other framing or lower tier (never below `B`), each with what it
gives up.

## Block 7: `autonomy`

`{stop_each_phase, stop_at_critical[], auto_submit}`.

- `stop_each_phase` is the only autonomy choice the user makes: whether ARF stops after each phase
  (intake, idea pool and selection, execution, writing, audit) so the user can review and discuss
  before it continues. Asked at stage 3 (`questions.md`), recommended `true` in the MVP; `true` when
  unanswered (V: a boolean).
- `stop_at_critical` is mandatory and defined by ARF, never by the user: always all five triggers below
  (V). A user who asks to turn one off keeps it, with a note in `summary`.

| Trigger | ARF stops when | It does not stop for |
| --- | --- | --- |
| `resources` | A new estimate shows the running idea no longer fits the user's GPUs or deadline, or the `idea_run` estimate grows past 2× the contract's | A re-estimate that still fits, within 2× |
| `assumptions` | A `hard` hidden assumption would have to change, or an intake assumption the contract rests on (`IA`...) turns out false, such as the hardware, a licence or access to data | Breaking `soft` or `hidden` assumptions: that is the search's job |
| `evaluation_change` | Any change to the primary metric or its direction, the evaluator, the benchmark scope, the success criterion, the seed budget, the minimum effect or the holdout policy; or to an idea's protocol after it was frozen | Adding a diagnostic measurement that changes none of these |
| `budget_exceeded` | Spend so far plus the next step's estimate would pass `max_budget`; when the budget is unknown, would pass 1.5× the contract's estimate (`idea_run` plus two `idea_round`s) | Spend that stays below that line |
| `reviewer_disagreement` | The internal and the holdout reviewer disagree on accept or reject, or one raises a critical concern (integrity, novelty, a claim the evidence does not support) the other does not | Disagreement on minor or stylistic points |

When a trigger fires, ARF stops at that point, writes what fired and the evidence, and waits for the
user's approval before anything continues. It never resolves a critical stop itself, never continues
around it, and never skips a gate to keep going. These apply whatever `stop_each_phase` is. Any change
to the contract itself also needs a gate.

`auto_submit` is always `false` (V): ARF never submits a paper. It hands the user the paper and its records, and the user
submits (project decision, 2026-12-02). A user who asks for automatic submission gets `false` and a
note in `summary`.

## Other payload fields

| Field | Meaning |
| --- | --- |
| `question_kind` | `broad`, `focused` or `narrow` (`materials.md`) (V) |
| `materials` | `{reference_papers, dataset, code}` as in `materials.md` |
| `lifting_chain` | `[{level, statement, why_up}]` from level 0 to the lifted problem, from the chosen option (`lifting.md`) (V) |
| `lifting_decision` | `{option_id, user_edits, rounds}`: the option the user chose (or `own` for their own text), their edits, and the number of stage 3 rounds (V) |
| `intake_assumptions` | `{id, field, value, source, why}`; `id` `IA1`...; `source` is `user_profile`, `defaults`, `inferred` or `human_notes` (V) |
| `question_check` | `{verdict: "accepted", rounds}` copied from the accepted stage 1 result (V) |
| `below_bar_assessment` | `{applies, current_level, evidence, options}`; `options` from `raise_level`, `lower_tier`, `stop`; no `lower_tier` for a `B` campaign (V when `applies`) |
| `resolved_sources` | Every paper intake used, as `{id, openalex_id, title, year, found_by, note}` from `lit.py`. `found_by` is `reference` (the user's material), `gap_check` (every stage 1 `related_papers` entry), `lifting` (cited by the chosen option, an assumption's source or the resource analogy) or `taste` (a contribution model); `note` says in one line how it bears on the question (V) |
| `changed_by_notes` | `{field, before, after, note}` per field a stage 3 answer changed |

## Views other tasks read

The control plane writes two files from the locked contract; every Explore task reads them.

| View | Fields |
| --- | --- |
| `contract.problem` | `problem` block, plus `lifting_chain` and `intake_papers` (the payload's `resolved_sources`) |
| `contract.venue` | `target` block, plus `minimum_contribution_level` |

Keep these field names exactly: frontier-scan, idea-generation and refutation-scan read them.
Frontier-scan starts from `intake_papers` instead of finding them again, and searches with the wording of
every `lifting_chain` level, so the papers must be complete and the chain must state each level in its
own words.

## Stage results before the contract

Stages 1 and 3 return no contract. Their payloads:

| Stage | `payload` fields |
| --- | --- |
| `check_question` | `verdict` (`accepted` or `needs_revision`), `criteria[]` (`{id, passes, reason, quote}`, one per criterion in `question-check.md`), `issues[]`, `suggested_rewrites[]` (`{question, changes}`), `suggested_venues[]`, `materials_checks[]` (`{material, status, note}`; `status` is `ok`, `issue` or `warning`), `related_papers[]` (`question-check.md`), `message_to_user` (V) |
| `propose_lifting` | `lifting_round`, `question_kind`, `materials`, `below_bar_assessment`, `lifting_options[]` (`lifting.md`), `recommended`, `recommended_reason` (V) |
