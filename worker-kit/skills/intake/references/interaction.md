# Interaction with the user

Intake no longer takes arbitrary input. The user fills in one form with two required fields, a research
question and a target conference. The campaign does not move on until the question passes the check
in `question-check.md` and the conference resolves to CORE B, A or A\*. The user then answers four
optional taste questions, and problem lifting is decided with the user, not for the user.

A worker never waits for a person. Each stage ends with `result.json`; the control plane shows it to the
user, collects the answer, and runs the next stage. `params.stage` says which stage you are running.

## Stages

| Stage | Run by | Reads | Writes | The campaign continues when |
| --- | --- | --- | --- | --- |
| 0. `form` | Control plane: `scripts/check_input.py` | `intake_form.json` | The report's `display` and `venue` | `is_valid` is true |
| 1. `check_question` | This skill | The form, `venue_record`, the optional materials | A verdict per criterion, issues, rewrites | `verdict` is `accepted` |
| 2. `taste` | Control plane: the fixed questions in `taste.md`, checked with `check_input.py --kind taste` | The user's answers | `user_taste.json` (may be empty) | The answers are valid or empty |
| 3. `propose_lifting` | This skill | Stage 1 result, both tastes, materials, `human_notes` of earlier rounds | 2 to 3 lifted problems and the questions about them | The user picks one, with or without edits |
| 4. `write_contract` | This skill | Everything above and the user's lifting answers | The 7-block contract, no questions | Gate G0: the user approves the contract |

Any change to the question or the venue sends the campaign back to stage 0, then stage 1. That includes
the user picking one of your suggested rewrites: the rewrite is checked like any other question.

## The form

The control plane shows this text. Keep it in sync with `scripts/check_input.py`.

```text
Start a research campaign

1. Research question (required)
   One question, ending with "?", at most 60 words. Say what you want to find out, about which
   system or phenomenon, and what result would answer it.
   Good: "Can a decoder-only LLM keep its LongBench accuracy when the memory for past tokens is
          capped at 10% of the full KV cache?"
   Not a question: "KV cache compression"            (a topic)
                   "Build a faster tokenizer"        (a task)
                   "Make LLMs more efficient"        (a wish with no criterion)

2. Target conference (required)
   The conference and the edition year, e.g. "ICLR" and 2027. It must be ranked B, A or A* in
   CORE ICORE2026. C-ranked conferences, workshops and journals are not accepted.

3. Reference papers (optional, at most 10)
   DOI, arXiv id, OpenAlex id, a link, or a PDF placed next to the form.

4. Your dataset (optional)
   A path or URL, with one or two sentences on what it contains.

5. Your source code (optional)
   A path or git URL, with one or two sentences on what it does and the results it reaches now.
```

`intake_form.json` holds the answers:

```json
{
  "research_question": "Can a decoder-only LLM keep ...?",
  "venue": {"name": "ICLR", "year": 2027},
  "reference_papers": ["2404.14469"],
  "dataset": null,
  "code": {"location": "code/", "description": "SnapKV on Llama-3-8B; LongBench matches the paper"}
}
```

`check_input.py` checks format only: the question's presence, length and single "?"; the venue against
`scripts/core_ranks.json` (rank, workshop, unknown name with suggestions, edition year); identifier
formats; that material paths exist. It writes `venue` (`acronym`, `title`, `year`, `tier`, `fields`),
which the control plane passes to every stage as the `venue_record` input, and the venue's taste
cluster (`taste_cluster`, `taste.md`). Content is your job.

## Task inputs per stage

| Input role | Stages | What it is |
| --- | --- | --- |
| `intake_form` | 1, 3, 4 | The form, as accepted at stage 0 |
| `venue_record` | 1, 3, 4 | `check_input.py`'s `venue`: the tier and taste cluster come from here, never from you |
| `reference_paper` | 1, 3, 4 | Each PDF the user placed next to the form |
| `dataset`, `code` | 1, 3, 4 | The user's folders, read-only |
| `user_profile`, `defaults` | 3, 4 | Hardware, preferences; system defaults |
| `user_taste` | 3, 4 | The stage 2 answers; all fields may be empty |
| `question_check` | 3, 4 | Your accepted stage 1 result |
| `lifting_proposal` | 3 (round 2+), 4 | Your latest stage 3 result |
| `human_notes` | 3 (round 2+), 4 | The user's answers: `{question_id, answer, edits}` |

The venue taste profiles are in `scripts/venue_tastes.json`, read directly.

## Loops and limits

- **Stage 0.** No limit; the user fixes the form until it is valid.
- **Stage 1.** No limit. From the third `needs_revision` in a row, start `message_to_user` with your
  rewrites, because the user is likely stuck on wording, not on substance.
- **Stage 2.** Shown once. Empty answers are valid and mean "no specific taste"; nothing is asked again.
- **Stage 3.** `params.lifting_round` starts at 1. The `lifting_choice` question has no default: the
  campaign waits for the user. If the user answers `none` with what is missing, the control plane
  reruns stage 3 with the next round. After round 3, the user must pick an option or write their own
  lifted problem; stage 4 then checks it with the three tests and reports any failure at G0.
- **Stage 4.** Asks nothing. Anything still open is an intake assumption, flagged in `summary` for G0.

## What you never do

- Continue with a question that has not passed stage 1, or edit the accepted question.
- Choose the lifted problem for the user, or merge two options without being asked.
- Set the tier or the taste cluster yourself: they come from `venue_record`.
- Infer a user taste the user did not state.
- Ask the user for anything stage 0 already checked.
