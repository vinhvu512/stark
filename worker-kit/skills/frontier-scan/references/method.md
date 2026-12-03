# How an experienced researcher scans a field, and where each rule comes from

A senior researcher does not try to find everything. They decide what they need to know, go to the places
where the best work appears, follow the people and the citations, and stop when their questions are
answered. This file explains the rules in `SKILL.md` and names the source of each one.

## Sources

- **[K]** S. Keshav, "How to Read a Paper", *ACM SIGCOMM Computer Communication Review* 37(3), 2007. Three
  passes: a 5-minute skim (title, abstract, headings, conclusions), a second pass over figures and the main
  argument, and a third pass that re-derives the work, done only for the papers that matter most.
- **[WW]** J. Webster and R. T. Watson, "Analyzing the Past to Prepare for the Future: Writing a Literature
  Review", *MIS Quarterly* 26(2), 2002. Start from the leading journals and conferences; go backward
  through references and forward through citing works; organize the review by concept, not by author;
  stop when new papers bring no new concepts.
- **[W]** C. Wohlin, "Guidelines for Snowballing in Systematic Literature Studies", *EASE 2014*. Build a
  start set of strong, diverse papers; iterate backward and forward snowballing; stop when an iteration
  finds no new papers.
- **[KC]** B. Kitchenham and S. Charters, "Guidelines for Performing Systematic Literature Reviews in
  Software Engineering", EBSE Technical Report, 2007. Write the review questions and the inclusion and
  exclusion criteria before searching; record the search so others can repeat it.
- **[CORE]** CORE conference ranking ICORE2026, portal.core.edu.au/conf-ranks, exported 2026-12-01. The
  source of the A\* list in `scripts/venues.json`.
- **[D02]** ARF skill-definition doc 02, "Literature review and frontier scan" (`skill_definitions/`),
  which compares the literature steps of 42 auto-research systems with code and paper citations.
- **[PRD]** ARF PRD v0.2: §7.1 contribution ladder and tier bars, §9 rule 2 (break assumptions, do not
  patch limitations), §15.1 missed prior work, §15.2 a same-idea preprint mid-campaign, SLA-N4.

## The habits, mapped to the skill

| Habit of an experienced researcher | Rule in the skill | Source |
| --- | --- | --- |
| Decides what the review must answer before searching, and stops when it is answered | Step 1: write 4–8 review questions; the stop rule checks them | [KC], [WW] |
| Writes down what counts and what does not | Step 2: inclusion rubric, with the venue and date bands | [KC]; v3 and EvoSkills write criteria first [D02 §6.2 item 4] |
| Starts from a few anchors and a recent survey, not from a blank search | Step 3: anchors from the contract plus at most 2 recent surveys from top venues | [W] start set |
| Reads the proceedings of the venues that matter | Step 4: venue-first title scans with `--venues` | [WW] "leading journals"; [CORE] |
| Skims titles before reading abstracts, and reads few papers deeply | Steps 4–5 and 9: `--brief` title scans, abstracts for the shortlist, full reading for 8–15 papers in three passes | [K] |
| Follows the people who own the question | Step 6: `groups` finds recurring group leads; `author` lists their recent work | Expert practice; no surveyed system does it [D02 §5.3] |
| Goes backward to find where a field came from, forward to find who built on it | Step 7: `roots` (backward, co-cited by the recent core) and `cited-by` (forward) | [WW], [W]; PaperQA2 co-citation threshold [D02 §6.2 item 7] |
| Separates the roots of a field from its branches | Foundations band: keep the origin paper of each mechanism, drop later variants unless they set the state of the art, break an assumption, or are closest work | [WW] concept-centric; the user's requirement |
| Values originality over incremental gains | Each kept paper is tagged with a PRD contribution level and a quote; incremental papers stay only as baselines or results | [PRD §7.1] |
| Checks for concurrent work before committing | Step 9: new preprints from arXiv, key groups and forward citations | [PRD §15.2] |
| Trusts a new preprint only for a reason: who wrote it, released code people use, an original idea, a clear result | Preprint gates: not incremental, plus one anchor (source, code stars, outstanding result); ranked in that order | The user's requirement; [K] second pass for contributions and figures |
| Spots incremental work from the contribution list and the overview figure | `references/originality.md` | [K] second pass; [PRD §7.1] |
| Knows that reviewers will look for their own work | Step 13: the group leads behind the closest work are the likely reviewers; their relevant papers must be in the map | Expert practice (ARF design choice) |
| Is sceptical of claims | Results come with setting and quote; check whether gains have ablations and several seeds; prefer results that later papers reproduce | [K] third pass |
| Organizes by concept, not by paper | Records: method families, assumption status, openings | [WW] concept matrix |
| Stops when new searches bring nothing new | Saturation rule plus hard caps | [W], [WW]; DeerFlow v2 and EvoSkills [D02 §6.2 item 5] |

