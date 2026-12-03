"""Collect the papers that appeared after a case's cutoff, for judging candidates against them.

Runs lit.py searches (no LIT_UNTIL) over a window and keeps works whose earliest date (arXiv v1
month, else the record date) falls inside it, so nothing the generator could see counts as future.
Usage: python build_future_corpus.py --case kv-blind-2607 [--per-query 15]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
LIT = EVAL_DIR.parents[1] / "worker-kit" / "skills" / "frontier-scan" / "scripts" / "lit.py"
KV_CACHE_QUERIES = (
    "kv cache compression",
    "kv cache eviction",
    "kv cache quantization",
    "kv cache budget attention heads",
    "sparse attention long context decoding",
    "kv cache merging tokens",
    "kv cache retrieval offloading",
    "long context inference memory llm",
)


def to_earliest_date(paper: Json) -> str | None:
    """arXiv v1 month when there is one; otherwise the record date unless it is only a year."""
    found = re.match(r"^(\d{2})(\d{2})\.\d{4,5}", str(paper.get("arxiv_id") or ""))
    if found:
        return f"20{found.group(1)}-{found.group(2)}-01"
    date = str(paper.get("publication_date") or "")
    return date if date and not date.endswith("-01-01") else None


def read_lit_papers(arguments: list[str], scratch: str) -> list[Json]:
    command = [sys.executable, str(LIT), *arguments, "--max-abstract", "1500"]
    environment = {**os.environ, "ARF_SCRATCH": scratch}
    environment.pop("LIT_UNTIL", None)
    completed = subprocess.run(
        command, capture_output=True, text=True, env=environment, check=False
    )
    records = [json.loads(line) for line in completed.stdout.splitlines() if line.startswith("{")]
    return [r for r in records if r.get("kind") == "paper"]


def read_window_papers(window: Json, per_query: int, scratch: str) -> list[tuple[str, Json]]:
    """(found by, paper) for every search hit in the window and every curated id."""
    found: list[tuple[str, Json]] = []
    for query in KV_CACHE_QUERIES:
        arguments = ["search", "--query", query, "--since", window["since"]]
        arguments += ["--until", window["until"], "--limit", str(per_query)]
        found += [(query, p) for p in read_lit_papers(arguments, scratch)]
    curated = window.get("curated") or []
    if curated:
        found += [("curated", p) for p in read_lit_papers(["get", *curated], scratch)]
    return found


def build_corpus(case: Json, per_query: int) -> list[Json]:
    window = case["future_corpus"]
    corpus: dict[str, Json] = {}
    with tempfile.TemporaryDirectory() as scratch:
        for query, paper in read_window_papers(window, per_query, scratch):
            earliest = to_earliest_date(paper)
            if earliest is None or not window["since"] <= earliest <= window["until"]:
                continue
            corpus.setdefault(
                str(paper["openalex_id"]),
                {
                    "id": paper["openalex_id"],
                    "arxiv_id": paper.get("arxiv_id"),
                    "title": paper.get("title"),
                    "earliest_date": earliest,
                    "venue": paper.get("venue"),
                    "abstract": paper.get("abstract") or "",
                    "found_by": query,
                },
            )
    return [p for p in corpus.values() if len(p["abstract"].split()) >= 40]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", required=True)
    parser.add_argument("--per-query", type=int, default=15)
    args = parser.parse_args(argv)
    case_dir = EVAL_DIR / "cases" / args.case
    case = json.loads((case_dir / "case.json").read_text())
    corpus = build_corpus(case, args.per_query)
    (case_dir / case["future_corpus"]["file"]).write_text(json.dumps(corpus, indent=1))
    print(json.dumps({"case": args.case, "papers": len(corpus)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
