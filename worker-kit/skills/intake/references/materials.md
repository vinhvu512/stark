# The question's kind and the user's materials

The question sets where the search starts; the materials say what the user already has. Neither limits
how widely the search ranges later.

## `question_kind`

Set at stage 3 from the accepted question and the materials.

| `question_kind` | Example | Lifting | Specific risk and how intake counters it |
| --- | --- | --- | --- |
| `broad` | "Which properties of a learned world model limit sample efficiency in model-based RL on Atari 100k?" | Lift down: options are measurable sub-problems | Too wide, burns the exploration budget: each option names its benchmarks |
| `focused` | "Can a decoder-only LLM keep its LongBench accuracy with 10% of the KV cache?" | Lift up to the problem and its hard part | Anchoring on the user's first method: the three lifting tests |
| `narrow` | "Is the growth of attention logits in a few heads the cause of loss spikes in ViT-S/16 training?" | Check whether it is answered (`not_answered`); options start above any answering paper | Already done: the below-bar check |

## Materials

| Material | What intake does | Specific risk and how intake counters it |
| --- | --- | --- |
| Reference papers | Resolve each with `lit.py`; read the abstract and the method; quote what the contract relies on. If one is the artefact the question extends, it is level 0 of the lifting chain and a likely baseline once the idea's protocol is set | Anchoring on its limitations: limitations are not assumptions (`lifting.md`) |
| Dataset | Read its card or README: size, splits, licence, what is labelled. Offer at least one lifting option where the data answers something the frontier has not | Stays at application level (L2): the bar is set by the tier, not by the data |
| Source code | Read the README, the entry point and any results file; state what it does and the numbers it reaches now, with the file and line. Rate its current level (below-bar check) | The user's sunk cost: the check states the level plainly |

Record each material in `payload.materials`: `reference_papers` as `lit.py` record ids,
`dataset` as `{location, summary}`, `code` as `{location, summary, current_results}`, or `null`.

## Below-bar check

Applies when the user gave code or a reference paper they extend, or the question is `narrow`.

1. State what the material or question already shows, and rate it on the Contribution Ladder
   (`contract.md`) with the evidence each level requires. A gain with no ablation that isolates a
   mechanism is at most L1.
2. For a `narrow` question, reuse the stage 1 searches; if a paper answers it, quote it.
3. If the current level is below `minimum_contribution_level`, set `applies: true` and list the options
   with what each gives up: `raise_level` (which assumption to break), `lower_tier` (another venue the
   user would accept, never below `B`; not offered for a `B` venue), `stop`. Never choose for the user.
