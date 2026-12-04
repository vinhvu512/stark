# End-to-end test of the ARF idea pipeline: two campaigns

Run `e2e-v1`, 3 December 2026. Skills: intake 2.1.0, frontier-scan 3.0.0, idea-generation 2.2.0,
refutation-scan, tournament 2.0.1. Raw outputs: `evals/campaign/runs/e2e-v1/`.

## Summary

ARF took two research questions and, with no human help, turned each into a research contract, a
literature map, ten candidate ideas, a red-team review of every idea and a ranked shortlist. Both runs
finished in 69 minutes, at $93 and $100. All 39 worker stages and all 128 tournament matches produced
valid output.

| | Case 1: `agent-recovery` | Case 2: `vlm-counting` |
| --- | --- | --- |
| Field, venue | LLM agents, PRICAI 2027 (CORE B) | Vision and language, ICIP 2027 (CORE B) |
| Ideas generated, survived | 10, 8 | 10, 9 |
| Selected idea | Undo to the earliest page fact that later pages contradict | Attention saturation explains counting collapse; fix it in those heads |
| Time, cost | 69 min, $93.19 | 69 min, $100.04 |

**Main finding.** The pipeline works mechanically, but the ideas are not yet strong. Every surviving
idea was rated L2, "a known method moved to a new setting": enough for a CORE B venue and no more.
No idea was rated genuinely new. The generator claimed L3 for 12 ideas; the red team rated all 12 at
L2, each time naming the paper that already does the core of the idea.

## How to read this report

**Pipeline.** (1) *Intake* checks the user's question, proposes 2 or 3 more general versions of the
problem ("lifting"), and writes the research contract. (2) *Literature map*: what the field has done.
(3) *Idea generation*: 4 or 5 creative strategies, 2 or 3 ideas each. (4) *Red team*: a separate AI
searches for papers that already did each idea. (5) *Tournament*: every pair of surviving ideas is
compared on five criteria, in both orders, and code turns the verdicts into ratings.

**Contribution levels.** L1 combines existing techniques; L2 moves a known method to a new problem or
setting; L3 is a new mechanism; L4 a new formulation of the problem. CORE B venues require at least L2.

**Red-team verdicts.** *Refuted*: already done. *Thin*: something new remains, but it is small.
*Holds*: the core is new. An idea survives if it holds, or is thin but still at or above L2.

**Tournament criteria.** Significance (what the field learns if it works), contribution potential (how
far it could go), scientific grounding (how well reasoned), experiment quality (how cleanly it can be
tested), risk (higher = less likely to fail or be overtaken). Ratings are relative to the pool: 0 is
the pool average, positive is better. The overall score is temporary: the average of the five ratings
(the real formula is not decided yet).

## Case 1: `agent-recovery` (LLM web agents)

### The user's question

> Can an LLM web agent detect and undo its own wrong actions well enough to raise its WebArena task
> success rate by at least 5 points, without any demonstrations of recovery?

Venue PRICAI 2027. Taste: prefers "a simple mechanism that works across agent backbones"; rates lower
"prompt engineering tuned to one benchmark". Resources: no GPU, API access to one frontier model,
budget $1,000. Intake accepted the question on the first try.

### Lifting: three options, one chosen

| Option | Lifted problem | Level it can reach | What it gives up |
| --- | --- | --- | --- |
| LP1 | Complete multi-step web tasks despite the agent's own mistakes, with no examples of corrections | L2 | Commitment to detect-and-undo; may end up recommending prevention or retry instead |
| **LP2 (chosen)** | **During one attempt, with no feedback and no error labels, decide that the trajectory has gone wrong and from which step, accurately enough that acting on it raises success** | **L3** | How to undo safely (a simple fixed undo is used) |
| LP3 | After a mistake, reach a state from which the task can still be done, when some actions cannot be undone | L3 | Error detection; WebArena may have too few irreversible actions |

