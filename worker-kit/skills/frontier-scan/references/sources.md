# Literature sources: coverage, fields and blind spots

`scripts/lit.py` makes every request. This file explains what comes back, so you can judge a record or a
gap. Do not call these APIs directly.

## OpenAlex (main source)

- Covers journals, conferences and arXiv in every field. Each work has a stable id (`W...`).
- `lit.py` rebuilds the abstract from OpenAlex's `abstract_inverted_index`. Some works have no abstract;
  screen them by title only if the title is unambiguous, and otherwise fetch the full text.
- OpenAlex often merges an arXiv preprint into its published version. The record then carries the
  published title, year and venue (for example, arXiv 2301.04104 resolves to a 2025 Nature paper with a
  different title). `lit.py get` keeps the arXiv id you asked for, and `lit.py verify` also checks arXiv.
- `venue` is the primary location. Many ML conference papers appear only as arXiv preprints, so a missing
  venue does not mean the paper was not accepted. Never claim acceptance from the `venue` field alone.
- `referenced_works` drives `refs` and `expand`. Coverage of references is incomplete for some preprints:
  `lit.py` returns a gap when a work lists none.
- `cited_by_count` favours old papers. Use it to find foundations, never to rank the frontier.
- `is_retracted` is reliable for journals; exclude retracted works from results and closest work.
- New preprints can take a few days to appear. arXiv covers that window.
- Budget: without `OPENALEX_API_KEY` the whole IP shares about 100 searches a day, and one scan uses most
  of it. When `lit.py` returns `HTTP 429`, record the gap and finish with what you have.

## arXiv (newest preprints)

- Preprints only, strongest in CS, maths and physics. No citation counts, no references, no venue.
- `lit.py` searches abstracts and ANDs every word or quoted phrase. Quote multi-word terms:
  `"world model" planning`.
- At most one request every 3 seconds; `lit.py` waits for you.
- A malformed query comes back as HTTP 200 with one entry titled "Error". `lit.py` turns it into a gap.
- Full text: `lit.py fulltext` reads the HTML rendering (`arxiv.org/html/<id>`), which keeps sections and
  tables, and falls back to the PDF. Older papers often have no HTML.

## Semantic Scholar (optional)

- Used only when `S2_API_KEY` is set; otherwise `lit.py` records a gap and you continue.
- What it adds when available: TLDRs, citation contexts, and broader coverage of CS venues.

## Crossref (verification only)

- `lit.py verify` uses it for DOIs that OpenAlex does not know. It has titles, years and authors, but no
  abstracts.

## Venue information

- `lit.py` decides a paper's venue from OpenAlex `locations` (every place the work appears) against
  `scripts/venues.json`, and from the arXiv comment ("Accepted to CVPR 2025"). A comment is a claim by the
  authors, not a proceedings record, so it gives `astar_claimed`.
- OpenAlex has no source for some conferences (ECCV papers sit in "Lecture Notes in Computer Science"),
  and some accepted papers appear only as arXiv. Such papers come back as `other` or `preprint` until
  `lit.py venue` finds better evidence.
- DBLP would be the best venue record for computer science, but it blocks automated clients with a bot
  check, so the skill does not use it.
- The A\* list comes from CORE ICORE2026 (portal.core.edu.au), exported on 2026-12-01.

## GitHub (code signal for preprints)

- `lit.py repo` looks for the paper's own repository: links in the title, abstract and introduction, links
  next to sentences such as "our code is available", and repositories linked from the project page
  (`*.github.io`). Links later in the body usually point to code the paper uses (for example DINOv2 in a
  world-model paper) and are reported only with `--all`, as `cited_in_body`.
- Many papers release code after the first arXiv version and never link it; then no repository is found.
- Without `GITHUB_TOKEN` the API allows 60 requests per hour.
- Stars measure attention, not correctness, and can be inflated by publicity.

## Not covered

- OpenReview (submissions, reviews, rejected and withdrawn papers) is not searched by this skill. A paper
  known only from OpenReview is a gap; record it.
- Code releases, leaderboards and blog posts are not indexed. Treat them as leads (see the rules in
  `SKILL.md`).