## Why the venue rule has exceptions

The campaign builds only on A\* and top-journal work from the last two years, plus the field's roots. Two
kinds of paper outside that set must still be reported, because novelty is judged against all prior work,
not only against A\* papers:

- **Concurrent preprints.** A same-idea preprint can appear during the campaign (PRD §15.2). It is not
  evidence for the state of the art, but it changes whether the idea is still new.
- **Overlap found while checking a gap.** If a workshop paper or a lower-tier venue already did what an
  opening describes, the opening is closed. PRD §15.1 describes exactly this failure: the closest prior
  work was a workshop paper under other terminology, and reviewers found it.

These papers go into separate bands and never into the state of the art or the bar.

## Why no important paper is filtered out by venue, age or search alone

A 2026-12-02 review of the seeded kv-cache case found that the scan missed four papers reviewers would
expect. None was missed by search wording alone:

- KIVI (ICML 2024) was cited by 19 of 24 core papers. Every search used a 24-month window, and the
  `roots` batch request silently dropped it: OpenAlex's id filter misses some works that `/works/{id}`
  returns. `lit.py` now fetches such works one by one.
- ClusterKV (DAC 2025, CORE A\*) was recent and A\*, but the venue filter `ml,nlp` dropped it twice:
  DAC is listed under `systems`, and `nlp` was not a field key, so it was ignored silently (dropping
  ACL and EMNLP too). Unknown fields are now an error and `nlp` maps to `ai`.
- The benchmark that reports where KV-cache compression fails (EMNLP 2024 Findings; arXiv-only in
  OpenAlex) was older than every search window and cited by only 1 or 2 core papers.
- Scissorhands (NeurIPS 2023), which first states the "persistence of importance" assumption, sat at
  the edge of the old roots threshold (a quarter of the core).

Hence the rules: venue, age and citations are signals for the band, not gates for screening
(`must_screen`); papers the core cites at least 3 times are screened whatever their date; every hidden
assumption is searched across all years and venues; a venue `lit.py` cannot place is checked, not
assumed low; and the project accepts CORE A\* and A conferences (decided 2026-12-02).

## Why the caps

The cost of a literature scan is not only API calls. Every record read takes context, and Agent Laboratory
lost 60–80% of its literature phases to whole papers in context [D02 §5.2]. A senior researcher reads about
a hundred titles for each paper they read in full. The caps in `SKILL.md` follow that funnel: about 300
titles, 80 abstracts, 8–15 full papers. If the caps stop the scan before the review questions are
answered, the result says so instead of reading more.

## Why version 3 is built this way

Versions 2.0 to 2.1 relied on the worker to remember every safeguard, in one long context. Under time
and context pressure it skipped exactly those: a paper it had fetched, whose title named an assumption,
was never screened, yet the result passed validation because the validator only checked what the
worker declared. Renamed work was found only when a query happened to use its words. Two runs stopped
early ("partial") with most of a 90-minute budget left, because every one of 90 to 155 turns reread a
growing context; the network was not the bottleneck (about 11 of 14 minutes were model time).

Version 3 answers each failure with a mechanism rather than an instruction:

- `lit.py pool` computes the must-screen set from what the scan saw (intake papers, works the core
  cites at least 3 times, seen papers matching each assumption's phrases), and the validator checks it
  from the scratch folder. The worker can no longer drop an important paper silently.
- Citation steps per assumption (`refs` and `cited-by` on the papers closest to breaking it) find
  renamed work without guessing its words.
- Openings are checked against every band: the validator requires each opening to name the papers its
  assumption's status says partly break it.
- Priorities (P1 to P3) say what to cut first, and the caps on full reads, preprint checks and author
  scans are lower, so the scan finishes the part that matters.
- `lit.py batch` runs a group of queries in one turn and prints one deduplicated table, and records are
  built by a script from a screening log, so a scan takes fewer, cheaper turns.