Why LP2: it keeps the question answerable (undo is useless without detection), targets the gap close
work leaves (evaluators judge whole attempts, not steps), and fits the user's taste for one simple
mechanism across backbones.

### The contract

| Field | Value |
| --- | --- |
| Venue, minimum level | PRICAI 2027, CORE B, L2 |
| Metric | WebArena end-to-end task success rate (%), higher is better |
| Success criterion | At least +5 points over the same agent without detection and undo, averaged over 3 seeds, on every backbone in scope (one open-weight, one commercial) |
| Evaluation | WebArena's own task checkers; a held-out set of WebArena tasks never tuned on, plus a second benchmark |
| Scope | In: inference-time error detection in sandboxed web environments, single attempts. Out: recovery demonstrations, step-error labels, multi-attempt retry, real websites |
| Hidden assumptions | A1 (hard) no recovery demonstrations or step labels exist. A2 the agent's own judgment is a usable error signal. A3 whether a step was wrong can be seen at the time it is taken. A4 error signals are judged on whole attempts, not on the step that went wrong. A5 undoing a correct step costs nothing |
| Resources | Estimated $3,000 to $15,000 of API calls or rented GPUs; **does not fit** the $1,000 budget |

**Note.** The contract itself flags that the campaign does not fit the budget. In a real campaign the
G0 gate would stop here and ask the user; the test runner has no gate and went on.

### Literature map

188 papers screened in (29 recent A*/A, 14 foundational, 8 recent preprints). Closest work:
WebRollback (EACL 2026) already adds self-critique plus rollback and gains 5 points, but on other
benchmarks. Self-judgment is weak: judges find the first mistake in under a third of runs. Four open
gaps, all partly crowded: an error signal grounded in what the agent observes rather than its own
judgment; finding which earlier step caused a failure; measuring detection at step level; and the cost
of undoing correct steps.

### Ideas

