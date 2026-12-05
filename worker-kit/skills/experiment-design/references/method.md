# Where each rule comes from

"[D04]" is ARF skill-definition doc 04, "Experiment coding and search"; "[D05]" doc 05, "Analysis,
figures and claims"; "[SD]" the system design; "[PRD]" PRD v0.2; "[PP]" the ARF pain-point study.

| Rule | Evidence |
| --- | --- |
| A separate design step after the idea is selected, before execution | The contract defers `baselines`, `datasets_and_splits`, `ablations`, `experimental_protocol` (project decision, 2026-12-02: they depend on the idea; fixing them earlier guesses or constrains the search) |
| The user decides each field; the agent still searches and recommends | Project decision, 2026-12-04: take the user's benchmarks, datasets and baselines when given, still search the literature review for suitable ones, and ask per field whether to keep the user's setting or take the agent's; intake's interactive stages are the model (question, options, recommendation, default) |
| Claims first; every experiment defends a claim; anti-claim | ARIS `/experiment-plan`: `MAX_PRIMARY_CLAIMS 2`, the anti-claim, "If it does not change a reviewer belief, cut it" [D04 §3.16]; ScientistOne: "Experiments must include at least one ablation that isolates the core claim" [D04 §3.27] |
| A development base chosen apart from the comparison set, by mechanism compatibility, reproducibility, code quality, license and room for the delta, not stars or recency; breadth (2 papers, 2 families), waivers with evidence, a per-campaign gap assessment and a transfer test when feasible | Project decision, 2026-12-04: the strongest method is not always the best code to build on, but a gain on a weak base may not hold on a strong one; one paper may hold several roles, yet one comparison does not convince a reviewer |
| Comparisons by role, at most three families | ARIS `MAX_BASELINE_FAMILIES 3` [D04 §3.16]; 11 of the 13 AI-scientist system papers with public reviews were criticised for weak or unfair baselines [PP] |
| Baselines re-run, never copied; reproduced within a tolerance | ScientistOne's "ESTIMATED" baselines, AI-Researcher's literature numbers [D04 §3.20, §3.27]; EvoScientist's "within 2% of reported" gate; AutoSOTA's Phase 0; DeepScientist's baseline gate [D04 §3.13–3.15] |
| Equal tuning budget and compute for every arm | [PRD] FR-X3; "No system enforces equal tuning budgets for method and baseline" [D04 §5.2 item 5] |
| Ablations against generic controls | ScientistTwo's ablation critic veto (EMA and label smoothing) [D04 §3.28] |
| Separate selection and report splits; holdout per policy | Selecting on the test set: ScientistOne on MLE-Bench, ERA demo, RD-Agent#1387 [D04 §5.2 item 3]; [SD] §6 |
| Pre-registered decision rules | AI-Research-SKILLs: "Lock evaluation criteria upfront to prevent unconscious metric gaming" [D04 §3.21] |
| Code links from a tool, numbers as quotes | Hallucinated citations and numbers in AI-written papers [PP]; ScientistOne traces every claim to its evidence [D05] |
| An adaptive loop with versioned amendments; locked fields; only selection-split evidence; sealed test-split reproduction, contamination when used | Project decision, 2026-12-04: experiment-design revises the plan from what the search finds, without seeing the report split; pre-registration in the sense of AI-Research-SKILLs ("Lock evaluation criteria upfront") applies to each version |
| Ablations per mechanism group, with a declared validity check and interpretation rule | Project decision, 2026-12-04: the ledger gives candidate mechanisms; one mechanism may span several commits; PRD FR-X4 (one-change ablations from code diffs); ScientistTwo's ablation critic on generic controls [D04 §3.28] |
| Discovered claims exploratory, with provenance, a confirmatory protocol and a registered hypothesis set | Project decision, 2026-12-04; Holm or Bonferroni over all claims, registered before unsealing |
