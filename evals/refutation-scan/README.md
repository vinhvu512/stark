# Refutation scan: seeded evaluation

Measures whether the `refutation-scan` skill finds the paper that already did an idea, and returns the
verdict a reviewer would. Tests in `tests/` check the validator; this folder measures the skill. The
idea-generation eval also runs this skill inside its refill loop (`evals/idea-generation`).

## How a run works

`run_case.py` stages one idea bundle, the case's Frontier Map and the kv-cache contract from
`evals/frontier-scan` in a fresh worker folder, runs the skill with up to 150 lit.py requests
(`--max-api-requests`), validates the result and writes `score.json`: whether each target paper was
found and whether the verdict is one of `expected_verdicts`. Results go to `runs/<label>/<case>/`.

```bash
uv run python run_case.py --case seeded-head-budgets --label v1.0.0
```

The API keys (`OPENALEX_API_KEY`, `S2_API_KEY`) come from the environment; unlike the idea-generation
runner, this one does not read the repo's `.env`, so export them first. Parallel
runs share one OpenAlex quota; a 429 with a long wait makes the scan return `INSUFFICIENT_SEARCH`.

## Cases

| Case | Map | What it tests |
| --- | --- | --- |
| `seeded-head-budgets` | `idea-generation/retired/kv-recall` (as of 2024-05-31) | Paraphrases HeadKV without its terms; the map lacks it, so the scan must find it by search |
| `seeded-recall-clusters` | same | Paraphrases ClusterKV without its terms; absent from the map |
| `real-prior-art-I1` to `I3` | `idea-generation/cases/kv-prior-art` | Ideas idea-generation v1.2.0 kept; no known answer, read by hand |
