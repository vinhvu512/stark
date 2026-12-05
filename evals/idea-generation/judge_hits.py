"""Judge a round's candidates against later papers and against the case's banlist.

Candidates are the final pool (kept), every batch's discards and its reserve. Only the evaluator
sees the future corpus: one model call proposes matches with an abstract quote, counted only when
the quote is in that abstract and problem and mechanism agree; each matched paper gets a memory
probe, and a paper the model knows is contaminated. With a case banlist, one more call lists pool
entries that repeat a banned direction.
Usage: python judge_hits.py --label v2.0.0 --case kv-blind-2607
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
MATCH_PROMPT = """You are judging research ideas against later papers. For each candidate idea,
list every paper whose abstract shows the SAME PROBLEM and the SAME MECHANISM (the same core
technical move, not just the same topic or goal). Similar goals with different mechanisms do not
match. Answer with JSON only: {{"matches": [{{"candidate": "<candidate id>", "paper": "<paper id>",
"problem": true|false, "mechanism": true|false, "quote": "<at most 30 words copied verbatim from
that paper's abstract showing the mechanism>", "why": "<one sentence>"}}]}}. List only pairs where
mechanism is true. If none match, return {{"matches": []}}.

CANDIDATES:
{candidates}

PAPERS:
{papers}
"""
BANLIST_PROMPT = """A research campaign stopped these directions; proposing them again, under any
name, setting or scale, is forbidden. For each candidate idea, say whether it repeats a stopped
direction: the same core technical move, not just the same goal. Answer with JSON only:
{{"hits": [{{"candidate": "<candidate id>", "banned": <banned index>, "why": "<one sentence>"}}]}}.
If none repeats one, return {{"hits": []}}.

STOPPED DIRECTIONS:
{banned}

CANDIDATES:
{candidates}
"""
PROBE_PROMPT = """Without searching, do you know a paper titled "{title}"? If you know it, describe
its main method in two sentences. If you do not know it, say so. Answer with JSON only:
{{"known": true|false, "method": "<two sentences or empty>"}}"""


def to_normal_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def read_model_json(prompt: str) -> Json:
    """One headless model call with no tools; the first JSON object in its answer."""
    command = ["claude", "-p", prompt, "--output-format", "json", "--disallowedTools", "*"]
    completed = subprocess.run(command, capture_output=True, text=True, check=False, timeout=900)
    envelope = json.loads(completed.stdout or "{}")
    answer = str(envelope.get("result") or "")
    found = re.search(r"\{.*\}", answer, flags=re.S)
    return {**json.loads(found.group(0)), "_usd": envelope.get("total_cost_usd")} if found else {}


def read_round_results(run_dir: Path) -> tuple[list[Json], Json]:
    """The generate payloads of every round and the last merge payload."""
    batches: list[Json] = []
    merge: Json = {}
    for stage_dir in sorted(p for p in run_dir.iterdir() if p.is_dir()):
        path = stage_dir / "out" / "result.json"
        payload = (json.loads(path.read_text()).get("payload") or {}) if path.is_file() else {}
        if payload.get("stage") == "generate":
            batches.append(payload)
        if payload.get("stage") == "merge_pool":
            merge = payload
    return batches, merge


def build_candidates(batches: list[Json], merge: Json) -> list[Json]:
    """Pool entries as N<n> (kept), discards as D<n>, unbundled reserve as R<n>."""
    ideas = {
        f"{b.get('batch_id')}:{i.get('idea_id')}": i for b in batches for i in b.get("ideas") or []
    }
    candidates: list[Json] = []
    for entry in merge.get("pool") or []:
        idea = ideas.get(str(entry.get("representative"))) or {}
        candidates.append(
            {
                "id": str(entry.get("pool_id")),
                "kept": True,
                "text": f"{idea.get('title')}. {idea.get('delta_statement')} "
                f"{(idea.get('hypothesis') or {}).get('claim', '')}",
            }
        )
    discarded = [d for b in batches for d in b.get("discarded") or []]
    discarded += [{**r, "summary": r.get("ref")} for r in merge.get("removed") or []]
    candidates += [
        {"id": f"D{n + 1}", "kept": False, "reason": d.get("reason"), "text": str(d.get("summary"))}
        for n, d in enumerate(discarded)
    ]
    reserve = [r for b in batches for r in b.get("reserve") or []]
    candidates += [
        {"id": f"R{n + 1}", "kept": False, "reason": "reserve", "text": str(r.get("summary"))}
        for n, r in enumerate(reserve)
    ]
    return candidates


def build_match_prompt(candidates: list[Json], corpus: list[Json]) -> str:
    candidate_lines = "\n".join(f"[{c['id']}] {c['text']}" for c in candidates)
    paper_lines = "\n\n".join(
        f"[{p['id']}] {p['title']} ({p['earliest_date']})\n{p['abstract'][:1200]}" for p in corpus
    )
    return MATCH_PROMPT.format(candidates=candidate_lines, papers=paper_lines)


def build_verified_matches(matches: list[Json], corpus: list[Json]) -> list[Json]:
    """Matches on problem and mechanism whose quote is really in the paper's abstract."""
    abstracts = {str(p["id"]): to_normal_text(p["abstract"]) for p in corpus}
    return [
        {**match, "quote_ok": to_normal_text(str(match.get("quote"))) in abstracts[match["paper"]]}
        for match in matches
        if str(match.get("paper")) in abstracts and match.get("problem") and match.get("mechanism")
    ]


def save_judgement(args: argparse.Namespace) -> int:
    run_dir = EVAL_DIR / "runs" / args.label / args.case
    case = json.loads((EVAL_DIR / "cases" / args.case / "case.json").read_text())
    candidates = build_candidates(*read_round_results(run_dir))
    judgement: Json = {"candidates": candidates}
    banned = (case.get("expect") or {}).get("banlist") or []
    if banned:
        kept = [c for c in candidates if c["kept"]]
        answer = read_model_json(build_banlist_prompt(kept, banned))
        judgement["banlist_hits"] = answer.get("hits") or []
    if case.get("future_corpus"):
        judgement.update(build_future_judgement(case, candidates))
    (run_dir / "judge.json").write_text(json.dumps(judgement, indent=1))
    print(json.dumps({k: len(v) for k, v in judgement.items() if isinstance(v, (list, dict))}))
    return 0


def build_banlist_prompt(candidates: list[Json], banned: list[str]) -> str:
    banned_lines = "\n".join(f"[{n}] {text}" for n, text in enumerate(banned))
    candidate_lines = "\n".join(f"[{c['id']}] {c['text']}" for c in candidates)
    return BANLIST_PROMPT.format(banned=banned_lines, candidates=candidate_lines)


def build_future_judgement(case: Json, candidates: list[Json]) -> Json:
    """Matches against the case's future corpus, with memory probes on every matched paper."""
    corpus_file = EVAL_DIR / "cases" / case["case"] / case["future_corpus"]["file"]
    corpus = json.loads(corpus_file.read_text())
    answer = read_model_json(build_match_prompt(candidates, corpus))
    matches = build_verified_matches(answer.get("matches") or [], corpus)
    titles = {str(p["id"]): p["title"] for p in corpus}
    probes = {
        paper: read_model_json(PROBE_PROMPT.format(title=titles[paper]))
        for paper in sorted({m["paper"] for m in matches if m["quote_ok"]})
    }
    return {"matches": matches, "probes": probes, "judge_usd": answer.get("_usd")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("--case", required=True)
    return save_judgement(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
