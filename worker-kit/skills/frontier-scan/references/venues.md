# Venues

`scripts/venues.json` is the curated list `lit.py` uses first; this page explains it. Its A\* conferences
are every conference ranked A\* in CORE ICORE2026 (62 conferences, exported 2026-12-01). When a source
matches none of them, `lit.py` looks it up in `scripts/core_ranks.json`, the whole CORE ICORE2026 list
(987 conferences, 108 of them A): by an acronym in the source name, then by title words for conference
names only. CORE does not rank journals, so the top-journal list is ARF's proposal for the team to confirm.
ARF accepts CORE A\* and A conferences.

## Venue classes in a paper record

| `venue_class` | Meaning | Counts for the recent band? |
| --- | --- | --- |
| `astar` | An OpenAlex location matches a CORE A\* conference (main track; workshops, Findings, companions and extended abstracts are excluded) | Yes |
| `top_journal` | An OpenAlex location matches a journal on the top-journal list | Yes |
| `a` | A CORE A conference, found in the CORE list (`venue_evidence` says how; a title match says "check it") | Yes |
| `extra_approved` | A venue from the "extra" list that the task approved in `LIT_EXTRA_VENUES` | Yes |
| `astar_claimed`, `a_claimed` (or `top_journal_claimed`) | Only the arXiv comment names the venue, e.g. "Accepted to CVPR 2025" | Not until confirmed; otherwise concurrent band |
| `other` | Published somewhere not on the lists: `core_rank` gives the CORE rank (`B`, `C`, ...) or `not found` | No; only as a root or as overlap. `not found` is unknown, not low: check it (`lit.py core-rank`) |
| `preprint` | arXiv or another repository only | No; only as concurrent work, a root, or overlap |

OpenAlex places some conferences in book series, for example ECCV in "Lecture Notes in Computer Science",
so their papers come back as `other`. Run `lit.py venue <id>` on any paper you want to keep, which also
reads the arXiv comment. Never decide a venue from memory.

## A\* conferences by field (CORE ICORE2026)

| Field | A\* conferences |
| --- | --- |
| Machine learning | NeurIPS, ICML, ICLR, COLT, AAAI, IJCAI, KDD, ICDM |
| Computer vision and multimedia | CVPR, ICCV, ECCV, ACM MM, SIGGRAPH, SIGGRAPH Asia, AAAI, IJCAI |
| AI, NLP, planning, robotics | ACL, EMNLP, AAAI, IJCAI, ICAPS, KR, ICRA, HRI, COLT, EC |
| Data management, data mining, IR | KDD, SIGIR, WWW, SIGMOD, VLDB, ICDE, ICDM, PODS |
| Graphics, AR/VR | SIGGRAPH, SIGGRAPH Asia, ISMAR, IEEE VR |
| Human-centred computing | CHI, UIST, HRI, ISMAR, IEEE VR, PERCOM, SIGGRAPH, SIGGRAPH Asia |
| Security and privacy | IEEE S&P, CCS, USENIX Security, NDSS, CRYPTO, EUROCRYPT |
| Systems, networks, architecture | OSDI, SOSP, SIGCOMM, MOBICOM, INFOCOM, ASPLOS, ISCA, MICRO, HPCA, DAC, PODC, PERCOM, WWW, ICRA |
| Software engineering, programming languages | ICSE, FSE, ASE, PLDI, POPL, CAV, ASPLOS, ISCA, SIGMETRICS |
| Theory | STOC, FOCS, SODA, ICALP, LICS, SoCG, CAV, EC, KR |

## Top journals (ARF proposal, not CORE)

TPAMI, IJCV, JMLR, TACL, Computational Linguistics, Artificial Intelligence (AIJ), ACM TOG (where SIGGRAPH
journal-track papers appear), IEEE T-RO, IJRR, JACM, Nature, Science, Nature Machine Intelligence.

## Extra venues (count only when approved)

Some fields have few CORE A\* venues; robotics has only ICRA and HRI. These venues are strong in their
communities but are not A\* in CORE: RSS (not in CORE), CoRL (Unranked), NAACL, AISTATS, UAI, IROS,
MICCAI and Interspeech (all CORE A), and TMLR (journal, unranked). A campaign may add some of them at G0;
the task then sets `LIT_EXTRA_VENUES`, for example `RSS,CoRL`.

## Group leads and institutions

`lit.py` adds `institutions`, `last_author` and `trusted_orgs` to every OpenAlex record. `trusted_orgs`
uses the examples in `venues.json` (major industrial labs and leading universities). The examples are a
tie-breaker, not a filter, and they are not the main signal: the groups that matter are the ones that
recur in the recent core for this question, which `lit.py groups` finds.
