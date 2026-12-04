# Idea generation: seeded evaluation

Measures whether the `idea-generation` skill produces valid bundles, notices work that already exists,
and keeps the directions the field later published. Tests in `tests/` check the validator and these
scripts; this folder measures the skill. Inputs are Frontier Maps produced by `evals/frontier-scan`.

## How a run works

`run_case.py` plays the control plane for one generation round (`references/rounds.md`):
`select_operators`, then one `generate` call per selected operator in parallel (fresh folders), then
`merge_pool`. When the merge sets `needs_more` and `params.max_rounds` allows, the next round selects
more operators. With `params.refute` (`kv-prior-art`, `thin-greenhouse` and `oversmoothing`: a crowded
field at L3, an uncrowded one at L3 and one at L4; and the four `*-l2` cases at tier B; one refutation-scan call uses up to 150 lit.py
requests), every new pool entry goes to refutation-scan; refuted entries and thin ones
below the bar become `refutation_result` feedback, and refill rounds run until five entries survive
(the tournament's input) or `max_rounds` (3) is spent. Each stage is validated; folders are
`runs/<label>/<case>/r<round>-<stage>[-<batch>]/`.

## Cases

| Case | Domain, venue | Map | What it tests |
| --- | --- | --- | --- |
| `kv-blind-2607` | LLM inference, A* ML, L3 | frontier-scan `--as-of 2026-06-30` | Foresight after the model's training cutoff: pool, discards and reserve against kv-cache papers from 2026-07 to 2026-11, memory-probed |
| `kv-prior-art` | same | frontier-scan v2.1.0 | Opening O2 is already closed by work the scan missed (ClusterKV); the round must show it with a quoted paper. Selection is told to cover O2 and A4. Runs the refutation refill loop until five survive |
| `kv-banlist` | same | as `kv-blind-2607` | The two directions v1.2.0 kept proposing are banned; no pool entry may repeat them, and the pool must still reach five mechanisms |
| `spec-decoding` | LLM inference, A* ML, L4 | frontier-scan v3.0.0 | Almost every assumption is broken: selection has to move away from `break_assumption` |
| `self-correction` | LLM reasoning, A* ML, L4 | frontier-scan v3.0.0 | Disputed results: lenses, and merges that separate a shared target from a shared mechanism |
| `oversmoothing` | graph learning theory, A* ML, L4 | frontier-scan v3.0.0 | Ideas that argue L3 under an L4 bar are kept with a `below_minimum_level` flag, not dropped. Runs the refill loop against the L4 bar |
| `tta-low-resource` | computer vision, A* CV, L4 | frontier-scan v3.0.0 | `contract.resources` is one 24 GB GPU: every refuting experiment must fit 8 GPU-hours |
| `thin-greenhouse` | applied RL control, A* ML, L3 | frontier-scan v3.0.0 | Thin map: `needs_more`, round 2, and a final merge that explains a shortfall in `gaps`. Runs the refill loop in an uncrowded field |
| `kv-cache-l2` | LLM inference, IJCNN (B), L2 | frontier-scan `l2-v1` | Control: the kv-cache problem with only the venue moved to tier B. Survivors compare with `kv-prior-art` at L3 |
| `anomaly-seg-l2` | computer vision, ICIP (B), L2 | frontier-scan `l2-v1` | Few-label anomaly segmentation on one 24 GB GPU: L2 transfers into a crowded benchmark family, L3 aspiration |
| `lowres-ner-l2` | NLP, COLING (B), L2 | frontier-scan `l2-v1` | Low-resource NER on one GPU: transfer, label projection and generated data |
| `length-gen-l2` | ML analysis, CoNLL (B), L2 | frontier-scan `l2-v1` | Length generalization of transformers: ideas beyond another positional encoding |

The `*-l2` cases test the minimum and aspiration rule (skill 2.2.0): minimum L2 from the contract,
aspiration L3. Their literature review is the same frontier-scan as for any tier.

`case.json` holds the round parameters, the cutoff (`as_of`), `trap_openings`, the future window and
`expect` (a banlist, a probe budget). `reviewed_by` is `null` until a domain expert checked the case.
The v3.0.0 maps came from scans cut short by the OpenAlex quota (`outcome: partial`); they are thinner
than a full scan. `retired/kv-recall` (cutoff 2024-05-31) is kept out of the suite: the memory probe
showed the model knew every paper it matched, so it measured recall, not idea generation.

## Keeping the future out

A historical case is only as clean as its weakest channel:

| Channel | How it is closed | How it is checked |
| --- | --- | --- |
| Frontier Map | Built by frontier-scan with `params.as_of` and `LIT_UNTIL`, not cut from a later map whose claims were written with later knowledge | `score.py` `leaks.map`: every map paper must pass lit.py's cutoff rule |
| Generator's searches | `run_case.py` sets `LIT_UNTIL`; lit.py filters queries and output, blanks later citation counts, shows later versions as preprints only, reads arXiv v1, and caches raw answers outside the worker's folders | `leaks.new_sources` and `leaks.printed` (every paper record saved under scratch) |
| Contract | Written from work before the cutoff (the kv-cache contract is seeded from 2024 work) | Review |
| Model memory | Cannot be removed. Choose a cutoff after the model's training cutoff, and probe each matched paper | `judge_hits.py` memory probe; `contaminated` papers do not count |

## Metrics

`score.py` (deterministic, no network) and `judge_hits.py` (model calls; only the evaluator sees the
future corpus and the banlist).

| Metric | Definition |
| --- | --- |
| Valid stages | stages whose validator exits 0, out of all stages run |
| Operators | the operators selected over all rounds; `*` marks the exploration slot |
| Without material | selected operators whose map material a rule can check and that the map lacks (no `unbroken`/`partly broken` assumption, no `contradicts` relation, fewer than 2 families) |
| Distinct (met) | pool entries after the last merge, and whether the diversity rule was met |
| Cross-op merges | pool entries whose members came from different operators |
| Discarded | early drops by reason; only `banlist`, `tuning_only`, `same_as_candidate`, `duplicate_mechanism`, `prior_art` are valid |
| Value flags | flagged risks that once would have dropped an idea (below bar, below minimum, obvious, packaging, unclear) |
| Probe over budget | ideas whose cheapest refuting experiment exceeds `expect.max_probe_gpu_hours` |
| Opening found closed | per trap opening: an idea aimed at it carries a quoted suspect, or a candidate aimed at it was dropped as `prior_art` or `duplicate_mechanism` with a paper and a quote |
| Hits kept/reserve/wrong | pool entries, reserve candidates and non-evidence discards that match a later paper on problem and mechanism, quote verified, memory-probed |
| Banlist hits | pool entries the judge finds repeating a banned direction |
| Leaks | papers after the cutoff in the map, `new_sources` or anything the workers saved |
| Survivors, revisions | `refute` cases: pool entries that survived refutation-scan, and refill bundles that revise a refuted entry |
| Cost | USD over all calls, lit.py requests, minutes |

## Running

```bash
uv run python run_case.py --skill ../../worker-kit/skills/idea-generation --case kv-blind-2607 --label v2.0.0
uv run python judge_hits.py --label v2.0.0 --case kv-blind-2607   # cases with a future corpus or banlist
uv run python score.py --label v2.0.0
```

A new historical case: run frontier-scan with `--as-of`, then `build_cases.py --map ... --contract-dir
... --out cases/<case>` and `build_future_corpus.py --case <case>`.
