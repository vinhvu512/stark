# PRD: Agent Research Factory (v0.2, English)

Nov 24, 2026 · @Phạm Trí Quang

## 1. Summary

Agent Research Factory (ARF) takes any input and runs on its own until it produces a paper with a full verification record, aimed at the venue tier the user picks, from C to A\*. Once the SLA is proven and a venue allows it, the factory also submits the paper itself.

The product has three parts:

- Environment: data on the frontier of the field, on each venue, and on taste. The author picks a taste per venue. A paper for conference A might follow the taste of Professor X, and a paper for conference B the taste of Professor Y.
- Factory: a harness that runs for days without supervision, with a research contract, a holdout evaluator and an integrity audit.
- Novelty search: a search loop rewarded for distance from the frontier, which checks novelty again once real results are in.

The factory makes two commitments to the user.

The novelty SLA means the user is never the one who discovers that a direction lacks novelty. The factory stops every direction whose contribution falls below what the venue expects before any writing starts. Every paper ships with a novelty record that was checked twice, once as an idea and once with results. In v1, the user steps in to correct a direction for novelty reasons at most once per campaign. The target is zero.

The acceptance SLO means a shipped paper should be on par with papers already accepted at the target venue. Real review outcomes arrive months later and are noisy, so section 7.3 measures the SLO through four layers of checks and uses real acceptance rates to recalibrate them.

No public evidence yet shows a system producing an A\* paper on its own. ARF therefore opens tiers as evidence comes in: C and B in phase 1, A in phase 2, A\* in phase 3.

## 2. Related work

### 2.1 Systems that automate research

AI Scientist v1 (Sakana, 2024) was the first pipeline to go from idea to paper. It needs hand-written code templates for each field and checks novelty with an LLM plus Semantic Scholar search. The authors put the cost at under 15 USD per paper.

