# Operators

Each generate call runs exactly one operator; the `select_operators` stage chooses about four per round
from the map (`rounds.md`). An operator is a way of looking at the Frontier Map that tends to produce
contributions of a given level. Its required fields make its use
checkable: a candidate that cannot fill them was not produced by the operator.

| Operator | Looks for | Required `operator_fields` | Level ceiling |
| --- | --- | --- | --- |
| `break_assumption` | Something every method takes for granted | `assumption_id`, `assumption_class`, `evidence_it_is_assumed`, `what_replaces_it`, `what_becomes_possible` | L3–L4 |
| `transfer_mechanism` | A mechanism that solved the same structural bottleneck elsewhere, or earlier | `transfer_kind`, `bottleneck`, `bottleneck_evidence`, `source_field`, `source_paper_ids`, `structural_mapping`, `why_non_obvious` (and `blocker`, `blocker_gone_evidence` for `across_time`) | L2–L3 |
| `invert_formulation` | An element of the problem statement that can be turned around | `formulation_element`, `original_formulation`, `inverted_formulation`, `what_becomes_possible`, `what_is_lost` | L4 |
| `unify_abstract` | Several families that are special cases of one general form | `family_ids`, `shared_structure`, `general_form`, `instances`, `new_instance`, `testable_prediction` | L4 |
| `oracle_gap` | The ideal solution with information or compute nobody has, and how far current methods are from it | `oracle_definition`, `gap_evidence_ids`, `gap_estimate`, `approximation`, `what_is_lost` | L3 |
| `extreme_regime` | A quantity the field keeps moderate, pushed to zero or to a very large value | `quantity`, `usual_range`, `usual_range_evidence_ids`, `extreme_value`, `what_breaks`, `what_emerges` | L3–L4 |
| `contradiction_lens` | Two results in the map that cannot both hold as stated | `contradiction_ids`, `conflict`, `resolving_mechanism` | L2–L3 |
| `diagnostic_lens` | A failure, or an unexplained regularity, that nobody explains | `observation_kind`, `failure_claim_ids`, `failure_pattern`, `causal_hypothesis` | L2–L3 |
| `merge_lines` | Two lines of work, rarely citing each other, whose combination does more than the sum | `line_a_ids`, `line_b_ids`, `cross_citation_evidence`, `interaction_claim` | L1, or L3 with a new interaction mechanism |

The ceiling is the highest level the operator usually reaches; the level an idea claims must also be
argued (`levels.md`).

The nine operators are the ways original papers are usually built. Examples, to recognise the move,
never to copy: dropping recurrence (`break_assumption`, a component assumed necessary); residual
learning after the degradation diagnosis (`diagnostic_lens` then `invert_formulation`); verify instead
of predict (`invert_formulation`); diffusion and score models as one SDE (`unify_abstract`); keeping the
tokens an oracle would keep, or attention optimal for memory traffic (`oracle_gap`); few-shot learning
at scale, data-free adaptation, 1-bit models (`extreme_regime`); attention sinks and registers
(`diagnostic_lens`, an anomaly); state-space models revived once hardware-aware scans existed
(`transfer_mechanism` across time). `merge_lines` comes last: it most often yields an L1 combination.

## `break_assumption`

The main source of L3 and L4 work (PRD §9 rule 2): the search revolves around which assumption to break,
not which limitation to patch.

1. List the assumptions: the contract's hidden assumptions with their `AssumptionStatus`, plus the
   `assumptions` of each reading note. Prefer `unbroken`, then `partly broken` with a narrow break.
2. Classify the chosen one:
   - `hard`: physics, information or computation forbids dropping it (do not pick these);
   - `soft`: a convenience the field adopted (fixed resolution, one model for all inputs);
   - `hidden`: nobody states it because every method shares it (the most productive class).
3. Show it is assumed: cite the claims or reading notes of at least 2 papers that rely on it
   (`evidence_it_is_assumed`). An assumption no paper relies on is not worth breaking.
4. State what replaces it: the weaker condition the new method needs instead.
5. State what becomes possible once it is dropped: a capability, a setting, a cost, an explanation.
6. Check the map's `breaks` relations and `overlap` papers: if a paper already drops it for this problem,
   the idea must differ in *how* it drops it, or it is not an idea.

An assumption can also be that a component is necessary ("sequence models need recurrence"). Breaking
it removes the component; `what_replaces_it` is the simpler structure that does its job, or nothing,
and the idea must show what the component was really doing.

Good: "Every per-head memory budget is fixed after the prompt is read; let budgets move during
generation as attention shifts" (drops a hidden assumption, names what replaces it).
Bad: "Use a better importance score" (no assumption is dropped; it is a patch of a limitation).

A new assumption you surface goes into `assumption_proposals[]` with the claims that show it, so intake
and the next frontier scan can track it.

## `transfer_mechanism`

`transfer_kind` is `across_fields` (another field solved the bottleneck) or `across_time` (an older
method, usually a `foundation` paper, was set aside because of a blocker that no longer holds: compute,
data, hardware, a missing theory). For `across_time`, `source_field` is the earlier line, `blocker`
names what stopped it, with a quote, and `blocker_gone_evidence` gives the map ids that show it is gone.
A revival without a removed blocker is a rerun of a known failure.

1. Diagnose a bottleneck from the map: a family's `limits`, a `failure_condition` claim, or a
   `fails_under` relation. Write it structurally, without the target field's vocabulary ("state that
   grows without bound and must be summarized online").
2. Find fields that solved the same structural bottleneck: the map's `spark` papers first, then at most
   a few `lit.py` lookups (`new_sources[]`). Name the source field and the paper.
