# The idea bundle

One bundle per idea (PRD FR-N3). The result's shape belongs to `arf.schemas`
(`arf.result.idea-generation.v1`); until that schema exists, use these names and add none.
`scripts/validate_result.py` checks every rule marked (V).

## Fields

| Field | Meaning |
| --- | --- |
| `idea_id` | `I1`, `I2`... within this result; the control plane namespaces it |
| `operator`, `operator_fields` | The assigned operator and its required fields (`operators.md`) (V) |
| `title` | At most 12 words; no method names |
| `delta_statement` | One sentence, at most 45 words: what this direction does that the named neighbours do not. No name of an existing method; no "novel", "first", "unprecedented" (V) |
| `hypothesis.claim` | The causal claim: mechanism → effect |
| `hypothesis.prediction` | Metric, direction, rough size, benchmark, against which baseline, at which rung |
| `hypothesis.falsifier` | The result that would show the claim is wrong |
| `hypothesis.mechanism_prediction` | The quantity the mechanism should move, and in which direction ("if it reduces X, measure X") |
| `hypothesis.rival_explanations` | At least 3 entries `{class, how_to_rule_out}` from the classes below (V) |
| `contribution.target_level` | `L1`–`L4`, within the operator ceiling (V); below the contract minimum only with a `below_minimum_level` risk (V) |
| `contribution.level_argument` | Why this level and not the one below, naming the evidence the level requires (`levels.md`) |
| `contribution.new_component` | Required at L3 or above when a neighbour or suspect already has the mechanism: `{description, absent_from}`, the part no covering paper has and the ids of every covering paper (`levels.md`, "Covered mechanisms") (V) |
| `contribution.mechanism_type` | One value from the enum below (V) |
| `contribution.change_layer` | One value from the enum below (V) |
| `nearest_neighbours` | At least 3 `{id, overlap, difference, mechanism_match}`; ids from the map or `new_sources`; `mechanism_match` is `same` (same mechanism, same problem), `other_setting` (same mechanism, another problem, data or scale) or `different` (V) |
| `why_not_done` | Why the field has not done it yet, with evidence (a recent enabling result, a vocabulary gap, a field boundary); never "nobody thought of it" |
| `cheapest_refuting_experiment` | `{design, rung: "probe", baseline, est_gpu_hours, decision_rule}`; the decision rule kills the idea on a stated outcome after equal-budget baseline tuning (V) |
| `ablation_that_isolates_mechanism` | The one ablation that shows the gain comes from the mechanism, not generic controls |
| `resource_estimate` | GPU-hours per rung (`probe`, `subset`, `full`, `seeds`) and minimum GPU type (V) |
| `risks` | At least 3: the pre-mortem answers below, each as `{risk, answer, flag}`; `flag` is set when the risk is a doubt about the idea's value (V) |
| `grounded_in` | Map ids the idea rests on: assumptions, openings, claims, papers (V) |
| `prior_art_check` | `{status, queries, screened, suspects, gaps}` from step 9 (`prior-art.md`) (V) |
| `revises` | Refill rounds only, optional: `{pool_id, refuting_paper, what_changes}` when the idea revises a refuted entry (`rounds.md`) (V) |

## `mechanism_type` (closed enum, version `ml-v1`)

`objective`, `architecture_component`, `optimisation_procedure`, `data_or_augmentation`,
`inference_or_decoding`, `representation`, `formulation`, `evaluation_or_diagnostic`, `theory`.

The archive is indexed by contribution level × mechanism type, so a free-text type cannot be placed.

## `change_layer` (closed enum)

`data`, `model`, `objective`, `training`, `inference`, `evaluation`, `problem_formulation`.

## Rival explanation classes

A gain predicted by the hypothesis could appear for other reasons. Name at least three and say how the
probe or its ablation rules each out.

| Class | The gain would come from |
| --- | --- |
| `tuning_budget` | More tuning for the method than for the baseline |
| `extra_compute` | More parameters, FLOPs, tokens or training steps |
| `generic_controls` | Regularizers or training tricks bundled with the method (EMA, label smoothing, longer schedules) |
| `data_leakage` | Overlap between training data and evaluation data |
| `evaluation_artifact` | A metric, protocol or split that favours the method |
| `seed_variance` | Noise across seeds |
| `benchmark_specificity` | A property of one benchmark that does not generalize |
| `competing_mechanism` | A different mechanism that the change also triggers |

## Pre-mortem (step 8)

Answer each in `risks`:

1. **The idea's own assumption**: what must hold for the mechanism to help, and is there evidence it
   holds?
2. **Strongest rejection**: the review a top reviewer in this area would write in two sentences.
3. **Outside-family alternative**: the strongest approach from a different mechanism type that could
   solve the same problem more simply.
4. **Trivial derivation**: could a strong PhD derive this in one afternoon from one named paper? If yes,
   name the paper and say which step it already gives; lower the target level if that step is the
   contribution, and flag `looks_obvious`. Never drop the idea for this: the judgement is subjective,
   and later steps test it.
5. **Lock-in**: does the idea only make sense inside one family's design choices that may soon change?

## Risk flags

A judgement about an idea's value never removes it at this stage: in ARF's kv-cache eval a candidate
dropped as `below_bar_zone` was published by others a few months later. The doubt stays with the idea
as a flagged risk, and refutation-scan checks each flag independently, with search.

Set a flag only when your answer confirms the doubt; a pre-mortem question you answered "no" carries no
flag. Each flag appears at most once per idea (V), and `looks_obvious`, `similar_work` and
`below_bar_zone` name what they rest on in `evidence_ids` (the paper, claim or zone ids) (V). A flag on
every idea tells refutation-scan nothing: in the first v2.0.0 run, flags on all nine ideas carried no
signal.

| `flag` | The doubt |
| --- | --- |
| `below_bar_zone` | The idea sits in a zone the map marks below the tier bar |
| `below_minimum_level` | Its target level, or its operator's ceiling, is below `minimum_contribution_level` |
| `looks_obvious` | A strong PhD could derive it from one named paper |
| `packaging` | It may only look new because a second module was added |
| `unclear` | It barely passes the two-sentence test; the mechanism may be underspecified |
| `similar_work` | Felt similarity to known work without a quote that shows the same mechanism |

## Discarded candidates

`discarded[]` keeps every candidate dropped in steps 5 and 9 as `{summary, reason, grounded_in}`, with
`grounded_in` the map ids it aimed at. The Ledger keeps them so a later call does not propose them
again, and the evaluation checks them for ideas that were dropped by mistake. Only five reasons exist
(V):

| `reason` | When | Also needs |
| --- | --- | --- |
| `banlist` | Matches a stopped direction, also renamed or rescaled | |
| `tuning_only` | Changes only hyperparameters, schedules, configs, data or model size (L0) | |
| `same_as_candidate` | Repeats another candidate's mechanism in this call; the stronger one is kept | `same_as` (V) |
| `duplicate_mechanism` | A paper in the map already does it: same problem and same mechanism | `paper_id`, `quote` (V) |
| `prior_art` | The quick check found a paper with the same problem and same mechanism | `paper_id`, `quote` (V) |

A paper id must be in the map or `new_sources[]` (V), and the quote must show both the problem and the
mechanism. Anything less certain is not a discard: keep the idea and list the paper in
`prior_art_check.suspects`.

## Reserve

Candidates that were neither dropped nor bundled, because `k` was reached, go to `reserve[]` as
`{summary, grounded_in, mechanism_type}` (V). They are not rejected: the merge stage may ask a later
call to bundle one when the pool lacks its mechanism type.