Five strategies: break an assumption (A2, A3), invert the formulation, distance to an ideal ("oracle
gap"), explain a failure pattern, and transfer a mechanism from another field. Eleven ideas; two from
different strategies were the same mechanism and were merged, leaving ten.

| Idea | Claimed, rated | Outcome | What the red team found |
| --- | --- | --- | --- |
| P01: re-check, against later pages, the page facts each earlier step relied on; undo to just before the earliest one proved false | L3, L2 | Survived | Earliest-conflict rollback and dependency-directed backtracking exist; picking a restore point in-episode is published (RIR). A recombination |
| P02: restore earlier states and run short test continuations; bisect to the last step from which failure is avoidable | L3, L2 | Survived | A 2026 preprint already replays and bisects, and beats a judge's label. What remains is a cheaper proxy |
| P03: re-run each segment blind from its checkpoint; disagreement between the two runs' pages flags the error | L2, L2 | Survived | Consensus over repeated executions (UAPC), moved to per-segment replays on WebArena |
| P05: an instruction-blind judge infers which task the steps pursue; the earliest step where the true task loses marks the error | L3, L2 | Survived | Reverse verification (RCoT) plus goal recognition, applied to web agents |
| P06: accumulate step scores over the episode under a false-alarm budget; undo to the estimated onset | L3, L2 | Survived | Change-point detection with rollback is published for tool-using and computer-use agents |
| P07: choose between continue, a read-only check, or undo, with two thresholds set from their costs | L2, L2 | Survived | The three-way rule is derived for LLM agents (AMV-Guard); this moves it to undo |
| P09: self-checks pass wrong steps because the judge is shown the agent's own stated intent | L3, L2 | Survived | Removing the agent's own words from the judge's input is already known to help in three other settings |
| P10: a self-check stays silent exactly when the judge would have made the same wrong action | L2, L2 | Survived | The same analysis exists for cross-evaluation |
| P04: undo when a model of another family would act differently on the same page | L2, L1 | **Eliminated** | Cross-family action disagreement is already a published trigger for intervening in web agents (2610.22245); moving it to after the action adds little |
| P08: measure the gain from perfect undo and the harm of undoing correct steps | L2, L1 | **Eliminated** | Every analysis in it is already published in neighbouring agent settings (VoS, AndroidFlux, ReTrace) |

### Tournament ranking

56 matches (8 ideas, every pair, both orders). In 16% of criterion judgments the verdict changed when
the two ideas were swapped; those count as ties.

| Rank | Idea | Overall | Significance | Contribution | Grounding | Experiment | Risk |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **1** | **P01** earliest contradicted page fact | **0.88** | 0.6 | 1.0 | 1.1 | 0.2 | 1.5 |
| 2 | P05 instruction-blind task inference | 0.70 | 2.8 | 3.0 | -1.9 | -0.7 | 0.4 |
| 3 | P06 change-point undo | 0.64 | 0.3 | 1.0 | 2.5 | -0.7 | 0.1 |
| 4 | P10 shared-error silence | 0.47 | -0.6 | -3.0 | 2.5 | 1.6 | 1.8 |
| 5 | P09 intent blinds the judge | 0.05 | 0.9 | 1.0 | -3.1 | 2.7 | -1.4 |
| 6 | P07 continue, check or undo | -0.42 | -2.8 | -1.4 | 0.4 | -0.1 | 1.8 |
| 7 | P03 blind segment replay | -0.87 | 0.0 | -0.7 | -0.7 | -1.7 | -1.4 |
| 8 | P02 bisect restore points | -1.45 | -1.3 | -1.0 | -0.7 | -1.3 | -2.9 |

**Why P01 won.** It was not the best on any single criterion, but it was the only idea above the pool
average on all five. **P05** was rated the most significant and the most promising, but the weakest
on grounding: its logic for linking "which task is the agent pursuing" to "which step was wrong" was
judged poorly supported. **P06** was the best grounded, but rated weak on experiment quality. Under a
formula that weights significance more, P05 could win.

## Case 2: `vlm-counting` (vision and language)

### The user's question

> Can a 7B open vision-language model count overlapping objects in natural images with a mean absolute
> error below 1.0 on the hardest density bin of CountBench-style data, without any counting-specific
> training data?

Venue ICIP 2027. Taste: prefers "an explanation of why the model miscounts, tested with a
measurement"; rates lower "a new counting benchmark with no method". Resources: one RTX 4090 (24 GB),
budget $300. Intake accepted the question on the first try.

### Lifting: three options, one chosen

| Option | Lifted problem | Level it can reach | What it gives up |
| --- | --- | --- | --- |
| LP1 | Get exact counts of many overlapping objects from a general image-and-text model never trained on counts | L2 | Any explanation of why the model miscounts |
| **LP2 (chosen)** | **Find at which stage of the model (image encoding, handing image tokens to the language model, or turning them into a number) the information that separates overlapping objects is lost, and show that restoring it there lowers counting error** | **L3** | Speed: part of the work goes into measurement before any fix |
| LP3 | Count partially visible objects from a representation whose size does not grow with their number, and say where that must fail | L4 | Focus on the user's 7B model; risks becoming a survey |

Why LP2: ICIP's vision taste rewards insight into failure modes, it matches the user's preference for
an explanation tested by measurement, and the explanation must be confirmed by a fix that lowers error.

### The contract

| Field | Value |
| --- | --- |
| Venue, minimum level | ICIP 2027, CORE B, L2 |
| Metric | Mean absolute count error on the hardest density bin, lower is better |
| Success criterion | The question: MAE below 1.0 on the hardest bin, including the held-out benchmark, averaged over 3 seeds. The lifted problem: locate the stage where the information is lost, and an intervention there lowers that MAE by at least 0.25 on at least two benchmarks. A located negative answer also counts |
| Evaluation | CountBench, CountQA, UNICBench; one dense benchmark held out and never tuned on |
| Scope | In: open 7-8B models as released, analysis of internal stages, inference-time fixes, training only on signals that are not counts. Out: any count labels or counting data added by ARF |
| Hidden assumptions | A1 count and overlap are the same difficulty axis. A2 the image encoder keeps overlapping objects apart, so the failure is in the language model. A3 the image-token budget is enough for any number of objects. A4 a correct count means the model enumerated the objects. A5 (soft) step-by-step prompting is the natural fix. A6 (hard) no counting data may be added. A7 (hard) an open ~7B model whose internals can be read and edited |
| Resources | 40 to 300 GPU-hours on one 24 GB GPU; whether it fits the $300 budget is unknown |

### Literature map

142 papers (17 recent A*/A, 17 foundational, 5 recent preprints). Closest work: an ICML 2026 analysis
that locates the counting collapse at the number-mapping stage, but only on simple images with one
object per image patch. Four open gaps: overlap and count have never been separated; stage-wise
evidence exists only for non-overlapping images; no study relates error to objects per image token;
no audit separates real enumeration from estimation.

### Ideas

Four strategies: break an assumption (A1, A2), resolve a contradiction in the literature (encoders keep
the count, yet it collapses later), push a quantity to an extreme (objects per image token), and
distance to an ideal. Ten ideas, seven of them claiming L3.

| Idea | Claimed, rated | Outcome | What the red team found |
| --- | --- | --- | --- |
| P-r1-01: count separately within depth layers instead of image tiles | L3, L2 | Survived | An existing partition-and-sum method (LVLM-COUNT) with depth as the cut |
| P-r1-02: measure at every model stage whether two overlapping objects can still be told apart | L3, L2 | Survived | Instance-binding probes moved into a VLM; a 2026 preprint already applies them to counting |
| P-r1-03: teach the image encoder, without counts, which of two overlapping shapes owns each boundary | L3, L2 | Survived | Occlusion order as a training signal is established (InstaOrder, OCFusion) |
| P-r1-04: counting collapses because attention saturates in the heads that read the objects; fix with a small offset in those heads | L3, L2 | Survived | The explanation is a published proposition and the fix is a published operator (ZeroTuning): two published parts combined |
| P-r1-06: late layers do not erase the count, a prior from the question displaces it; subtract that prior | L2, L2 | Survived | Both the account and the subtraction are published for counting |
| P-r1-07: give extra image tokens only to crowded regions | L3, L2 | Survived | A known mixed-resolution scheme (Quadformer), already used in frozen models |
| P-r1-08: count error depends on one variable, objects per image token, and flips from under- to over-counting | L3, L2 | Survived | Tokens-per-object sweeps exist; only the over-counting regime is new |
| P-r1-09: read candidate object locations from the model's own attention, give them as text, then count | L3, L2 | Survived | Attention-based localisation plus point-then-count, with no new interaction |
| P-r1-10: read the count from an intermediate layer, chosen per image, before text priors overwrite it | L2, L2 | Survived | Published layer-selection methods for hallucination (DaID, CALRD), applied to counting |
| P-r1-05: the encoder's sense of number is really covered area, so overlap causes under-counting | L2, L1 | **Eliminated** | An existing study already ran this control and found the opposite: answers follow number, not area |

### Tournament ranking

72 matches (9 ideas, every pair, both orders). Verdicts changed with order in 19% of criterion
judgments.

| Rank | Idea | Overall | Significance | Contribution | Grounding | Experiment | Risk |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **1** | **P-r1-04** attention saturation | **1.12** | 1.6 | 0.3 | 2.8 | 1.6 | -0.8 |
| 2 | P-r1-03 boundary ownership | 0.95 | 2.4 | 2.2 | 0.7 | -1.0 | 0.4 |
| 3 | P-r1-08 objects per token | 0.75 | 0.9 | 3.3 | -1.2 | 0.5 | 0.2 |
| 4 | P-r1-01 depth layers | 0.65 | -1.3 | 0.3 | 1.1 | 0.5 | 2.6 |
| 5 | P-r1-09 attention peaks as hints | 0.07 | -0.3 | 1.0 | -1.8 | 1.3 | 0.2 |
| 6 | P-r1-02 stage-wise separability | -0.09 | 1.6 | -0.3 | -1.5 | -0.5 | 0.2 |
| 7 | P-r1-07 extra tokens for crowds | -0.79 | -0.9 | -1.3 | 0.2 | -0.5 | -1.4 |
| 8 | P-r1-10 intermediate-layer readout | -1.29 | -2.4 | -3.4 | -0.3 | -0.3 | -0.1 |
| 9 | P-r1-06 prior displacement | -1.37 | -1.6 | -2.2 | -0.1 | -1.6 | -1.4 |

**Why P-r1-04 won.** It was the best grounded and the most cleanly testable idea, and it answers the
user's question as asked: a measured explanation confirmed by a fix. It was also rated the riskiest of
the top four, since its parts are published. **P-r1-03** was rated more significant and with more
potential, but harder to test cleanly. **P-r1-08** had the highest contribution potential but weak
grounding. A formula that weights risk or significance more could pick P-r1-03.

## What worked well

1. **Unattended and reliable.** Both campaigns ran from question to ranked shortlist with no human
   input and no crash; every stage passed its validator.
2. **Intake lifts the question well.** Both narrow benchmark targets became general problems with
   explicit, attackable assumptions, and the chosen lifting followed the user's stated taste.
3. **The red team is specific and checkable.** Every downgrade names the paper that already does the
   core of the idea, and says what is left.
4. **The tournament explains its choice.** The five ratings show why an idea won and what it trades
   off.
5. **Affordable.** About $95 and 70 minutes per campaign.

## What needs attention

1. **No idea is genuinely new.** 0 of 20 ideas "held"; all 17 survivors are thin at L2. Across all
   four L2 runs so far (these two plus `kv-cache-l2` and `anomaly-seg-l2`), 32 of 39 ideas survived,
   all thin at L2. The generator aims at L3 but does not reach it.
2. **At an L2 bar, the red team filters little.** 17 of 20 ideas survived, so the ranking falls almost
   entirely on the tournament.
3. **The judge is sensitive to order.** Verdicts changed when the ideas were swapped in 16% and 19% of
   judgments, close to the 20% at which the design says to switch to a debate prompt or another judge.
4. **The winner depends on an undecided formula.** In both cases the top ideas trade criteria against
   each other, and another weighting could change the winner.
5. **The budget check is not enforced.** `agent-recovery`'s contract says it does not fit the budget,
   yet the run went on; a real campaign must stop at the G0 gate.
6. **Recent preprints decide novelty.** Many downgrades cite 2026 arXiv papers, so novelty must be
   checked again close to submission.

## Cost and time by step

| Step | `agent-recovery` | `vlm-counting` |
| --- | --- | --- |
| Intake (3 stages) | $3.55, 8 min | $3.73, 8 min |
| Literature map | $8.03, 20 min | $7.19, 16 min |
| Idea generation | $14.64 | $11.58 |
| Red team (10 ideas in parallel) | $33.18 | $33.90 |
| Ideas and red team, wall time | 30 min | 30 min |
| Tournament | $33.79, 11 min | $43.65, 15 min |
| **Total** | **$93.19, 69 min** | **$100.04, 69 min** |

The red team and the tournament are about 70% of the cost. The tournament grows with the square of the
number of survivors (n ideas give n(n-1) matches); capping the pool or using the planned Swiss pairing
would cut it.

## Recommended next steps

1. Decide the overall score formula (weights, how risk counts), then re-rank these two runs and check
   whether the winners change.
2. Decide whether thin-at-L2 should be enough to enter the tournament, or whether ideas that hold, or
   come close to L3, should be preferred.
3. Push the generator past L2, for example by having it check its claimed new component against the
   literature before claiming L3.
4. Reduce order sensitivity: debate prompt for the top pairs, or repeat their matches.
5. Enforce the resource check: stop when the contract says the campaign does not fit the budget.
6. Run the two remaining cases (`vit-ptq`, `tgraph-shift`).
