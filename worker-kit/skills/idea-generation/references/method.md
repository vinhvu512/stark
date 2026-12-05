# Where each rule comes from

The rules in `SKILL.md` assemble patterns that appear in the auto-research systems ARF reviewed, never all
in one system. "[D03]" is ARF skill-definition doc 03, "Idea generation and novelty checking"
(`skill_definitions/`), with its section; "[PRD]" is ARF PRD v0.2.

## Sources

- **[D03]** compares the idea-generation and novelty-checking steps of 29 systems with code and paper
  citations; §5 lists patterns and anti-patterns, §6 the recommendations this skill implements.
- **[PRD]** §3.1 (starting from a paper anchors on patching), §3.3 (novelty judged on the proposal by the
  generator's family), §3.4 (single-number objectives drift to tuning), §7.1 (Contribution Ladder), §9
  rule 2 (search around which assumption to break), FR-N2 (operators and archive), FR-N3 (idea bundle),
  FR-N7 (stopped directions are never regenerated), FR-X6 (tuning goes to a classical optimizer).
- **[Si]** Si et al., ICLR 2025 and 2026: LLM ideas were rated more novel than experts' ideas (5.64 vs
  4.84) but lost that advantage after execution, so a proposal-time novelty score must not decide what
  counts (PRD §2.2).

## Rules and their evidence

