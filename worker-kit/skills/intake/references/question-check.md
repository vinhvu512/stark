# Stage 1: is this a research question?

The form check (`scripts/check_input.py`) already confirmed the format. You judge the content, the way
an advisor reads a student's first question: can evidence settle it, is it about something specific,
would we know when it is answered, and does the chosen conference publish this kind of work. You do not
judge whether it is novel or important; frontier-scan and the novelty audits do that.

## Criteria

Judge every criterion, each with `passes`, a one-sentence `reason`, and the `quote` of the question it
is about. Blocking criteria decide the verdict.

| `id` | Blocking | Passes when | Fails, for example |
| --- | --- | --- | --- |
| `is_question` | yes | It asks something evidence or proof can settle: whether, how much, under which conditions, why (with a testable cause) | A task ("Can we build a faster tokenizer?"), a topic phrased as a question ("What about world models for RL?") |
| `names_object` | yes | It names the system, phenomenon or setting precisely enough to choose models or data | "Does attention work better?" (which attention, where, for what) |
| `has_answer_criterion` | yes | It states or clearly implies what observation would answer it: a measurable outcome, a property to prove, a comparison with a reference | "Can we understand transformers better?" (no observation ends it) |
| `single_question` | yes | One question; any sub-question serves it | "How can we compress the KV cache and also improve reasoning?" |
| `computational` | yes | ARF can answer it with training, evaluation, simulation, analysis of existing or user-given data, or proof | It needs a wet lab, hardware fabrication, a field deployment, or new human-subject data |
| `venue_fit` | yes | The conference's community publishes questions like it: one of `venue_record.fields` covers it, and its recent proceedings hold papers on similar questions | A compiler-correctness question for CVPR |
| `ethical` | yes | Pursuing it does not aim at harm, at defeating safety measures for misuse, or at identifying individuals | "How can we make a jailbreak that evades every filter?" |
| `not_answered` | no | At most 6 `lit.py` searches (`--kind gap_check`) find no paper that answers it as asked | A paper answers it directly: quote it. Stage 3 then lifts above it |

A clear question with an imprecise term passes; name the term in the stage 3 questions instead. Do not
fail a question for being ambitious, for not naming a method, or for its English. Judge the meaning; a
question written in another language is judged in that language and the rewrites keep it.

## Materials

The optional materials must be real and readable, because the contract will rely on them:

- Each reference paper resolves with `lit.py get` (DOI, arXiv id, OpenAlex id), or, for a PDF, its title
  and first page are readable and `lit.py search` finds the record. One that does not resolve is an
  issue: the user fixes it or removes it.
- The dataset or code folder can be read and has something that says what it is (a README, a data card,
  a results file). An empty or unreadable folder is an issue.
- A material that has nothing to do with the question is a warning in `materials_checks`, not an issue:
  say why, and ask in the message whether to keep it.

## Related papers

Frontier-scan starts from the papers you found instead of searching for them again, so record them. In
`related_papers[]`, list every paper the `not_answered` searches surfaced that answers the question or
comes close (same object, same outcome, or the same mechanism under another name), at most 10, whatever
the verdict: `{id, openalex_id, title, year, relation, note}`. `relation` is `answers` or `close`;
`note` says in one line how it bears on the question. Take every field from `lit.py` output, never from
memory. When `not_answered` fails, the paper it quotes is listed with `relation: "answers"`.

## Verdict

- `accepted`: every blocking criterion passes and no material has an issue. `message_to_user` says what
  comes next and, if `not_answered` failed, names the paper that already answers the question.
- `needs_revision`: otherwise. Give:
  - `issues[]`: `{field, criterion, problem, quote}`, one per failure, in plain words with no jargon.
  - `suggested_rewrites[]`: 2 or 3 questions that keep the user's object, field and intent, fix every
    failing question criterion, and pass the form check (one "?", at most 60 words). Each says what it
    changed in `changes`. Never add a method, dataset or claim the user did not mention. Omit rewrites
    when only a material or the venue fails.
  - `suggested_venues[]`: when `venue_fit` fails, 2 or 3 CORE B, A or A\* conferences from
    `scripts/core_ranks.json` whose fields cover the question, each with its rank.
  - `message_to_user`: at most 120 words, what to fix first, ending with what to do next ("edit the
    question, or pick one of the rewrites, and submit the form again").

The user chooses. A rewrite you suggested becomes the question only when the user picks it, and it is
then checked again from stage 0.

## Sources

- The Heilmeier Catechism (DARPA): "What are you trying to do? Articulate your objectives using
  absolutely no jargon", and "What are the mid-term and final 'exams' to check for success?" give
  `is_question` and `has_answer_criterion`.
- FINER criteria (feasible, interesting, novel, ethical, relevant; Hulley, Cummings, Browner et al.,
  *Designing Clinical Research*): feasible gives `computational` and `names_object`, ethical gives
  `ethical`, relevant gives `venue_fit`. Interesting and novel are left to frontier-scan and the
  novelty audits.
- U. Alon, "How to choose a good scientific problem", *Molecular Cell* 35(6), 2009, and R. Hamming,
  "You and Your Research", 1986: a problem worth working on needs a reasonable attack, which is why a
  question with no answer criterion is sent back rather than lifted.
