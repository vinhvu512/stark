# Taste: the venue's and the user's

A campaign's taste has two parts. The venue taste is defined by ARF ahead of time, per cluster of
conferences. The user taste comes from four fixed questions the user may leave empty. The contract's
`taste` block holds both, and every later task (idea generation, the tournament, writing, review)
reads it from there.

## Venue taste: defined by ARF

`scripts/venue_tastes.json` holds one short profile per cluster: ML (NeurIPS, ICML, ICLR...), learning
theory (COLT, ALT), vision (CVPR, ICCV, ECCV...), NLP (ACL, EMNLP...), general AI, robotics, data
mining and IR, data management, systems, security, theory of computation, graphics, HCI, and software
engineering and PL, plus `general` for venues no cluster covers. `check_input.py` puts the venue's
cluster in `venue_record.taste_cluster`.

Each profile has a one-line `summary` and a few `preferred`, `ruled_out`, `evidence` and `writing`
points, plus the `floor` every cluster shares. They are starting hypotheses about what the cluster's
reviewers reward, to be calibrated against real reviews (PRD §7.1), not a checklist: use them to weigh
choices, never to reject the user's question. A venue in `general` gets the floor only; say so in
`summary` at G0.

Copy the profile as it is. Never add exemplar papers from memory.

## User taste: four fixed questions

After the question is accepted, the control plane shows these questions. Every answer is optional.
Keep this text in sync with `check_input.py --kind taste`.

```text
Your research taste (optional: leave everything empty if you have no preference)

1. What kinds of contribution do you rate low, or would not want this project to be?
   e.g. "another attention variant with a small benchmark gain"
        "results that need hundreds of GPUs to reproduce"
        "pure engineering with no insight"

2. What kinds of contribution do you prefer?
   e.g. "a simple mechanism with a clear explanation of why it works"
        "theory that explains something practitioners observe"
        "a new benchmark or analysis that exposes a failure of current methods"

3. Is there a paper whose kind of contribution you would like this project to resemble?
   (up to 3; DOI, arXiv id or link, and what you like about it)
   e.g. arXiv 1512.03385 (Deep Residual Learning): "one simple idea, shown to matter by a clean
        depth ablation"

4. Is there a researcher or a paper whose writing you like?
   (up to 3; a name, a paper, or both, and what you like about it)
   e.g. arXiv 1706.03762 (Attention Is All You Need): "short, and one figure explains the whole
        method"
```

The answers are saved as `user_taste.json`:

```json
{
  "deprioritized": ["another attention variant with a small benchmark gain"],
  "preferred": ["a simple mechanism with a clear explanation of why it works"],
  "contribution_models": [{"paper": "1512.03385", "what_to_emulate": "one simple idea, ..."}],
  "writing_models": [{"researcher": "", "paper": "1706.03762", "what_to_emulate": "short, ..."}]
}
```

All four empty means the user has no specific taste: record `user.is_empty: true` and ask nothing more.
Never infer a taste the user did not state.

## Building the contract's `taste` block (stage `write_contract`)

1. `venue`: the cluster's profile, copied, with `cluster` and the file's `version`.
2. `user`: the answers as given. Resolve every paper with `lit.py get` and store the record id next to
   the user's text; a paper that does not resolve stays with a `gap`. For a researcher, `lit.py author`
   may find their papers; keep the name if it does not. Writing models guide tone and structure only:
   later tasks never copy text from them.
3. `ruled_out` and `preferred`: the floor, then the venue's points, then the user's, without
   duplicates. These two lists are what later tasks filter and rank by.
4. `conflicts`: every user point that contradicts the venue's (the user prefers pure theory, the venue
   is CVPR; the user rules out large-scale experiments, the cluster expects scale), as
   `{user_point, venue_point, note}`. Do not resolve them: flag them in `summary` for G0.

The user taste also informs stage `propose_lifting`: mention it in `recommended_reason` when it favours
one option, and never drop an option only because of it.
