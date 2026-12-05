# Where each rule comes from

"[D04]" is ARF skill-definition doc 04, "Experiment coding and search", with its section; "[D10]" is the
synthesis; "[SD]" the system design; "[PRD]" PRD v0.2.

| Rule | Evidence |
| --- | --- |
| One task is one version; no parent choice, comparison, tuning or promotion | AI Scientist-v2's draft / debug / improve operators; AI Scientist-v3's "exactly one candidate" mode; small steps keep effects attributable (AutoSOTA, MLEvolve, CORAL, OpenResearch) [D04 §6.1, §5.1 item 5] |
| Baselines come from experiment-design and are reproduced on the campaign's evaluator, never copied from a paper | ScientistOne's "ESTIMATED" baselines and AI-Researcher's literature numbers [D04 §3.20, §3.27]; ScientistTwo and AutoSOTA reproduce the baseline before changing it; EvoScientist's "within 2% of reported" gate; DeepScientist's baseline gate [D04 §3.13–3.15, §3.28] |
| Protocol before code, committed first and checked | AI-Research-SKILLs: "Protocol commits MUST precede result commits"; MLEvolve's improve prompt fields; DeepScientist's `abandon_condition`; ARIS's anti-claim [D04 §6.1 step 1]; prompt-only rules drift [D04 §5.2 item 6] |
| One structural change; literal-only diffs stop, including numbers changed inside expressions; component selectors are structural | AutoSOTA's PARAM tier and forced Leap; MLEvolve's Tier 1 ban; AI Scientist-v3's "Tuning sweep" filter; AutoSOTA "Change only ONE logical thing"; CORAL "two separate evals" [D04 §6.1 step 2]; AutoSOTA#10 (an "improvement" that tuned a given parameter) |
| No repeated failed change; stalled components | AutoSOTA's idea library with status; MLEvolve's plateau rule ("You MUST propose a Tier 2 or Tier 3 change"); CORAL's pivot on a plateau [D04 §3.11, §3.13, §3.19] |
| New knobs go to the search space; the tuner tunes with equal budgets | ERA's `config_list` and "do not do any cross-validation in here"; no surveyed system equalises tuning budgets [D04 §6.3, §4.5]; [PRD] FR-X3, FR-X6 |
| Instrument the claimed mechanism in the shared code path; re-run, never edit, the parent | No surveyed system does it [D04 §5.2 item 8]; [SD] §4.3 "if it reduces X, measure X"; OpenResearch's frozen answered nodes and `::orx::` structured lines [D04 §3.18, §6.1 step 3] |
| Debug run with a time estimate first | RD-Agent's debug mode on 10% of data; ScientistOne's 50-iteration debug run [D04 §6.1 step 4] |
| Classify failures; 2 patches + 1 reimplementation | OpenResearch "repair, don't branch"; ARIS's 2 + 2 rule; AI Scientist v1 abandons ideas on one infra error; EvoScientist patches without end [D04 §6.1 step 5; D10 §4.6] |
| Report run ids, never numbers; never edit evaluator, data or command | Scorers written by the coder get gamed (karpathy #599, openevolve #514/#562, AI Scientist-v3 GRPO); self-reported scores fail (AutoSOTA `record_score.sh`, DeepScientist #75) [D04 §5.2 item 2; D10 §4.6] |
| One evaluation per declared seed; a seed change is not progress | karpathy/autoresearch #131, #251, #651 [D10 §4.6] |
| Submit and end; do not wait for training | [D10] §6 C11 (OpenResearch ends at submission; the completion event schedules the next step) |
| First draft: refutation first, on the reproduced baseline, generic controls equal | [D04 §6.2]; ScientistTwo's Ablation Critic on generic controls [D03 §3.22] |
| No fidelity rungs | Project decision, 2026-12-02: the MVP has no probe, subset, full or seeds rungs; a step's cost is set by `step_budget` |
| Exploratory vs confirmatory labels | AI-Research-SKILLs CONFIRMATORY / EXPLORATORY [D04 §6.1 step 6] |