| Rule | Evidence |
| --- | --- |
| One operator per call, several operators per round, chosen from the map | Operator menus let a system log and tune its mix (AlphaEvolve weighted prompts, ShinkaEvolve patch types, ARIS lenses). AI Scientist v1, with no menu, produced "very similar ideas across different runs and even models" [D03 §3.1, §5.1 item 6]. In ARF's kv-cache eval (v1.2.0), one `break_assumption` call per run returned the same "regenerate evicted state from token ids" idea in all three runs, with 2 mechanism types among 3 ideas; a single operator per round narrows the pool. Project decision 2026-12-02: choose about four operators from the map with reasons, one optional exploration slot, never at random |
| Merge ideas that share a mechanism across operators; record sources and reason | Different operators reach the same move from different starting points (a broken assumption and an oracle gap can both yield "keep the tokens an oracle would keep"); counting them twice inflates diversity. ERA and InternAgent deduplicate by mechanism, not by wording [D03 §3.28] |
| At least five distinct mechanisms before refutation-scan, more operators when short | DeepScientist widens the slate "when all candidates share a mechanism family" [D03 §3.8]; project decision 2026-12-02 |
| `break_assumption` with hard / soft / hidden classes | Boden's constraint manipulation in AI-Research-SKILLs: "The most productive move is often exposing and dropping a hidden constraint"; Co-Scientist's assumption identification; ScientistOne's `twist` field records the broken assumption, and its winning idea was unconventional [D03 §3.5, §3.15, §3.23]; [PRD] §9 rule 2 |
| Transfer needs a structural mapping and a reason it is non-obvious | AutoSOTA's A+B leap (diagnose A's bottleneck, import B from another field); EvoScientist's challenge–insight tree (insights not yet applied to a challenge are transfer openings); structure-mapping analogy in AI-Research-SKILLs [D03 §3.21, §3.9, §3.5] |
| `merge_lines` defaults to L1 unless the interaction is a new mechanism | ERA's recombination of idea trees beat both parents in 24 of 55 cases, but those are hybrids of known methods [D03 §3.28]; [PRD] §7.1 defines L1 as a motivated combination |
| `unify_abstract`, `oracle_gap`, `extreme_regime`; anomalies in the diagnostic lens; transfer across time | Project decision 2026-12-02, from how original A\* papers were built: unifying families into one general form (score-based SDEs), approximating an oracle (heavy-hitter eviction; IO-aware attention), pushing a quantity to an extreme (few-shot at scale; 1-bit models), explaining an anomaly that is not a failure (attention sinks; ViT registers), and reviving a line once its blocker is gone (state-space models). The six earlier operators had no move for any of these |
| Contradiction and diagnostic lenses | ARIS's five lenses include `contradiction` and `diagnostic` for directions whose contribution is a finding [D03 §3.7] |
| Diverge to 4–8 per call, bundle k, keep the rest in reserve; record every drop | DeepScientist code: "a small but meaningfully varied slate, usually 6-12 raw ideas"; widen when all candidates share a mechanism family; ARIS keeps an Eliminated Ideas table [D03 §3.8, §3.7] |
| "Packaging, not novelty"; one mechanism | ARIS brainstorm bundle: "Simple at the core: one mechanism, few moving parts"; research-refine forbids "multiple parallel contributions just to chase score" [D03 §3.7] |
| Tuning ideas are L0 and rejected | AutoSOTA's quotas still left 33% parameter-optimization runs, so a low priority is not enough; DeepScientist: "default rejection applies to decorative tweaks" [D03 §3.21, §3.8]; [PRD] FR-X6 |
| Never self-score novelty | Proposal-time scores add little and mislead execution order (ScientistTwo sorts seeds by a novelty score from two retrieved papers) [D03 §5.2 item 11]; [Si]; AI Scientist v1's self-rated fields were never used [D03 §6.6] |
| Ground ideas in map ids; describe mechanisms without names | ScientistOne: "`grounded_in` entries must appear verbatim in the brief"; ERA: "DO NOT mention the algorithm by name", which lowers recall of memorized papers [D03 §3.23, §3.28] |
| Delta statement against at least 3 named neighbours | ARIS: state "the delta in one sentence a reviewer could verify"; ScientistOne `most_similar_in_brief` + `key_difference`; a verdict without a named neighbour is not auditable [D03 §5.1 item 4] |
| Rival explanations with a way to rule each out | K-Dense hypothesis-generation names nine rival classes and requires a falsifier per prediction; ScientistTwo's Ablation Critic rejected a winning idea whose gain came from EMA and label smoothing [D03 §3.6, §3.22] |
| Mechanism measurement in the hypothesis | System design §4.3: "if the idea says it reduces X, measure X"; no surveyed system instruments the mechanism [D04 §5.2] |
| Drop only for evidence, banlist or tuning; every judgement of value becomes a flagged risk | In ARF's own kv-cache recall eval, the generator dropped a candidate as a trivial derivation that matches DuoAttention (ICLR 2025) and one as a duplicate that matches HeadKV and Ada-KV (2025), with no paper named. In the blind eval (cutoff 2026-06-30), a candidate dropped as `below_bar_zone` matched a paper published after the cutoff. K-Dense forbids automatic rejection of hypotheses [D03 §3.6]; proposal-time judgements of value are unreliable [Si]. Project decision 2026-12-02: below-bar, low level, packaging, unclear and "obvious" are risk flags that refutation-scan checks |
| Aim at the aspiration (one level above the minimum, at most L4), claim only what the argument supports | In ARF's thin-greenhouse eval (v2.1.0, minimum L3), 10 of 11 ideas claimed L3 and refutation-scan re-rated all of them to L2 or L1, so none survived. Project decision 2026-12-03: the minimum comes from the contract, the generator aims one level higher, and an honest idea at the minimum is a full idea |
| Pre-mortem before returning | DeepScientist's pre-idea draft (hidden assumptions, local-optimum lock-in, strongest outside-family alternative, strongest rejection case, cheapest falsification); EvoSkills' "Could a strong PhD derive this in one afternoon?" [D03 §3.8; D07 §3] |
| Banlist never pruned, including renamed variants | ARIS reserves 1,400 characters for failed ideas; InternAgent regenerates at ≥ 0.7 similarity to a failed record; [PRD] FR-N7 [D03 §5.1 item 9] |
| Fresh context, no view of other calls' ideas, never rank own ideas | K-Dense: independent generation before exposure; ARIS: the executor may generate, only another family may accept [D03 §3.6, §3.7, §5.1 item 3] |
| A quick prior-art check per bundle: 4 abstract-only searches, then hand off | Co-Scientist's initial review "quickly discards flawed, non-novel" hypotheses before the full, search-backed review [D03 §3.15]; ShinkaEvolve and OpenEvolve put a cheap filter before the expensive judge, and the cheap stage gives most of the gain [D03 §5.1 item 2]; AutoResearchClaw's `check_novelty` uses at most 5 queries [D03 §3.11] |
| Queries by mechanism, other terminology and effect; relevance sort, never citation sort | ERA: naming the algorithm lowers recall of memorized papers [D03 §3.28]; AI Scientist v2 re-sorts by citations, which "biases the 10 visible results toward old, highly cited work, the opposite of what a novelty check needs" [D02 §3.2] |
| A fourth query names only the mechanism, with no problem words | In the v2.0.0 kv-prior-art eval, 13 of 18 ideas were rated L2 by refutation-scan because a paper had the same mechanism in another setting (video memory, compression, head budgets); the three problem-bound queries found 13 of the 68 covering papers |
| L3 over a covered mechanism must name a new component; otherwise L2 | Same eval: 17 of 18 ideas claimed L3 and all 18 were rated L1 or L2; in 11 the covering paper was in the map and the generator listed it as a neighbour or suspect. refutation-scan rates `same_mechanism_other_setting` as `DELTA_THIN`, so the generator applies the same rule |
| The quick check only drops an idea with same problem and same mechanism in a quote; anything less is a suspect | Denario's "not novel" needs a paper that "significantly overlaps with the idea and applies it to the same type of data" [D03 §3.24]; a wrong kill here is final while a suspect is rechecked |
| "Nothing found" is not a pass; budget exhaustion is `incomplete` | K-Dense forbids "claim novelty because a quick search found nothing" [D03 §3.6]; AutoResearchClaw reports `insufficient_data` instead of a perfect score when nothing is retrieved; Denario forces "novel" and AI Scientist v1 forces "not novel" when the budget runs out, two opposite silent biases [D03 §3.1, §3.11, §3.24] |
| The generator never decides novelty from its own check | AI Scientist v1: "the automated novelty check and search are self-assessed by each model for its own ideas" (§6) [D03 §3.1]; [PRD] §3.3 |
| A deterministic validator before anything else sees the idea | The Agentic Scientist's typed `IdeaArtifactsError`; ARIS's receipt gate: "A heading and a done self-report therefore cannot satisfy their evidence obligation" [D03 §3.3, §3.7] |

## What this skill does not do, and who does

| Not here | Where |
| --- | --- |
| Deduplicating against the whole Ledger by embedding | Control plane, after this task (D03 §6.2 "Ledger dedup") |
| Deciding whether prior work already did the idea, beyond an obvious duplicate in an abstract | `refutation-scan`, another model family when available |
| Ranking ideas | `tournament` |
| Running the stages, in parallel, and the next round when `needs_more` is set | Control plane (`rounds.md`) |
| The target cell; forcing `break_assumption` after a run of L1 merges | Control plane (D03 §6.2 "Anti-incrementalism trigger") |
| The level that counts | `contribution-grading`, after execution |
