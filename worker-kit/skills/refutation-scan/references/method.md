# Where each rule comes from

"[D02]" and "[D03]" are ARF skill-definition docs 02 ("Literature review and frontier scan") and 03
("Idea generation and novelty checking") in `skill_definitions/`, with their sections. "[PRD]" is ARF PRD
v0.2; "[SD]" the system design v0.1.

## Why this skill exists

No surveyed system has a real refutation scan [D02 §5.3]. Novelty checks stop at "I found nothing
similar", search with keywords over abstracts, decide with a binary label, and never look at the
forward citations of the nearest neighbour, where an anticipating paper usually sits. The evidence:

- Co-Scientist rated 200 published hypotheses at 6.14 novelty without search and 2.38 with search
  [D03 §3.15]: retrieval is what makes a novelty judgement mean anything.
- AI Scientist v1 labelled 49 of 51 ideas novel; Beel et al. found 12 of 12 [D03 §3.1; PRD §2.2].
- Gupta and Pruthi: 24% of 50 LLM-generated research documents were paraphrases or substantial
  borrowings, and plagiarism detectors caught none [PRD §2.2]. Lexical similarity cannot find them.
- The PRD's highest risk is a judge that calls existing work new (§15.1), and only the post-execution
  audit counts toward the SLA, so this scan must not pass what it has not searched.

## Rules and their evidence

| Rule | Evidence |
| --- | --- |
| Red team from another model family; no access to the generator's reasoning | ARIS: the executor may generate, only another family may accept (Type-B gate); K-Dense: adversarial review "by a reviewer who did not originate the idea"; [PRD] §3.3, FR-N4; [SD] §4.4 hard rule [D03 §3.7, §3.6, §6.3] |
| Decompose the delta into 3–5 claims | ARIS novelty-check Phase A: "3–5 core claims that carry the claimed delta" [D03 §3.7]; [D02 §6.3 step 2] |
| ≥ 3 query formulations per claim: name-free, other vocabularies, setting | ARIS: ≥ 3 formulations per claim; ERA's name-free summaries; [PRD] §15.1: search by mechanism, not keyword [D03 §3.7, §3.28; D02 §6.3 step 3] |
| Forward citations of every nearest neighbour | Missing in every surveyed system; the most likely place for a paper that already made the move [D02 §5.3, §6.3 step 3] |
| Read method sections of the top candidates | Mechanisms are often absent from abstracts; ARIS WebFetches related-work sections; DeepScientist requires 5–10 close papers grounded in retrieval [D02 §6.3 step 4; D03 §3.8] |
| Per-component labels with "no evidence" explicit | PaperQA2 ContraCrow: 11 labels with explicit "lack of evidence"; Co-Scientist's two-list novelty review [D02 §6.3 step 5] |
| Observation verdicts on the hypothesis | Co-Scientist's observation review: already explained / other explanations more likely / missing piece / neutral / disproved [D03 §3.15] |
| Contradiction pass on the effect | K-Dense research-lookup's "contradictory" facet: null, negative and replication results [D02 §6.3 step 6] |
| "No named paper, no REFUTED" | ARIS NOVELTY VERDICT LIMITS: "ABANDON has exactly one qualification: a specific published paper already contains this result — name that paper" [D03 §3.7] |
| REFUTED means same mechanism plus claim in the same setting | DeepScientist's definition: closest prior work "already make[s] the same mechanism-plus-claim combination" [D03 §3.8] |
| `INSUFFICIENT_SEARCH` is never a pass | Denario forces "novel" at its round cap (fail-open); AI Scientist v1 fails closed; neither logs why [D03 §5.2 item 1]; ARIS reports rate-limited checks as `pending` [D02 §6.3 step 6] |
| No permissive tie-break | ARIS tells its judge to "choose the more permissive one" because later pilots catch false passes; ARF's SLA counts false passes (SLA-N2), so this skill leans to more evidence, and still kills only with a named paper [D03 §6.3] |
| "Not located within the documented search boundary" | K-Dense hypothesis-generation: "A search can establish what was searched, not universal absence" [D03 §3.6] |
| Steelman the strongest candidate | [D02 §6.3 step 7]: a "not found" verdict must name the strongest candidate and say why it fails, so the kill reviewer can check the argument |
| Concurrent work is reported, not a veto by itself | ARIS: "Concurrent or competing work is not a veto. That is a race"; [PRD] §15.2: reposition or cite [D03 §6.5] |
| Every cited paper verified; every quote checked against fetched text | ARIS `verify_papers.py`; an unresolved citation turns the verdict into INSUFFICIENT_SEARCH [D03 §6.3 "Output"] |
| Save queries for the daily watch | [PRD] §15.2; [D02 §6.3 step 9] |
| Not sorted by citation count | AI Scientist v2 re-sorts by citations, burying recent close neighbours [D03 §5.2 item 5] |

## Model family under the MVP

ClickUp ARF-01 runs the MVP on one model family, with the different-family rule switched off. The skill
cannot enforce the family; it keeps the parts that do not depend on it: no generator reasoning in the
inputs, a refuting stance, the steelman, and verdict rules checked by a script. The dossier should say
that audit 1 ran on the generator's family until the second family is configured.

## How the verdict is measured

The skill's quality is its catch rate on a seeded prior-art set (paraphrased ideas from real papers,
PRD §8) and its false-kill rate on sampled `REFUTED` verdicts (SD §7.2). Every miss a reviewer finds
later is added to the seeded set (PRD §15.1).