3. Write the structural mapping as pairs: source element → target element. If a pair has no
   counterpart, the transfer is an analogy, not a mechanism; drop it.
4. Say why it is non-obvious: a vocabulary gap, fields that do not cite each other, an enabling result
   that is recent. "Nobody thought of it" is not a reason.
5. Search the map for `renames` and `same_mechanism` relations: a transfer someone already made under
   another name is not new.

Level: L2 by default: the source paper has the mechanism, so it is `other_setting` for this problem. L3
only when making it work requires a new component that the source paper lacks and the ablation can
isolate, named in `contribution.new_component` with the source paper in `absent_from`.

## `invert_formulation`

1. List the elements of the formulation: the objective; what is learned and what is fixed; the
   direction of inference; what counts as input and as output; the unit of decision (token, layer,
   sample, dataset); when a decision is made (before, during, after); what supervises learning.
2. Invert one element: fixed ↔ learned, before ↔ during, global ↔ per-instance, predict ↔ verify,
   generate ↔ select, minimize ↔ constrain.
3. State what becomes possible and what is lost. An inversion with no cost is usually a misreading.
4. Check the inverted problem still answers the contract's research question; otherwise it is a
   different paper.

Level: L4 when the inversion changes the formulation the field works with and holds beyond one
benchmark; otherwise argue L3 for the new mechanism it requires.

## `unify_abstract`

1. Pick 2 or 3 families in the map (`family_ids`) that look different but solve the same problem.
2. Write the structure they share (`shared_structure`) in the problem's terms, without method names:
   what each one chooses, under which constraint, to optimise what.
3. Write the general form (`general_form`): a formulation, objective or design space of which each
   family is one setting. `instances` maps each family to its setting, with a claim id from the map.
4. Derive what the general form gives that no family has (`new_instance`): an unexplored setting, a
   design rule, a bound, or the explanation of a result row.
5. State a prediction only the unification makes (`testable_prediction`). A unification that predicts
   nothing is a relabelling, and a survey section rather than a contribution.

Level: L4 when the general form changes how the field poses the problem and the new instance holds
across benchmarks; L3 when only the new instance is new.

## `oracle_gap`

1. Define the oracle (`oracle_definition`): the decision an ideal method would make with information or
   compute it does not have (the future queries, the true labels, unlimited memory), for this problem's
   metric.
2. Show the gap from the map (`gap_evidence_ids`, `gap_estimate`): result rows, failure claims or
   reading notes that bound how far current methods are from the oracle. Without evidence of a gap,
   stop: the oracle may already be nearly reached.
3. Find what the oracle uses that is cheap to approximate, and propose the approximation
   (`approximation`): a predictor, a bound, a proxy, a reordering of the computation.
4. State what is lost against the oracle (`what_is_lost`) and how the experiment will measure the
   remaining gap.

Level: L3 for a new mechanism that closes a measured share of the gap.

## `extreme_regime`

1. Pick a quantity the problem depends on (`quantity`): data, labels, samples per task, context
   length, precision, model size, latency, memory, number of tasks.
2. Show the range the field keeps it in (`usual_range`, `usual_range_evidence_ids`): the settings of
   the map's result rows and claims.
3. Push it to an extreme that a real setting needs (`extreme_value`): zero or one, or orders of
   magnitude beyond the usual range. Say which real setting needs it.
4. State what breaks there (`what_breaks`, with the assumptions or claims that stop holding) and what
   emerges (`what_emerges`): a new failure, phenomenon, trade-off or problem the moderate range hides.

Level: L4 when the extreme defines a new problem setting the field adopts; L3 for a mechanism that makes
the extreme work.

## `merge_lines`

Run last. It most often yields a motivated combination (L1), below most campaigns' bar.

1. Pick two lines (families, or groups of papers linked by `extends`) that the map shows rarely cite each
   other, and give that evidence (`cross_citation_evidence`: the relations or citation counts).
2. Write the interaction claim: why the combination does something neither line can, and how you would
   measure the interaction (the combination beats the better line by more than the sum of the parts).
3. Without an interaction mechanism, the idea is a motivated combination: L1, which is below the bar of
   most campaigns. Say so rather than inflate it.

## `contradiction_lens`

For directions whose contribution is a finding or a mechanism that explains a conflict.

1. Take a `contradicts` relation, or two `ResultRow`s that disagree under comparable settings.
2. Write the conflict in one sentence and list the differences between the two settings.
3. Propose the mechanism that would make both results true, and the experiment that separates it from
   the obvious explanations (tuning, seeds, data).

## `diagnostic_lens`

`observation_kind` is `failure` (where a family breaks) or `anomaly` (a regularity nobody explains, even
when nothing fails: a token that collects attention, activations far larger than the rest, a sudden
late jump in accuracy). `failure_claim_ids` holds the claims that report it.

1. Take `failure_condition` claims, or claims reporting the anomaly, across one family; group those that
   share a pattern.
2. Propose a causal hypothesis for the pattern and the measurement that would show it.
3. The contribution is the explanation; a method that follows from it is a second idea, not part of this
   one.

## Failure modes to avoid in every operator

- Same idea, new words: the mechanism is a family in the map under another name.
- Patch disguised as a break: the "assumption" is a limitation the paper itself lists.
- Analogy without mapping: a transfer whose pairs do not line up.
- Inflated level: a combination argued as a new mechanism.
- Packaging: the novelty appears only when a second module is added.
- Tuning: the change is a hyperparameter, schedule, size or config.
