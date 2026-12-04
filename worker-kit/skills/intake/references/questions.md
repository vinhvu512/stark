# Questions to the user

Intake asks the user at three points only: stage 1 (when the question needs revision; the message and
rewrites are the question), stage 2 (taste: four fixed questions the control plane shows, `taste.md`)
and stage 3 (lifting). Stage 4 asks nothing. A worker never waits: questions
go in `open_questions[]`, the control plane relays them and reruns intake with `human_notes[]`.

## Format

`{id, question, why_it_changes, field, options, default_if_unanswered}`. `id` is `Q1`...; `field` names
the contract field the answer sets. `default_if_unanswered` is `null` only for `lifting_choice`, which
the user must answer. Write for a researcher who has not read this skill: no ARF jargon, no field names
in `question`.

## Stage 3

Always `lifting_choice`, `hard_assumptions` and `missing_assumptions` (`lifting.md`), and, in round 1,
the three resource questions below. Add at most 2 more, only if two plausible answers would give two
different contracts. For each candidate, write the two answers and the field each would set; if both
give the same contract, decide yourself and record an intake assumption instead. In round 1 also ask
the autonomy question below. At most 9 questions in total.

### Resource questions (round 1, always)

Ask them even when `user_profile` has an answer: profiles go stale. Put what you already know in the
question as a suggestion the user can confirm. Every one offers `unknown`, which is also its default.

| `field` | Ask | Example `question` |
| --- | --- | --- |
| `resources.user_hardware` | Which GPUs the user can use for this project, how many, and for how long | "Which GPUs can this project use, and how many? Your profile lists 2x H200 (141 GB); is that still right? Answer 'unknown' if not decided." |
| `resources.max_budget` | The most the user will spend in total, in USD, on LLM API calls and rented compute | "What is the most you want to spend on this project in total (LLM API and rented GPUs), in USD? Answer 'unknown' if you have no limit yet." |
| `target.deadline` | The date the paper must be ready, which may be earlier than the venue's deadline | "By when must the paper be ready for <venue and year>? It can be earlier than the submission deadline. Give a date, or 'unknown'." |

### Autonomy question (round 1, always)

The only autonomy choice the user makes. `field` is `autonomy.stop_each_phase`, `options` `yes` and
`no`, `default_if_unanswered` `yes`, and the question says it is recommended:

"Should ARF stop after each phase (idea selection, execution, writing, audit) so you can review and
discuss before it continues? (Recommended for this MVP: yes)"

Never ask about the critical stops: they are always on (`contract.md`, block 7).

Never state a venue deadline as fact unless `lit.py` or the venue record gave it; say "usually" and
let the user give the date. In later lifting rounds, ask again only what is still unanswered.

Extra questions that usually qualify:

| Field | When to ask |
| --- | --- |
| `evaluation.mode` | The question or materials name a benchmark but not whether ARF may add others |
| `problem.scope` | A model family, data regime or setting could be in or out, and the choice changes the lifted problem |

Never ask about the question, the venue or taste (stages 0 to 2 settled them), things you can look up (a
metric's direction), style, or to confirm your own choices. A stubbed clarification is
worse than none: GPT Researcher answers every clarifying question with "Automatically proceeding with
research".

## Stage 4

`human_notes[]` holds the answers. Apply each one; when an answer changes a field, add
`{field, before, after, note}` to `changed_by_notes` and drop the intake assumption it replaces. An
unanswered question keeps its default. An `unknown` resource answer is recorded with
`status: "unknown"` (`contract.md`, block 6) and flagged at G0; never fill it with a guess presented as
the user's. Return `open_questions: []`; if something is still unclear,
decide, record an intake assumption, and flag it in `summary` for G0.
