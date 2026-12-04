# Problem lifting and assumption mining

PRD §9 rule 2: work back from the user's question and materials to the problem they serve and list its
hidden assumptions, so that the search asks which assumption to break instead of which limitation to
patch. Starting from a paper anchors a system on patching it (PRD §3.1); this file is the
countermeasure. Lifting is decided with the user (stage 3, below), because the right level depends on
what the user wants to spend the campaign on, which only the user knows.

## The lifting chain

Climb one step at a time and write every step in `lifting_chain`. Level 0 is the user's code or
reference paper when they gave one, otherwise the accepted question itself:

| Level | Question | Example (a long-context KV-cache eviction paper) |
| --- | --- | --- |
| 0. Artefact | What does the input do? | Keeps a fixed number of high-attention tokens per head at prefill |
| 1. Claim | What does it claim to improve, measured how? | Same LongBench score with 10% of the cache |
| 2. Problem | What would a user need even without this method? | Answer accurately over long inputs while memory for past tokens stays small |
| 3. Hard part | Why is that hard? | The state a transformer keeps grows linearly with input length; which parts later queries need is unknown when they arrive |
| 4. Problem class | What family of problems is this an instance of? | Bounded-memory inference over a growing context |

Stop at the highest level that still passes the three tests. Usually that is level 2 or 3; level 4 is
for broad questions, and too high a level turns the campaign into a survey.

### Three tests for `lifted_problem`

1. **No method name, no mechanism.** It states what must be achieved and under which constraint, not
   how. "Select tokens by attention" is a method; "keep memory small without losing what later queries
   need" is a problem.
2. **At least three solution families.** Name three structurally different ways to attack it (for the
   example: drop tokens, store them more cheaply, recompute them on demand). If you cannot, lift one
   more step; if you can name dozens across unrelated fields, step down.
3. **The input is one answer among them.** The artefact must appear as one family's instance, not as
   the definition of the problem.

For a broad question, lift down instead: offer measurable sub-problems the venue's community would
recognise as open, as separate options.

For a narrow question that `not_answered` showed is already answered, every option starts one level
above the answering paper, and its chain quotes that paper.

## Assumption mining

Read the lifted problem and the input with four lenses, and write each assumption as one falsifiable
sentence:

| Lens | Ask | Example |
| --- | --- | --- |
| Formulation | What is held fixed in inputs, outputs, objective, what is observed? | "Every attention head needs the same share of the memory budget" |
| Design choices treated as given | What does every method in this line do the same way without testing it? | "Once a past token is judged unimportant, it stays unimportant" |
| Evaluation | What do the benchmarks and metric assume about use? | "One query per context" |
| Resources | What compute, data or hardware regime is assumed? | "The cached state is stored at full precision" |

For each candidate write `if_false`: what would become possible if it were false. Drop it if that is
empty or trivial.

### Classes

| Class | Meaning | Use in the search |
| --- | --- | --- |
| `hard` | Physics, definitions or the task itself; breaking it changes the problem | Kept fixed; list only one or two so later tasks know the boundary |
| `soft` | A convenience everyone states and accepts | Can be relaxed; usually yields L2 to L3 |
| `hidden` | Never stated, done by everyone | The most productive to break; usually where L3 to L4 directions start |

### Sources

Every assumption needs a source: a quote of at most 30 words with its locator from the input, or
`field practice` with at least one `lit.py` paper id that relies on it. An assumption with no source is
a guess; write it as an intake assumption instead.

### What is not an assumption

- A limitation the paper lists itself ("we only test on English"). Those are patches; at most one may
  appear, and only if it is also a hidden assumption of the whole line of work.
- A wish ("the method should be faster").
- A restatement of the method ("tokens are selected by attention score").

## Example from the contract design

Input: a long-video model with code. Lifted problem: process long videos without computation that grows
with their length. Assumptions: every frame must be processed (hidden); attention covers the whole video
(hidden); frames are sampled at a fixed rate (soft). Lifting moves the search from "beat method X on
benchmark Y" (L1) toward a new mechanism or formulation (L3 to L4).

## Stage 3: proposing lifted problems to the user

Return 2 or 3 `lifting_options`, never one: a single option is a decision taken for the user. The
options must differ in substance, by level (problem vs. hard part vs. problem class) or by which hard
part they centre on, not by wording. Each option has:

| Field | Content |
| --- | --- |
| `id` | `LP1`, `LP2`, `LP3`; a later round continues the numbering (`LP4`...) |
| `lifting_chain` | `[{level, statement, why_up}]`, level 0 to the option's level |
| `lifted_problem` | One sentence that passes the three tests |
| `tests` | `{no_method_name, solution_families[], input_is_one_family}`: the evidence for each test; at least 3 families |
| `hidden_assumptions` | 3 to 8 drafts in the contract's format (`A1`... within the option) |
| `reachable_level` | `{level, why}`: the highest ladder level this framing makes plausible, and why in one sentence |
| `gives_up` | What this framing leaves out of the campaign, in plain words |

Set `recommended` to one option id, with `recommended_reason` tied to the venue's bar
(`venue_record.tier`) and the user's materials. The user decides; the recommendation is advice.

Ask these questions in `open_questions` (format in `questions.md`):

1. `lifting_choice` (required, no default): which option, with an `edits` box; or `none`, saying what
   is missing. The options are the option ids and `none`.
2. `hard_assumptions`: which listed assumptions must stay fixed for this user (their deployment,
   hardware or definition of the task). Default: the classes as you proposed them.
3. `missing_assumptions`: what the field takes for granted that is not on the list. Default: none.
4. In round 1, the three resource questions in `questions.md`: GPUs, maximum budget and deadline, each
   allowing `unknown`; and the autonomy question (stop after each phase, recommended yes).

### Later rounds

When the user answered `none`, read `human_notes` and the previous `lifting_proposal`. Address every
point the user raised and say how in each new option's `gives_up` or `recommended_reason`. Do not
re-offer an option the user rejected with a new wording. After round 3, `interaction.md` applies.

## Stage 4: applying the user's choice

Take the chosen option as the contract's `lifted_problem`, `lifting_chain` and `hidden_assumptions`,
then apply the user's `edits`, hard-assumption marks and missing assumptions. Renumber assumptions
`A1`... in the final order; these ids are stable for the whole campaign. A missing assumption the user
named needs a source like any other; if you cannot find one, keep it with `source: "user"` and the
user's words. If the user wrote their own lifted problem, apply the three tests to it and report any
failure in `summary`; never replace it.
