# Where each rule comes from

No surveyed system lifts an input into a contract: "No system scans for an assumption" [D02 §5.3]. Most
rules therefore come from the PRD and the contract design, with hooks from the skill-definition docs.
"[Dnn]" is ARF skill-definition doc nn (`skill_definitions/`); "[PRD]" is PRD v0.2; "[SD]" is the system
design v0.1; "[Contract]" is the Define Contract Component deck.

| Rule | Evidence |
| --- | --- |
| A required form (question and conference) instead of arbitrary input | Project decision, 2026-12-02: a campaign starts only from a verified research question and a CORE B+ conference; GPT Researcher's stubbed clarifications and ScientistOne's paper-only start [D09 §5.5, PRD §3.1] show what happens when intake guesses intent |
| Conference checked in code against CORE ICORE2026, B and above | [PRD] §7.1 tiers; project decision to drop tier C and workshops, 2026-12-02; CORE portal export of 2026-12-01 (`scripts/core_ranks.json`) |
| Question criteria: a question, an object, an answer criterion, one question, computational, venue fit, ethical | Heilmeier Catechism; FINER criteria (Hulley et al., *Designing Clinical Research*); U. Alon, *Molecular Cell* 2009; R. Hamming, "You and Your Research" (`question-check.md`) |
| Rewrites suggested, never applied silently; any change is checked again | ARF's own: an edited question is a new question, and SLA-N7 counts silent contract changes |
| Venue taste predefined per cluster of conferences, short and calibrated later | Project decision, 2026-12-02; [PRD] §3.8 (taste as a one-off spec is a failure) and §7.1 (calibrate on real reviews); reviewer guidelines differ by community (e.g. ACL's required Limitations section, NeurIPS's paper checklist) |
| User taste from four fixed, optional questions with examples; empty means none | Project decision, 2026-12-02; [Contract] slide 3 (every gap is logged, never guessed) |
| Lifting decided with the user from 2 or 3 options | [Contract] slide 3; [PRD] §9 rule 2; a single proposed framing is a decision taken for the user, and the right level depends on what the user will spend the campaign on |
| Seven blocks; no `stop_rules` block in the MVP | [PRD] §9 lists seven; project decision, 2026-12-02: the [Contract] slide 7 `stop_rules` block is dropped for the MVP, because kill rules belong to kill-review and the idea loop (defined later) and the critical stops are in `autonomy` |
| Lift concrete inputs and list hidden assumptions with ids | [PRD] §9 rule 2 and §3.1 (starting from a paper anchors on patching); [Contract] slide 3 (lifting moves the search from L1 toward L3–L4); Co-Scientist's assumption identification and Boden's constraint manipulation [D03 §3.15, §3.5]; the ids are what idea-generation's `break_assumption` operator and frontier-scan's assumption status refer to |
| Three tests for the lifted problem | ARF's own: a problem that names a method cannot be broken by another method; requiring several solution families is the standard test that a problem is not a method in disguise |
| Limitations are not assumptions | [PRD] §9 risk "anchoring on patching limitations"; [PRD] §3.1 |
| Assumption classes hard / soft / hidden | Boden via AI-Research-SKILLs: "The most productive move is often exposing and dropping a hidden constraint" [D03 §3.5]; ScientistOne's `twist` field [D03 §3.23] |
| Fix metric and direction once, with pre-registration | ScientistOne's `metric_mismatch` and MLEvolve's direction check show direction re-decided downstream [D10 §4.1, D05 §6.2]; AI-Research-SKILLs: "Protocol commits MUST precede result commits" [D05 §3]; [D05 §6.8] maps pre-registration to intake |
| Minimum effect and seed budget named before any run | Seed noise read as signal in karpathy/autoresearch issues [D10 §4.7] |
| Only problem-level evaluation at G0; baselines, datasets and splits, ablations and protocol after an idea is selected, before execution | Project decision, 2026-12-02: they depend on the idea, and fixing them before it exists either guesses or constrains the search; pre-registration still precedes every result ("Protocol commits MUST precede result commits" [D05 §3]) |
| `stop_each_phase` is the user's only autonomy choice, recommended in the MVP; the five critical stops are mandatory, with activation conditions that ignore minor issues | Project decision, 2026-12-02; [PRD] §9 escalation triggers; a stop that fires on every small change is ignored, one that never fires lets the agent change the rules ([PRD] §3.6) |
| No automatic submission: `auto_submit` always false | Project decision, 2026-12-02: the user submits every paper |
| Bar never below the tier minimum; never lowered silently | [PRD] §7.1 table, SLA-N7 ("times the bar or tier was lowered without approval: 0") |
| Below-bar check with three options | [PRD] §9 rule 4 |
| Every default recorded as an intake assumption | [PRD] §9 rule 1; [Contract] slide 3 ("every gap becomes an explicit, logged assumption") |
| Questions only at stages 1, 2 (taste) and 3, only those that change the contract; a worker never waits | [PRD] §9 rule 3; [D10] §6 C6 (separate runs, the control plane relays); stubbed clarification in GPT Researcher [D09 §5.5]; ARIS bans "ask, then continue if there is no response" [D09 §5.5] |
| No scaling rungs in the MVP: estimate one idea run and one idea round | Project decision, 2026-12-02 (a pool of at least 5 ideas, the best one run, more ideas when it is killed) |
| Resources estimated by the factory, with options when they do not fit | [PRD] §5.1 and FR-O6; [Contract] slide 4 |
| No paper from memory | Citation hallucination in AI Scientist v2 [D02 §3.2]; the same `lit.py` rule as frontier-scan |
| Strong model, high effort | [SD] §4.4: "A mistake here sends the whole campaign the wrong way; it runs once, so cost is low" |

## What this skill does not do, and who does

| Not here | Where |
| --- | --- |
| Showing the form, running `check_input.py`, relaying questions, opening G0, versioning the contract | Control plane (ARF-35) |
| Mapping the field | `frontier-scan` |
| Proposing directions | `idea-generation` |
| Per-direction resource estimates | G1 portfolio, from the idea bundles |
