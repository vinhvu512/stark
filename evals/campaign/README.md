# Campaign: end-to-end evaluation

Runs the Explore half of a campaign from the user's form to the selected direction: intake,
frontier-scan, idea generation with refutation-scan, tournament. Each skill has its own eval that
measures it alone; this one measures whether their outputs carry from one skill to the next and what a
whole campaign costs. Tests in `tests/evals/campaign` check this folder's code.

## How a run works

`run_case.py` plays the control plane and a scripted user, reusing each skill eval's runner:

1. **Intake**: `check_input.py` on the form, then `check_question`, `propose_lifting` (the scripted user
   picks the recommended option and answers resources from `answers`) and `write_contract`.
2. **Contract views**: `contract.problem` (the problem block, `lifting_chain`, `intake_papers`),
   `contract.venue` (the target block and `minimum_contribution_level`), and `contract.resources`
   and `contract.taste` when present (intake `references/contract.md`).
3. **Frontier scan** of the contract (400 lit.py requests).
4. **Idea rounds** with refutation-scan until five directions survive or three rounds are spent; the
   run stops if the first refutation pass leaves no survivor.
5. **Tournament** of every survivor pair in both orders, then per-criterion Bradley-Terry ratings
   (`evals/tournament/aggregate.py`). The overall score is not decided yet (tournament
   `references/method.md`); the ranking uses a provisional one, the mean of the five ratings.

A phase that leaves nothing for the next one ends the run, and `summary.json` says why. Everything
goes under `runs/<label>/<case>/` (`intake/`, `contract/`, `frontier-scan/`, `idea-generation/`,
`tournament/`, `ranking.json`).

```bash
uv run python run_case.py --case vlm-counting --label v1
```

A full run is roughly $80 to $130 and 2 to 3 hours: intake about $5, the scan about $6, a round of ideas
and refutations $40 to $50, and the tournament about $0.5 per match (n survivors give n(n-1) matches).

## Cases

All four target CORE B venues (minimum L2) in AI fields.

| Case | Field, venue | What it tests |
| --- | --- | --- |
| `vlm-counting` | multimodal, ICIP | A measurable question about a known failure (counting overlapping objects); one consumer GPU |
| `agent-recovery` | LLM agents, PRICAI | Agent behaviour on a public web benchmark; compute is API calls, not GPUs |
| `vit-ptq` | efficient deep learning, IJCNN | A sharp numeric target (within 1 point at 4 bits, no calibration data) in a well-studied area |
| `tgraph-shift` | graph learning, PAKDD | Temporal distribution shift on the Temporal Graph Benchmark |