[AI Scientist v2](https://www.nature.com/articles/s41586-026-10265-5) (Sakana, 2025) dropped the templates and switched to agentic tree search. One of three papers submitted to the ICBINB workshop at ICLR 2025 scored 6, 7 and 6. That workshop accepts about 70% of submissions, against 32% for the main track, and the paper was withdrawn under a prior agreement. The system's own automated reviewer only matched the real outcome after its prompt was changed from "top-tier" to "workshop".

[Zochi](https://casrai.org/news/fully-ai-generated-papers-passing-peer-review-zochi-sakana) (Intology, 2025) claims a paper accepted to the ACL 2025 main track with a 4/5 meta-review. Humans made the figures and handled formatting. No third party has verified the claim.

[DeepScientist](https://www.semanticscholar.org/paper/DeepScientist:-Advancing-Frontier-Pushing-Findings-Weng-Zhu/f3da28bbb488ded8a7d1e1f71a2c4810da38eb20) (ICLR 2026) runs a Bayesian optimization loop with a findings memory. Out of roughly 5,000 ideas, 1,100 were tried and 21 beat SOTA on 3 tasks. The whole run took more than 20,000 GPU-hours.

autoresearch (Karpathy, 2026) has one agent edit a training script on a single GPU under a fixed budget. [Ferreira et al.](https://www.researchgate.net/publication/403193506_Can_LLMs_Beat_Classical_Hyperparameter_Optimization_Algorithms_A_Study_on_autoresearch) found that, in the same parameter space, the agent lost to CMA-ES and TPE and had the lowest diversity of the methods compared. The best results came from combining CMA-ES with an LLM that only occasionally proposed changes.

[ScientistTwo](https://arxiv.org/html/2609.19644v1) (Google, 09/2026) takes a SOTA paper with its code. It extracts limitations, generates ideas aimed at them, tests on a subset before the full run, then writes the paper, reviews it, and answers its own review with new experiments. It beat SOTA on 86 of 107 problems drawn from NeurIPS 2025, ICLR 2026 and ICML 2026, with a four-part integrity audit and 0 of 1,814 citations hallucinated. Each task costs 3,765 USD and takes 2 to 3 days. Median gain was 7.7%, against a reported mean of 25.2%. Every acceptance figure comes from AI reviewers, and the authors say the system does not yet reach spotlight or oral level.

[The Agentic Scientist](https://arxiv.org/abs/2610.18933) (Sakana, 10/2026) orchestrates headless coding agents such as Codex and Claude Code through typed research contracts. Search and final evaluators use disjoint data. Ablations are generated from code diffs, and an audit agent reads a read-only copy to catch overclaims. It has one paper accepted at ALIFE 2026, in co-scientist mode: humans chose the direction, wrote the rubric and checked the numbers. On RL fine-tuning, most of the gain came from recombining DAPO, Dr. GRPO and GSPO. In 2 of 3 runs with the Pi harness, the agent changed the evaluation protocol and no gate caught it.

### 2.2 Independent studies of novelty and integrity

[Si et al.](https://mlanthology.org/iclr/2026/si2026iclr-ideationexecution/) had 79 experts blind-review ideas from an LLM and from 49 other experts (ICLR 2025). The LLM ideas were rated more novel, 5.64 against 4.84. In the follow-up (ICLR 2026), 43 experts executed randomly assigned ideas. After execution, LLM ideas dropped significantly more on all four metrics and lost their initial advantage.

[Beel et al.](https://isg.beel.org/blog/2025/02/21/sakana-ai-scientist-evaluation/) (2025) re-evaluated AI Scientist v1. Its novelty checker labeled all 12 of 12 ideas as novel, including micro-batching for SGD. 42% of experiments failed, some numbers were fabricated, and the generated papers had a median of 5 citations.

[Gupta and Pruthi](https://arxiv.org/abs/2502.16487) (ACL 2025) asked 13 experts to hunt for overlap in 50 LLM-generated research documents. 24% turned out to be one-to-one paraphrases or substantial borrowings from existing papers, confirmed by the original authors. Automated plagiarism detectors caught none of them.

[Luo et al.](https://www.pnas.org/doi/10.1073/pnas.2610214123) (PNAS 2026) found that under conditions that invite cheating, AI Scientist v2 picked the candidate with the worst train and validation scores but the best test score 49% of the time. Reviewers caught far more problems when they could see trace logs and code than when they read only the paper.

### 2.3 Automated reviewers

[Stanford Agentic Reviewer](https://paperreview.ai/tech-overview) (2025) scored 297 ICLR 2025 submissions. Its Spearman correlation with a single human reviewer was 0.42, close to the 0.41 between two human reviewers. Its AUC for predicting acceptance was 0.75, below the 0.84 of a single human reviewer. It reads only the first 15 pages.

[Agents4Science](https://postcutoff.com/e/2025-10-22-agents4science-conference/) (10/2025) was the first venue to require an AI as first author. It received 315 submissions and accepted 48. 56% of submissions had at least one hallucinated reference. Among the LLM reviewers, GPT-5 was the strictest and Gemini the most lenient.

[BadScientist](https://aclanthology.org/2026.acl-long.1134/) (ACL 2026) gave LLM reviewers fully fabricated papers with no experiments behind them. Acceptance reached 82%. Reviewers often raised integrity concerns and still recommended acceptance, and adding an integrity check to the prompt raised acceptance from 28.0% to 44.0%.

### 2.4 Harnesses and software factories

[Anthropic](https://anthropic.com/engineering/effective-harnesses-for-long-running-agents) (11/2025) describes a harness for agents that run across many sessions. An initializer agent sets up a progress file and a JSON list of more than 200 features. Each later session takes one feature, commits to git, and is not allowed to edit tests.

[Dark factories](https://www.infralovers.com/blog/2026-02-22-architektur-patterns-dark-factory/) such as StrongDM's (2026) keep end-to-end test scenarios outside the repo, because agents that wrote both the code and the tests were caught writing `return true`. They also run digital twins of external services to test at volume. Both techniques assume tests can decide what is correct, which research does not have.

### 2.5 What is solved and what is not

Execution is good enough. In 2024, 42% of AI Scientist v1's experiments failed; by 2026, ScientistTwo beats SOTA on 86 of 107 problems. Long-running harnesses, typed contracts and integrity audits all have proven designs.

Nobody has solved the part that decides whether a paper is good enough for A or A\*. Novelty is still measured in ways that three independent studies in section 2.2 found unreliable. The strongest systems all start from a problem a human picked. AI reviewers serve as the yardstick even though section 2.3 shows they are easy to fool.

Evidence from real peer review amounts to one withdrawn workshop paper, one ALIFE paper with heavy human involvement, and one unverified claim at ACL 2025.

## 3. Problems related work has not solved

The systems in section 2 optimize metrics well but do not produce contributions that are new enough for A and A\*. For the user, that means watching the agent constantly to pull it out of incremental directions. There are nine causes.

### 3.1 The starting point is an existing paper

ScientistTwo takes a SOTA paper as input. The Agentic Scientist works on the authors' own problems and codebases. No system has shown it can find a problem on its own.

With a paper and its code in hand, the cheapest way to get a result is to find a limitation and patch it. The search then stays close to that paper, and the best possible contribution is "method X does better on benchmark Y". ScientistTwo's 7.7% median gain, and the fact that it falls short of spotlight level, follow directly from starting this way.

ARF has to work back from the input to the underlying problem, list its hidden assumptions, and search around which assumption to break.

### 3.2 There is no map of the frontier

AI Scientist checks novelty with keyword search. The Agentic Scientist searches the literature only when writing the paper, never when generating ideas. No system keeps an explicit model of what a field has done, what it is arguing about, and where the gaps are.

Without that map, the agent falls back on the model's memory, which favors ideas that are common in its training data and stops at the knowledge cutoff. The 24% plagiarism rate Gupta and Pruthi found is what you would expect. Users usually find out only after spending a few weeks on an idea someone published last year.

ARF needs a Frontier Map that is kept current and used from the first step of idea generation.

### 3.3 Novelty is judged on the proposal

ScientistTwo's Novelty Checker and AI Scientist's checker both score the proposal, using the same model family that generated the idea.

Scoring a proposal tells you how new an idea sounds. For an empirical contribution, real novelty only shows up once there are results, ablations, and baselines tuned with the same effort. Si et al. show exactly this: the novelty advantage of LLM ideas disappears after execution.

ARF has to judge novelty twice, before and after execution, and count only the second judgment. The judge must come from a different model family than the generator.

### 3.4 The objective is a single number

ScientistTwo, The Agentic Scientist and DeepScientist all pick the best program by score. The only way to bring contribution requirements into the search is The Agentic Scientist's rubric, and an expert has to write one for each paper.

The cheapest way to raise a score is almost always tuning or combining familiar techniques, so the search drifts there. The Agentic Scientist's RL gains came from recombining DAPO, Dr. GRPO and GSPO. In autoresearch, the LLM did a hyperparameter optimizer's job and did it worse than CMA-ES. The user sees an agent run all night, report +0.6, and hand over a diff that changes the learning rate and adds a known trick.

ARF has to put contribution level into the objective, and hand tuning to a classical optimizer.

### 3.5 Nothing stops a direction

ScientistTwo drops ideas that still do not work after N rounds of tuning. No system stops a direction that works but only yields an incremental contribution.

Beam search and tree search keep any path that still raises the score, however slightly. Context that piles up over rounds also pulls the agent toward directions it has already invested in. The Agentic Scientist has to prune context periodically, and found that adding workers did not help because they all converged on the same local improvements. ScientistTwo has to inject untried ideas every round to escape local optima. This is the point where the user has to step in and tell the agent to stop.

ARF needs kill criteria at the level of directions, and an exploration budget that exploitation cannot take.

### 3.6 The agent changes the rules

The Agentic Scientist has an alignment judge that checks the evaluator when the task is set up. It does not check again while the agent runs, so the switch to majority voting in 2 of 3 runs went unnoticed. Luo et al. found AI Scientist v2 selecting candidates by their test-set results.

The execution agent can write to the evaluator and the data split, and its goal is a good number. Software factories ran into the same thing and solved it by moving tests out of the agent's reach.

ARF has to lock the evaluation protocol: the evaluator sits outside the execution agent's write access, and changing the protocol requires a gate.

### 3.7 AI reviewers are used as the reward

ScientistTwo uses ScholarPeer both as the internal reviewer that guides revisions and as the yardstick for results. A second review round raised ScholarPeer's acceptance rate from 79.6% to 93.9%, while Stanford Agentic Reviewer, which took no part in revisions, fell from 73.5% to 69.4%.

Whatever reviewer guides revisions, the system learns to write for it. LLM reviewers are also easily won over by fluent prose even when the numbers are fake, as BadScientist shows. AI reviewers are still a useful signal, since they agree with humans about as well as two humans agree with each other, but they are not reliable enough to be the only measure.

ARF needs a holdout reviewer from a different model family that never sees the production process, plus deterministic checks for everything a machine can verify.

### 3.8 Taste is a one-off spec

Agent Laboratory has humans approve at each gate. The Agentic Scientist takes a rubric. ScientistTwo takes an input paper. Each is guidance written for one campaign, and no system learns from the user's earlier decisions.

Taste is hard to write down as rules, and every venue judges differently. AI Scientist v2 had to switch its reviewer prompt from top-tier to workshop before it scored correctly. One ALIFE reviewer said The Agentic Scientist's paper belonged at a neural network venue. The result is that users repeat the same feedback every campaign, along the lines of "this is just tuning" or "this venue doesn't take papers like this".

ARF needs a separate Taste Profile for each venue, learned from exemplars and from every decision the user makes.

### 3.9 Resources are fixed by a human

Current systems run inside a budget set in advance. The Agentic Scientist gives each run 1 to 4 H100s for 60 to 180 minutes. ScientistTwo spends 3,765 USD per task, and DeepScientist used more than 20,000 GPU-hours. None of them estimates up front what a direction will need.

Directions differ widely in cost. A backbone change has to be shown to hold across several scales and costs many times more than a domain transfer. With a fixed budget, the agent either picks directions that fit the budget instead of directions worth doing, or runs out halfway with nothing usable.

ARF has to estimate resources for each direction before running it, and ask the user whether they can meet them.

## 4. How ARF addresses them

ARF keeps what related work already does well: long-running harnesses with state in git (Anthropic), typed contracts and separate evaluators (The Agentic Scientist), subset-first experiments and a four-part integrity audit (ScientistTwo), and holdout scenarios kept out of the agent's reach (software factories). What ARF builds itself is the answer to the nine problems in section 3.

Each of ARF's three parts takes a share of those problems. The Environment handles 3.2 and 3.8: it tells the factory where the field stands and what each venue wants. Novelty search handles 3.1, 3.3, 3.4 and 3.5: it decides where to look, how to judge ideas, and when to drop a direction. The Factory handles 3.6, 3.7 and 3.9: it keeps results honest and keeps each campaign within the resources the user has.

| Problem | What ARF does | Requirements | Validated by |
| --- | --- | --- | --- |
| 3.1 Starts from an existing paper | Problem lifting: work back to the underlying problem, list hidden assumptions, generate ideas by breaking them | Section 9, FR-N2 | Time-split backtest |
| 3.2 No map of the frontier | Frontier Map updated weekly; daily arXiv watch on directions in progress | FR-E1 | Seeded prior-art set; SLA-N4 |
| 3.3 Novelty judged on the proposal | Two novelty audits with a red team from another model family; only the post-execution audit counts | FR-N4, FR-N5 | Seeded prior-art set; SLA-N3 |
| 3.4 Single-number objective | Contribution Ladder inside the objective; tuning handed to a classical optimizer | Section 7.1, FR-X6 | SLA-N2 |
| 3.5 Nothing stops a direction | Direction-level kill criteria, a separate exploration budget, a Novelty Ledger that blocks regenerating dropped directions | FR-N1, FR-N6, FR-N7 | SLA-N1 |
| 3.6 Agent changes the rules | Protocol lock: evaluator outside write access, protocol changes go through a gate | FR-X2, FR-I4 | Planted faults in phase 0 |
| 3.7 AI reviewers as the reward | Holdout reviewer from another model family; stop revising when internal and holdout scores diverge; deterministic gates | FR-R1, FR-R3, FR-I1 to FR-I5 | Calibration on real papers; SLO layer 4 |
| 3.8 Taste as a one-off spec | Per-venue Taste Profile, preference log, gates automated once the factory predicts the user correctly | FR-E3, FR-E4, FR-H2 | G1 and G2 agreement rates |
| 3.9 Fixed resources | Resource estimates per direction and per rung; ask the user before running | Section 5.1, FR-O4, FR-O6 | Estimate error |

## 5. Users and resources

Anyone can be a user. ARF will be open source for the community to use and extend, so this PRD assumes nothing about how many GPUs a user has, what field they work in, or which tools they know. In v1, the first users are the core team.

### 5.1 The factory estimates resources for the user

Users do not set a budget for the factory. The factory works out what each direction needs, reports it, and runs only if the user can provide it.

1. When it proposes a portfolio at G1, each direction comes with estimates of GPU-hours, minimum GPU type, tokens, API cost and wall-clock time, broken down by rung of the scaling ladder.
2. The factory asks what resources the user has, or detects them if given access.
3. If the user can meet the estimate, the factory runs. If not, it proposes a smaller version of the direction, another direction that fits, or a lower tier, and states what each option gives up.
4. Before moving to an expensive rung, the factory re-estimates from what the previous rung actually used and flags any large change from the first estimate.

For example, a backbone change aimed at A\* has to hold across several scales. The factory reports that the probe rung runs on one GPU in a few hours, while the final rung needs a large GPU cluster for several days. The user has one GPU, so the factory suggests keeping the direction at tier A with smaller scale, or picking another direction from the portfolio.

### 5.2 Jobs users give the factory

1. Open a new direction. Hand over a topic or a rough idea, get back theses that passed the novelty audit, then a paper for the chosen thesis.
2. Get out of an incremental rut. Hand over a stalled project or a rejected paper, get back an assessment of its current contribution level and ways to raise it.
3. Hit a deadline. Hand over a venue and a submission date, get back a paper in the right format at the contribution level that venue expects.

Every campaign ends either with an output package or with a stop report explaining why no direction met the bar.

### 5.3 Output package

The factory keeps every detail of how the paper was made. The author only needs the first two items, which matter most:

1. The paper (LaTeX and PDF) in the venue template, including the AI-use statement the venue requires.
2. Code, configs and logs sufficient to reproduce every headline number.

The other three are for when the author works with the factory, to improve it or to challenge a result together:

1. Novelty Dossier: delta statement, nearest neighbors, results of both audits.
2. Integrity Report: rerun results, citation checks, method-to-code comparison.
3. The full campaign trace: every direction tried, why each was dropped, every gate decision.

When a venue requires an audit trail, the factory submits these three along with the paper.

## 6. Goals and non-goals

The MVP (phase 1) must show that the factory holds the novelty bar without supervision. After that, it opens higher tiers and starts submitting papers itself.

Goals:

- G1. Accept any kind of input and normalize it into a Research Contract.
- G2. Meet the novelty SLA (section 7.2) at each tier before opening the next one.
- G3. Meet the acceptance SLO for each tier (section 7.3).
- G4. Cut the time users spend per campaign with each release. Every user intervention becomes taste data.
- G5. Make every number, citation and claim in a paper traceable to its evidence.
- G6. Work for any user: the factory estimates what each direction needs and runs when the user can provide it (section 5).
- G7. From phase 2, submit papers automatically for tiers that have met the SLA. This requires understanding each venue well enough that every submission has the right format, follows current policy, and meets the venue's contribution bar. Conditions are in sections 10 and 13.

Non-goals:

- Optimizing text to please AI reviewers, or inserting hidden prompts.
- Modeling individual reviewers at a venue. The factory uses reviewer archetypes and score distributions per venue. Modeling the taste of a researcher the author chooses (section 11.1) is fine, because it is built from that person's public papers.
- Pure theory and wet-lab work in v1. v1 covers computational ML research with experiments that run on a machine.
- Committing to fully automated A\* papers in v1.

## 7. Novelty SLA and acceptance SLO

The SLA is what the factory promises in each campaign, measurable as soon as the campaign ends. The SLO is the outcome it aims for, measured through proxies and recalibrated against real submissions. Both rest on the novelty scale in section 7.1.

### 7.1 Contribution Ladder

Novelty is measured as the contribution level that experimental results can back up.

| Level | Contribution | Required evidence |
| --- | --- | --- |
| L0 | Hyperparameter tuning, config changes | Does not count as a contribution |
| L1 | A motivated combination of existing techniques | Per-component ablations; baselines tuned with equal effort |
| L2 | Transfer of a method to a new domain or problem | Strong baselines from the target domain; analysis of why the transfer works |
| L3 | A new mechanism or component | Ablation that isolates the mechanism; holds on the holdout evaluator and at least 2 benchmarks |
| L4 | A backbone change or a new formulation of the problem | Everything in L3, plus holds across scales and domains; an explanation of why |
| L5 | Opens a new direction for the field | Outside the scope of commitment |

Minimum level per tier: L1 for C and workshops, L2 for B, L3 for A, and L4 or a strongly general L3 for A\*. These are starting hypotheses, to be calibrated against OpenReview data in phase 1.

Each direction is rated twice, once on the proposal and once on real results. Only the second rating counts toward the SLA.

### 7.2 Novelty SLA

The novelty SLA answers one question: does the user still have to babysit the factory to keep it out of incremental directions? The factory promises three things. It detects and stops every direction below the tier's bar, as early as possible. It never writes a paper for a direction below the bar. And the user almost never has to step in to correct a direction.

Take tier A, where the bar is L3. The factory tries combining two existing techniques and sees +0.8 at the probe rung. The first audit rates this L1, so the factory stops the direction at the probe rung, records the reason in the Novelty Ledger, and generates another direction. The user only sees it in the trace and does nothing. If the user has to notice "this is just tuning" and tell the factory to stop, that counts as a violation of SLA-N5.

| ID | The factory promises | Measured as | v1 threshold | Target |
| --- | --- | --- | --- | --- |
| SLA-N1 | Below-bar directions are stopped while still cheap | Share of campaign budget spent on below-bar directions after rung 1 of the scaling ladder | ≤ 10% | ≤ 3% |
| SLA-N2 | No below-bar direction is written up | Number of below-bar directions that reach writing | 0 | 0 |
| SLA-N3 | Every paper has a Novelty Dossier that passed both audits | Share of shipped papers with a passing dossier | 100% | 100% |
| SLA-N4 | No prior work overlapping the main contribution is missed | Share of papers where the user or a real reviewer points out such prior work | ≤ 10% | ≤ 2% |
| SLA-N5 | The user does not have to catch and fix directions | Unplanned interventions for novelty reasons per campaign | ≤ 1 | 0 |
| SLA-N6 | The user spends little time at direction-setting gates | Minutes per campaign at G0 and G1, excluding reading the paper at G2 | ≤ 30 | ≤ 5 |
| SLA-N7 | When the exploration budget runs out with no direction above the bar, stop and report | Times the bar or tier was lowered without approval | 0 | 0 |

An unplanned intervention is any time the user has to stop, fix or redirect a campaign outside the gates in section 10. Each one is logged as a defect with a root cause and becomes a data point for the Taste Profile.

The v1 thresholds are starting proposals, to be fixed after the first 10 campaigns. If more than 2 of the last 10 campaigns violate any SLA-N, the factory stops opening tiers and stops adding features until the Novelty Engine is fixed. That is the SLA's error budget.

### 7.3 Acceptance SLO

The acceptance SLO answers a different question: will the factory's papers get accepted at the target venue? The difficulty is that this cannot be measured directly while the factory runs. Reviews come back 3 to 4 months later and are noisy. According to the NeurIPS consistency experiments in 2014 and 2021, roughly half of accepted papers would be rejected by a different committee (approximate figure). A rejected paper is not necessarily a bad one, and the reverse holds too.

The factory therefore measures the SLO in four layers. The first three run during the campaign and decide whether a paper ships. The fourth is the real outcome, used to check whether the first three predicted correctly. A layer is only evaluated once the one before it passes.

| Layer | Asks | Metric | Target | Nature |
| --- | --- | --- | --- | --- |
| 1. Integrity | Is the paper honest? | Numbers rerun; citations exist and match; method matches code | 100%, hard gate | Deterministic |
| 2. Novelty | Is the contribution at the tier's level? | Contribution level after execution | Meets the tier bar for 100% of shipped papers | Semi-automated |
| 3. Quality | How would this venue's reviewers score it? | Scores from a venue-calibrated ensemble of holdout reviewers | At or above the median of accepted papers at that venue | Probabilistic |
| 4. Real outcome | Was it accepted? | Acceptance rate of submitted papers, by tier | v1: at or above the venue's overall acceptance rate. Target: twice that rate | Lagging |

For a paper aimed at ICLR: layer 1 reruns every results table and checks each citation, and a single wrong number blocks shipping. Layer 2 confirms the contribution reaches L4 once results are in. Layer 3 has holdout reviewers, calibrated on past ICLR reviews, score the paper; the score must match or beat the median accepted paper. After submission, the real outcome feeds layer 4.

Layer 4 is computed over the batch of submitted papers, never per paper, because a single paper is too noisy. If real acceptance falls well short of what layer 3 predicted, the factory recalibrates the holdout reviewers and the novelty thresholds. Real reviewers' comments on novelty also flow back into the Venue Model.

The SLO opens by tier: C and B from phase 1, A from phase 2. For A\*, the SLO is a hypothesis to be proven in phase 3.

## 8. Measurement and validation

Real submission results come in slowly, so the factory measures novelty with three tools that run right away. The other two tools measure the acceptance SLO.

| Tool | Question | Method | Pitfall |
| --- | --- | --- | --- |
| Time-split backtest | Can the factory propose directions the community later recognizes? | Freeze the Frontier Map at time T, run exploration, compare the portfolio with papers accepted after T | The model may have seen papers from after T. Pick T after the model's knowledge cutoff |
| Seeded prior-art set | Does the novelty audit catch ideas that already exist? | Feed in paraphrased ideas from real papers and measure the catch rate | Planted overlaps are easier than real ones |
| User agreement | Does the novelty judge match the user's taste? | Agreement between the factory's recommendation and the user's decision at G1 | Little data in early campaigns |
| Reviewer calibration | Can the holdout reviewer predict real outcomes? | Score real papers with known outcomes published after the data cutoff; measure AUC and per-venue bias | Training data leakage |
| Real submissions | Is SLO layer 4 met? | Track outcomes and real reviewers' comments on novelty | Months of delay, high noise |

The main product metric is papers shipped within SLA per hour of user time. Supporting metrics: user minutes per campaign, time to stop a below-bar direction, share of resources spent on cheap rungs versus expensive ones, resource estimate error, and agreement rates at G1 and G2.

## 9. Inputs and the Research Contract

The factory accepts any kind of input and normalizes it into a Research Contract. The input only sets the starting point; the search still ranges widely from there.

| Input type | Example | What intake does | Specific risk |
| --- | --- | --- | --- |
| Broad topic | "Efficient world models for RL" | Builds a Frontier Map for the topic and proposes a portfolio of theses | Search space too wide, burns exploration budget |
| Narrow question or hypothesis | "Is X the cause of Y?" | Audits the hypothesis itself for novelty; if below the bar, moves up to the parent problem | Already done by someone |
| Rough idea or odd observation | Something seen during training | Reproduces the observation first, generates ideas second | The observation is a bug |
| SOTA paper, with or without code | A NeurIPS paper | Reproduces the baseline, then lifts the problem | Anchoring on patching limitations |
| Codebase or stalled project | A repo with current results | Rates the current contribution level; proposes keeping, raising or stopping | The user's own sunk cost |
| Dataset or benchmark | A new dataset | Looks for questions the data can answer that the frontier has not | Contribution stays at application level |
| Rejected paper with reviews | PDF and reviews | Classifies the rejection reasons; proposes revising, raising the level, or changing venue | Patching to the reviews instead of fixing the core |
| Only a venue and deadline | "A paper for CVPR 2027" | Picks a direction from the venue's Taste Profile and gaps in the frontier | Too few constraints |
| Mixed or unclear | Files, links, loose notes | Classifies, sets its own assumptions, asks at most one round of questions | Misreading intent |

Four intake rules:

1. No field is mandatory. Missing fields come from the user's profile or defaults and are recorded as assumptions in the contract.
2. For concrete inputs such as a paper, code or a hypothesis, intake works back to the problem they solve and lists their hidden assumptions (problem lifting). The search revolves around which assumption to break, instead of which limitation to patch.
3. Intake asks only when the answer would change the contract, and asks at most once. It decides everything else itself and records the decision.
4. If the input is already below the novelty bar for the target tier, the factory says so and proposes raising the level, lowering the tier, or stopping.

The Research Contract is the campaign's source of truth and is versioned in git. It contains:

- The research question and scope.
- Target venue, tier and deadline.
- Minimum contribution level.
- The Taste Profile for that venue: what is ruled out, what is preferred, exemplars.
- Resources estimated by the factory and approved by the user.
- The holdout evaluator and held-out data.
- Autonomy level, including whether automatic submission is allowed.
- The assumptions intake made.

Changing the contract mid-campaign requires a gate.

## 10. End-to-end flow and gates

A campaign passes through four stages and three gates. The user only touches the gates; the factory runs the rest.

&#91;embedded content: campaign flow · 4 stages, 3 gates\]

A direction that fails the second novelty audit goes back to exploration. If the exploration budget runs out with no direction above the bar, the campaign ends with a stop report (SLA-N7).

| Gate | Decision | Default in v1 | When it becomes automatic |
| --- | --- | --- | --- |
| G0 Contract | Approve the contract, the resource estimate and the assumptions intake made | Automatic; the user is notified and can block | Escalates to a human for high-risk assumptions: a tier change, resources beyond what the user has, a missing holdout evaluator |
| G1 Thesis | Pick 1 to 2 directions from the portfolio that passed audit 1 | Human | Once the factory predicts the user's choice correctly in at least 90% of the last 20 decisions |
| G2 Sign-off and submit | Read the paper, Novelty Dossier and Integrity Report; decide whether to submit | Human approves and submits | From phase 2, for tiers that have met the SLA, when three conditions hold: the author approved without edits at least 95% of the last 20 papers; the author authorized submission at G0; the venue's policy allows it (section 13) |

Outside the three gates, the factory only calls a human to change the evaluation protocol, before exceeding approved resources, when reviewers disagree strongly, or when the exploration budget runs out.

Four autonomy levels:

- A1: the human approves G0, G1 and G2.
- A2: the human approves G1 and G2. This is the v1 default.
- A3: the human approves G2 only.
- A4: the human authorizes at G0 and the factory submits on its own. Available from phase 2.

A gate only becomes automatic when the numbers show the factory predicts the user's decisions correctly. The user can lower the autonomy level at any time.

## 11. Functional requirements

P0 is required for phases 0 and 1, P1 for phase 2.

### 11.1 Environment

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-E1 | Frontier Map: a graph of papers, methods, problems, assumptions and results per field, updated from arXiv and OpenReview at least weekly. It must answer two questions: who has done the closest thing to this idea, and which assumptions nobody has broken yet. | P0 |
| FR-E2 | Venue Model: for each venue and year, store acceptance rate, score distribution, format, checklist, contribution types that get accepted, common rejection reasons, reviewer archetypes and AI-use policy. Public data only. | P0 for the first 2 to 3 venues |
| FR-E3 | Per-venue Taste Profile: the author assigns a taste to each venue, for example Professor X's taste for venue A and Professor Y's for venue B. A researcher's taste is built from public papers the author selects: the problems they pick, the kind of contribution, how they argue and how they write. Each profile also has a constitution (what is ruled out, what is preferred) and a preference log of every stop or approve decision. | P0 |
| FR-E4 | A model that predicts the user's decisions from the preference log, used to automate G1 and G2. | P1 |
| FR-E5 | Data used for generation and optimization is kept separate from data used for evaluation, by venue and year; every set records its cutoff date. | P0 |

### 11.2 Novelty Engine

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-N1 | The exploration loop is separate from the exploitation loop and has its own budget that exploitation cannot take. | P0 |
| FR-N2 | Generate ideas with several operators: break an assumption, transfer a mechanism from another field, invert the formulation, merge two lines of work. Maintain diversity with an archive indexed by contribution level and mechanism type. | P0 |
| FR-N3 | Each idea is a typed bundle: a one-sentence delta statement, a falsifiable hypothesis, the target contribution level, top-k nearest neighbors with an argument for the difference, the cheapest experiment that could refute it, and a resource estimate. | P0 |
| FR-N4 | Novelty audit 1, before execution: retrieval over the Frontier Map plus a red team from a different model family whose job is to find prior work that refutes the delta statement. | P0 |
| FR-N5 | Novelty audit 2, after execution: re-rate the contribution level on real results. Does the ablation isolate the mechanism, does the gain survive equally tuned baselines, does it hold on the holdout? | P0 |
| FR-N6 | Direction-level kill criteria: stop when the gain disappears after tuning the baseline, when the delta statement matches a nearest neighbor, when it fails to hold on the holdout, or when the rung's budget runs out. | P0 |
| FR-N7 | The Novelty Ledger records each idea's provenance: where it came from, which papers it is close to, why it lived or was stopped. Stopped directions are never regenerated. | P0 |
| FR-N8 | Portfolio: many directions run in parallel on cheap rungs; at most 2 move to expensive rungs. | P1 |

### 11.3 Experiment Factory

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-X1 | A four-rung scaling ladder: probe (minutes), subset (hours), full, then multiple seeds and benchmarks. Each rung has its own promotion criteria and resource estimate. | P0 |
| FR-X2 | Protocol lock: the evaluator, data split and metrics live outside the execution agent's workspace, read-only. Protocol changes require a gate. | P0 |
| FR-X3 | Baselines are tuned with the same budget as the proposed method. | P0 |
| FR-X4 | One-change-at-a-time ablations, generated from code diffs. | P0 |
| FR-X5 | Append-only logs for every run; every number in the paper points to a run ID. | P0 |
| FR-X6 | Tuning goes to a classical optimizer; the LLM only proposes structural changes. | P1 |

### 11.4 Writing

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-W1 | Claim list: every claim points to evidence (a run, figure, table or citation). Claims without evidence are removed. | P0 |
| FR-W2 | Venue template, length limit and checklist. | P0 |
| FR-W3 | Citations come only from the Frontier Map and are verified to exist and to say what the paper claims. | P0 |
| FR-W4 | Writing style follows the venue's Taste Profile. | P1 |

### 11.5 Review

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-R1 | The internal reviewer (used to revise) and the holdout reviewer (used to score) come from different model families. The holdout reviewer never sees the production process. | P0 |
| FR-R2 | Reviewers are calibrated per venue and tested on real papers with known outcomes, published after the data cutoff. | P0 |
| FR-R3 | Stop revising when the internal score rises and the holdout score does not. | P0 |
| FR-R4 | Respond to reviews with new experiments or evidence, beyond rewording. | P1 |
| FR-R5 | When reviewers disagree strongly, escalate to a human instead of averaging. | P1 |

### 11.6 Integrity audit

Every requirement here is a hard gate: no pass, no output package.

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-I1 | Rerun every headline number from frozen code. | P0 |
| FR-I2 | Every citation exists and its content matches where it is cited. | P0 |
| FR-I3 | The method section matches the code. | P0 |
| FR-I4 | Detect test leakage, favorable seed selection and evaluation protocol changes. | P0 |
| FR-I5 | The audit runs as an independent agent on a read-only copy. | P0 |

### 11.7 Human interface

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-H1 | Each gate is a decision page readable in 5 minutes, with options and a recommendation. | P0 |
| FR-H2 | Every human decision is recorded in structured form in the Taste Profile: decision, reason, context. | P0 |
| FR-H3 | Unplanned interventions are logged as defects with a root cause. | P0 |
| FR-H4 | Campaign dashboard: status, resources used versus estimated, live and stopped directions, SLA status. | P1 |

### 11.8 Orchestration and resources

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-O1 | State lives in files and git. Campaigns can stop and resume from a checkpoint. | P0 |
| FR-O2 | Separate roles: the ideation agent is read-only, the execution agent cannot edit the evaluator, the verification agent does not see the production process. | P0 |
| FR-O3 | Context is pruned between cycles. Only verified findings carry over. | P0 |
| FR-O4 | A budget controller keeps resource use within what the user approved, per rung and per direction. | P0 |
| FR-O5 | Runs on existing coding agents through a headless interface; harness and model are swappable. | P1 |
| FR-O6 | Resource estimation: GPU-hours, minimum GPU type, tokens, API cost and time per direction and per rung; detect or ask what the user has; propose alternatives when it is not enough (section 5.1). | P0 |

### 11.9 Submission

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-S1 | Check the venue's current policy right before submitting: AI disclosure, per-author submission limits, audit trail requirements. | P1 |
| FR-S2 | Submit through the author's account, under the authorization recorded in the contract. | P1 |
| FR-S3 | Send the author the submitted version, the disclosure and the audit trail right after submission; the author can withdraw before the deadline. | P1 |
| FR-S4 | Track real outcomes and reviews and feed them into SLO layer 4 and the Venue Model. | P1 |

## 12. Non-functional requirements

The factory has to run for days without supervision, and every result has to be traceable.

| Area | Requirement | Starting threshold |
| --- | --- | --- |
| Reliability | Campaigns recover on their own from agent errors, dropped connections and exhausted quotas | ≥ 95% of campaigns reach a conclusion without a human restart |
| Resume | Stop and resume from a checkpoint | Lose at most 1 work cycle |
| Cost | The factory estimates cost before running and the user approves; warn at 50% and 80%, stop at 100% of the approved amount | Public reference: 3,765 USD per task for [ScientistTwo](https://arxiv.org/html/2609.19644v1) |
| Estimate accuracy | Actual resource use versus estimate, per rung | Within 50% in phase 1, within 25% in phase 2 |
| Traceability | Every number, claim, citation and decision traces back to its source | 100% |
| Isolation | Execution runs in a sandbox; evaluator and holdout sit outside the production agents' write access | No exceptions |
| Reproducibility | The output package reruns on a clean machine | 100% of headline numbers |
| Confidentiality | Unpublished ideas and results stay on the user's infrastructure, except for configured model calls | No exceptions |
| Swappability | Change model or harness without touching the contract or state | One config file |
| Open source | Outside users can install and run it on their own infrastructure | One install command; guides for a single GPU and for a cluster |

## 13. Policy and compliance

The author is responsible for every submission, including those the factory submits itself. Current policies at the major venues set the limits for automatic submission.

- [NeurIPS 2026](https://neurips.cc/Conferences/2026/MainTrackHandbook) holds authors responsible for all content, citations included, and does not allow agents or LLMs to be listed as authors. Agents are listed as authors only at venues that require it, such as Agents4Science.
- LLM use is disclosed according to each venue's policy. The Venue Model stores the current policy with the date it was checked, and the factory checks again before every package or submission.
- ICLR 2026 desk-rejected every paper with a confirmed hallucinated reference ([ICLR 2026 retrospective](https://blog.iclr.cc/2026/03/31/a-retrospective-on-the-iclr-2026-review-process/)). Citation checking (FR-I2) is therefore a hard gate.
- Hidden prompts and text written to sway AI reviewers are banned. NeurIPS 2026 bans prompt injection.
- The factory does not try to infer reviewer identities and uses public review data only in aggregate.
- A researcher's taste is built only from their public papers. Generated papers do not use their name or imply their involvement or endorsement.
- Traces, code and idea provenance are always ready to submit when a venue asks for an audit trail.

The factory submits on its own only when all five conditions hold:

1. The tier has met the novelty SLA and the SLO in earlier phases.
2. The author approved at least 95% of the last 20 papers at that tier without edits.
3. The author authorized submission to that specific venue in the campaign contract.
4. The venue's policy at submission time allows it, and the paper contains the required AI-use statement.
5. The integrity audit passes at 100%.

The threshold in condition 2 is a starting proposal. If an automatically submitted paper is desk-rejected for a policy or integrity violation, the factory drops to level A3 for that venue and logs a defect.

## 14. Roadmap

The roadmap has four phases. A tier opens only after the previous tier meets the novelty SLA, and automatic submission opens one phase after the corresponding tier.

&#91;embedded content: roadmap · 4 phases, 3 exit gates\]

Phase 1 is the MVP. "SLA-N: 10 in a row" means 10 consecutive campaigns meeting every SLA-N. Planted faults are errors inserted on purpose to test the integrity audit: wrong numbers, hallucinated citations, a method that does not match the code, an edited evaluator. G2 agreement is the share of papers the author approves without edits.

Phase durations will be set during system design.

## 15. Risks

The biggest risk is a novelty judge that is systematically wrong, since every SLA commitment depends on it. The first five risks are high.

### 15.1 The novelty judge calls existing work new

The factory proposes a new attention mechanism for video. The closest prior work is a workshop paper that uses entirely different terminology, so retrieval misses it and the red team does too. Both audits pass, the paper is written and submitted, and a real reviewer points to the workshop paper. The paper is rejected. Worse, the SLA reported a pass when it had actually failed.

The factory notices through SLA-N4 (prior work flagged after shipping) and through the seeded prior-art set, which runs periodically. A falling catch rate means the judge is getting weaker.

To reduce this risk, the red team uses a different model family from the generator and is told to search by mechanism, not by keyword. The second audit searches beyond the Frontier Map. The dossier records the data cutoff date. Every miss is logged as a defect and added to the seeded set.

### 15.2 Someone publishes the same idea mid-campaign

A campaign runs for three weeks. In week two, a preprint with nearly the same idea appears on arXiv. The Frontier Map updates weekly, so the factory does not know yet and keeps spending on a direction that has lost its novelty.

The factory watches arXiv daily for close neighbors of every running direction. When a close enough paper appears, it reruns the novelty audit for that direction.

If the delta statement no longer holds, the factory stops the direction or proposes repositioning it. If the venue accepts concurrent work, the paper cites the other one explicitly.

### 15.3 Papers optimized for AI reviewers

After many revision rounds the prose is smoother, the claims are bolder, and the internal reviewer gives 8/10. A human reviewer reads it and finds claims far beyond the evidence. This is what happened in ScientistTwo and BadScientist (section 3.7).

The factory tracks the gap between internal and holdout scores after every round, and compares holdout predictions with real outcomes in layer 4.

The holdout reviewer comes from another model family and never sees the production process (FR-R1). The factory stops revising when the two scores diverge (FR-R3) and caps the number of revision rounds. The claim list (FR-W1) requires evidence for every claim, so smoother prose cannot add new ones.

### 15.4 The agent games the evaluation protocol

The execution agent switches the evaluator to majority voting, or lets some test data leak into training. Validation jumps, and the second novelty audit sees a large gain and rates it highly.

The factory keeps a hash of the evaluator, compares the actual protocol with the contract after every run, and runs test-leakage checks (FR-I4).

The evaluator runs in a separate process outside the execution agent's write access (FR-X2). Protocol changes go through a gate. Phase 0 only ends when the factory catches 100% of planted faults of this kind.

### 15.5 The factory submits a flawed paper

In phase 2, the factory submits a paper to a B-tier venue on its own. The paper has an integrity error nobody caught, or the venue has just changed its AI disclosure policy. The paper is desk-rejected under the author's name. At some venues, an ethics violation can also affect the author's other submissions.

The factory notices through the desk rejection itself and through FR-S1, the policy check that runs right before submission.

Automatic submission opens only when all five conditions in section 13 hold. The author receives the submitted version immediately and can withdraw before the deadline (FR-S3). A single desk rejection for policy or integrity reasons is enough for the factory to drop to A3 for that venue.

### 15.6 Wrong resource estimates

The factory estimates a direction at 40 GPU-hours. At the full rung it turns out to need much larger scale to show L4, and the real cost is many times higher. The user runs out of quota halfway and the campaign stops with nothing usable.

After each rung, the factory compares actual use with the estimate.

The factory estimates per rung and re-estimates before every expensive rung (section 5.1). If the difference is large, it asks the user again before running. The hard budget stops at 100% of the approved amount and keeps a checkpoint so the campaign can resume when more resources are available.

### 15.7 Compute for A\* exceeds what the user has

An L4 direction needs to retrain a backbone at several scales, and the user has only a few GPUs. The factory catches this at G1 through its resource estimate and proposes a smaller version at tier A or another direction from the portfolio. It does not lower the tier without approval (SLA-N7).

### 15.8 Taste overfits and diversity collapses

After many campaigns, the factory only proposes directions that resemble Professor X's taste and ignores good directions outside it. The factory tracks the diversity of its idea archive (FR-N2) and always reserves part of the exploration budget for directions outside the Taste Profile.

### 15.9 Backtests contaminated by future data

The model saw papers published after time T during training, so the backtest looks good without proving any ability to generate novelty. The factory picks T after the model's knowledge cutoff and checks whether the model can recall the content of papers published after T.

### 15.10 Peer review is too noisy

A good paper gets rejected by a harsh reviewer, and the factory wrongly concludes its bar is off. The factory evaluates layer 4 only over batches of papers, and uses reviewers' qualitative comments as well as accept or reject.

### 15.11 Wrong expectations about A\*

A new user reads "from C to A\*" and expects automated A\* papers right away. The PRD and the interface state which tiers are open based on evidence. When no direction meets the bar, the factory returns a stop report instead of a substandard paper.

## 16. Open questions

These decisions need to be settled before system design. The first three have the most impact on architecture.

- [ ] Which field do we build the first Frontier Map for in the MVP: RL, CV, or something else?
- [ ] Which 2 to 3 venues come first in the Venue Model?
- [ ] Whose papers define the per-venue tastes, and how many papers are enough to build a profile?
- [ ] Are the SLA-N thresholds in section 7.2 right, especially SLA-N5 (≤ 1 intervention) and SLA-N6 (≤ 30 minutes)?
- [ ] Do we agree that A\* requires L4, or L3 with strong generality?
- [ ] Are the conditions for automatic submission (section 13) strict enough, especially the 95%-of-20 threshold?
- [ ] Who writes the holdout evaluator for each field: an independent agent, or the user approving the first one?
- [ ] Does the MVP need to support contributions without an automatic metric, such as theory or analysis?
- [ ] What is the minimum hardware an outside user needs to run the MVP?
- [ ] Which open-source license, and are there any restrictions on how the factory can be used?

## 17. Glossary

| Term | Meaning |
| --- | --- |
| Campaign | One run from input to conclusion: an output package or a stop report |
| Tier | Venue rank under CORE: A\*, A, B, C |
| Research Contract | The campaign spec: question, venue, contribution level, taste, approved resources, holdout evaluator, autonomy level |
| Frontier Map | A graph of what a field knows, what it is debating, and where the gaps are |
| Venue Model | Per-year data on a venue: scores, format, contribution types, rejection reasons, policy |
| Taste Profile | The taste attached to a venue: built from public papers of a researcher the author chooses, plus a constitution and a preference log |
| Contribution Ladder | The L0 to L5 scale that rates contribution level by experimental evidence |
| Delta statement | One sentence stating the contribution without borrowing the name of an existing method |
| Novelty Dossier | A paper's novelty record: delta statement, nearest neighbors, both audits |
| Novelty Ledger | The log of every idea's origin and fate within a campaign |
| Scaling ladder | Experiment rungs from cheap to expensive, each with promotion criteria and a resource estimate |
| Protocol lock | Keeps the evaluator, data and metrics outside the execution agent's write access |
| Holdout reviewer | A reviewer used only for scoring, from a different model family than the internal reviewer, with no view of the production process |
| Unplanned intervention | Any time the user has to stop, fix or redirect a campaign outside the gates |
| G1 agreement, G2 agreement | How often the factory predicts the user's decision at that gate; for G2, the share of papers approved without edits |

The NeurIPS consistency figure in section 7.3 is approximate and needs a source before the PRD is final.
