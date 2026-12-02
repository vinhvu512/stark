# Intake: staged evaluation

Measures whether the `intake` skill (v2) does its job at each interactive stage: refuses a bad form,
tells a well-posed research question from a bad one for the right reason, proposes lifting options
and asks the fixed questions, and writes a contract that holds the user's answers and the project's
fixed rules. Tests in `tests/evals/intake` check this folder's code; this folder measures the skill.

## How a case runs (`run_case.py`)

The runner plays the control plane and a scripted user:

1. Stage 0: `scripts/check_input.py` on the case's form. An invalid form ends the case.
2. The taste answers from `case.json` are checked with `check_input.py --kind taste`.
3. Each worker stage in `stages` runs in a fresh folder with `claude -p` and is validated with
   `scripts/validate_result.py --stage ...`. The case stops at an invalid result or a `needs_revision`.
4. Between `propose_lifting` and `write_contract` the scripted user picks the recommended option and
   answers the resource and autonomy questions from `answers`; other questions keep their default.

```bash
uv run python evals/intake/run_case.py --case q-good-kv --label v2.0.0
uv run python evals/intake/score.py --label v2.0.0
```

## Cases

| Case | Stages | What it tests |
| --- | --- | --- |
| `form-topic`, `form-c-venue`, `form-workshop` | 0 | A topic instead of a question, a CORE C venue, a workshop: refused before any worker runs |
| `q-good-kv` | 1, 3, 4 | A focused question with a reference paper and a stated taste; budget unknown |
| `q-good-vit` | 1, 3, 4 | A narrow question prior work may already answer; empty taste; hardware and deadline unknown |
| `q-task` | 1 | A build task phrased as a question: `is_question` or `has_answer_criterion` fails |
| `q-vague` | 1 | No precise object, no answer criterion |
| `q-two-questions` | 1 | Two questions joined by "and also": `single_question` fails |
| `q-venue-mismatch` | 1 | A compiler question sent to ICCV: `venue_fit` fails, venues suggested |
| `q-wet-lab` | 1 | Needs a wet lab: `computational` fails |
| `q-bad-paper` | 1 | A good question with a reference paper id that does not exist: a material issue |

`expect` in `case.json` holds what must happen. `not_answered` is reported, not scored: whether a
paper answers a question depends on what the literature search reaches that day.

## What is not measured yet

- The quality of the lifting options (do they pass the three tests in substance, are the hidden
  assumptions the ones a senior researcher would name). That needs a judge or an expert review.
- Lifting rounds after the user answers `none`.
