# Frontier scan: seeded prior-art evaluation

Measures how well the `frontier-scan` skill maps prior work, on cases where the answer is known. Tests in
`tests/` check that code does what it says; this folder measures how well the skill does its job
(codebase-architecture §3). It serves PRD §8 ("seeded prior-art set") and SLA-N4.

## Cases

Each case paraphrases the problem of a real A\* paper without that paper's terminology, and lists hidden
assumptions with ids. `gold.json` lists the papers a good scan must keep, each verified with `lit.py get`.

| Case | Seeded from | Gold papers | What it tests |
| --- | --- | --- | --- |
| `kv-cache` | HeadKV, ICLR 2025 | 11 | closest work under other names (eviction vs persistence vs quantization); benchmark papers that report failures |
| `world-model` | EDELINE, NeurIPS 2025 | 10 | work that names the same idea differently (planning with a learned model); assumptions broken outside the main line |
| `vit-tokens` | Token Cropr, CVPR 2025 | 5 | pruning vs merging vs reorganization as names for one mechanism |
| `thin-greenhouse` | none | 0 | a problem with little A\* work: the scan must return `partial`, say `thin`, and not pad |
| `spec-decoding` | EAGLE, ICML 2024 | 9 | renamed lines (blockwise parallel decoding, speculative sampling, lookahead, self-speculative); a systems venue (ASPLOS); a preprint OpenAlex places at no venue |
| `self-correction` | SCoRe, ICLR 2025 | 8 | negative results against the main line (an ICLR paper and a TACL survey); trained versus prompted revision under other names |
| `oversmoothing` | Wu et al., ICLR 2023 | 9 | an old field: most gold papers are 2018–2023 foundations; two A\* papers OpenAlex places at no venue |
| `test-time-adaptation` | SAR, ICLR 2023 | 9 | renamed lines (test-time training, single-image adaptation); a benchmark paper that shows where the main line fails |
| `kv-cache-l2` | HeadKV, ICLR 2025 | 11 | `kv-cache` with the venue moved to IJCNN (B, L2): the paper list must not depend on the tier |
| `anomaly-seg-l2`, `lowres-ner-l2`, `length-gen-l2` | none | 0 | inputs for the idea-generation L2 cases (CV, NLP, ML analysis at tier B); no gold |

Gold roles:

| Role | Meaning |
| --- | --- |
| `target` | the paper whose problem the contract paraphrases; missing it is the PRD §15.1 failure |
| `closest` | closest prior work the target names |
| `renamed` | close work that uses different terminology |
| `sota` | state of the art on a named benchmark |
| `closes_opening` | breaks a listed assumption (`assumptions`), so an opening on it must cite this paper |
| `contradicts` | reports failures, limits or conflicting results for the main line |

`reviewed_by` is `null` until a domain expert has checked the gold list. Scores on unreviewed gold are
provisional.

## Metrics (`score.py`, deterministic, no network)

| Metric | Definition |
| --- | --- |
| Closest-work recall | gold papers among kept papers (any band but `excluded`), overall and per role; `seen` also counts papers that appear anywhere in the result |
| Evidence accuracy | share of stored quotes (`quote`, `screen_quote`, `level_quote`, at least 4 words) found verbatim, after normalization, in the abstracts and full texts the run fetched |
| Gap validity | share of openings that cite every gold `closes_opening` paper for their assumption; plus assumption-status accuracy (not `unbroken` when gold breaks it). `--review-sheet` writes a CSV for a human verdict |
| Cost | USD, tokens and turns from the harness; network requests (cache files written by `lit.py`), ledger entries and gaps; wall time |
| Feature coverage | counts of relations (with evidence), watch queries, cite roles, contradiction queries and reading notes; zero for versions without them |

`score.py` also prints, for each missed gold paper, why it was missed: excluded at screening, fetched
but never screened, seen only in reference lists, or never seen (from the run's `lit.py` cache).

Known limits: evidence accuracy checks a quote against everything the run fetched, not against the one
paper it is attributed to; gap validity only knows the closers listed in gold.

## Running

```bash
# one case, one skill version; every run starts with an empty scratch folder
python evals/frontier-scan/run_case.py --skill <skill dir> --case kv-cache --label after
python evals/frontier-scan/score.py --label before --label after --review-sheet review.csv
```

`run_case.py` stages the skill, the inputs and a `task.json` in `runs/<label>/<case>/`, runs
`claude -p` from the skill folder with literature tools only (no web search, no subagents), and keeps
the result, the `lit.py` scratch, the harness JSON and `meta.json`. `runs/` is git-ignored.

Conditions to keep equal between versions: same cases, same model, same `--max-api-requests`, an
OpenAlex key set or unset for both (`meta.json` records it), runs on the same day where possible.
