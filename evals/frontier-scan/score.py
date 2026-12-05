"""Score frontier-scan runs against the seeded prior-art set. Deterministic: no network, no LLM.

Metrics per case:
- closest-work recall: gold papers among the kept papers (any band but `excluded`), overall and
  per role; `seen` also counts papers that appear anywhere in the result, such as the screening log;
- evidence accuracy: share of stored quotes found in the source texts the run fetched (abstracts
  in the lit.py cache, saved full texts);
- gap validity: an opening on an assumption is valid only if every gold paper that already
  breaks that assumption is cited in the opening or in that assumption's `broken_by`;
  assumption status is right when it is not `unbroken` for such an assumption;
- cost: tokens, USD, turns and wall time from the harness; network requests (cache files written),
  ledger entries and gaps from lit.py's scratch.

Usage: python score.py --label before [--label after] [--review-sheet out.csv]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections.abc import Iterator
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
CASES_DIR = EVAL_DIR / "cases"
RUNS_DIR = EVAL_DIR / "runs"
TITLE_MATCH = 0.9
MIN_QUOTE_WORDS = 4
KEPT_BANDS = {"recent", "foundation", "credible_preprint", "concurrent", "overlap"}
BROKEN_STATUSES = {"broken", "partly broken", "partly_broken"}

Json = Any


# ------------------------------------------------------------------------------- normalization


def to_normal_text(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", ascii_text.lower())).strip()


def to_paper_keys(record: dict[str, Json]) -> set[str]:
    """Identity keys of a paper record or gold entry: OpenAlex id, arXiv id, DOI."""
    keys: set[str] = set()
    for field in ("openalex_id", "id"):
        value = str(record.get(field) or "")
        found = re.search(r"(W\d{5,})", value)
        if found:
            keys.add("openalex:" + found.group(1))
    for field in ("arxiv_id", "arxiv"):
        value = str(record.get(field) or "")
        if value:
            keys.add("arxiv:" + re.sub(r"v\d+$", "", value.lower().removeprefix("arxiv:")))
    doi = str(record.get("doi") or "").lower()
    if doi:
        keys.add("doi:" + re.sub(r"^https?://(dx\.)?doi\.org/", "", doi))
    return keys


def is_same_paper(record: dict[str, Json], gold: dict[str, Json]) -> bool:
    if to_paper_keys(record) & to_paper_keys(gold):
        return True
    left, right = to_normal_text(str(record.get("title") or "")), to_normal_text(gold["title"])
    return bool(left) and SequenceMatcher(None, left, right).ratio() >= TITLE_MATCH


# ------------------------------------------------------------------------------ result walking


def find_dicts(node: Json) -> Iterator[dict[str, Json]]:
    if isinstance(node, dict):
        yield node
        for child in node.values():
            yield from find_dicts(child)
    elif isinstance(node, list):
        for child in node:
            yield from find_dicts(child)


def find_papers(result: Json) -> list[dict[str, Json]]:
    """Paper records: dicts with a title and at least one paper identifier or a band."""
    return [
        record
        for record in find_dicts(result)
        if record.get("title") and (to_paper_keys(record) or "band" in record)
    ]


QUOTE_FIELDS = ("quote", "screen_quote", "level_quote")


def find_quotes(result: Json) -> list[str]:
    """Every verbatim quote the result stores: claim quotes, screening quotes, level quotes."""
    return [
        str(record[field])
        for record in find_dicts(result)
        for field in QUOTE_FIELDS
        if isinstance(record.get(field), str) and record[field]
    ]


def find_openings(result: Json) -> list[dict[str, Json]]:
    return [
        r
        for r in find_dicts(result)
        if re.fullmatch(r"O\d+", str(r.get("id") or "")) and "assumption" in r
    ]


def find_assumption_statuses(result: Json) -> list[dict[str, Json]]:
    return [
        r for r in find_dicts(result) if "assumption" in r and "status" in r and "relied_on_by" in r
    ]


def is_kept(record: dict[str, Json]) -> bool:
    """Kept means placed in a band; screening-log entries carry no band and are only seen."""
    return str(record.get("band") or "").lower() in KEPT_BANDS


# ---------------------------------------------------------------------------------- source text


def read_source_corpus(scratch: Path) -> str:
    """Every abstract and full text the run fetched, normalized into one searchable string."""
    texts: list[str] = []
    for path in sorted((scratch / "lit" / "fulltext").glob("*.txt")):
        texts.append(path.read_text(errors="replace"))
    for path in sorted((scratch / "lit" / "cache").glob("*")):
        texts.extend(read_cached_texts(path))
    for path in sorted(scratch.glob("**/*.jsonl")):
        for line in path.read_text(errors="replace").splitlines():
            texts.extend(read_abstracts(line))
    return " " + to_normal_text(" ".join(texts)) + " "


def read_cached_texts(path: Path) -> list[str]:
    body = path.read_bytes().decode("utf-8", "replace")
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        return [re.sub(r"<[^>]+>", " ", body)]
    texts: list[str] = []
    for record in find_dicts(parsed):
        if isinstance(record.get("abstract_inverted_index"), dict):
            texts.append(to_abstract(record["abstract_inverted_index"]))
        for field in ("abstract", "title", "display_name"):
            if isinstance(record.get(field), str):
                texts.append(record[field])
    return texts


def read_abstracts(line: str) -> list[str]:
    try:
        record = json.loads(line)
    except json.JSONDecodeError:
        return []
    if not isinstance(record, dict):
        return []
    return [str(record[f]) for f in ("abstract", "title") if record.get(f)]


def to_abstract(inverted_index: dict[str, list[int]]) -> str:
    words = {position: word for word, positions in inverted_index.items() for position in positions}
    return " ".join(words[i] for i in sorted(words))


def is_quote_in_corpus(quote: str, corpus: str) -> bool:
    """True when every fragment of the quote (split at ellipses) appears in the corpus."""
    fragments = [to_normal_text(f) for f in re.split(r"\.\.\.|…|\[\.\.\.\]", quote)]
    fragments = [f for f in fragments if len(f.split()) >= 2]
    return bool(fragments) and all(f" {f} " in corpus for f in fragments)


# -------------------------------------------------------------------------------------- metrics


def calculate_recall(result: Json, gold: dict[str, Json]) -> dict[str, Json]:
    papers = find_papers(result)
    kept = [p for p in papers if is_kept(p)]
    rows: list[dict[str, Json]] = []
    for gold_paper in gold["papers"]:
        rows.append(
            {
                "title": gold_paper["title"],
                "roles": gold_paper["roles"],
                "kept": any(is_same_paper(p, gold_paper) for p in kept),
                "seen": any(is_same_paper(p, gold_paper) for p in papers),
            }
        )
    roles = sorted({role for g in gold["papers"] for role in g["roles"]})
    by_role = {
        role: calculate_share([r["kept"] for r in rows if role in r["roles"]]) for role in roles
    }
    return {
        "recall_kept": calculate_share([r["kept"] for r in rows]),
        "recall_seen": calculate_share([r["seen"] for r in rows]),
        "recall_by_role": by_role,
        "missed": [r["title"] for r in rows if not r["kept"]],
        "papers_kept": len(kept),
        "papers_seen": len(papers),
    }


def read_cache_sightings(cache_dir: Path) -> tuple[set[str], set[str]]:
    """OpenAlex ids the run fetched as works, and ids it saw only in reference lists."""
    fetched: set[str] = set()
    referenced: set[str] = set()
    paths = sorted(cache_dir.iterdir()) if cache_dir.is_dir() else []
    for path in paths:
        try:
            cached = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for node in find_dicts(cached):
            work_id = str(node.get("id") or "").rsplit("/", 1)[-1]
            if work_id.startswith("W") and node.get("display_name"):
                fetched.add(work_id)
            for reference in node.get("referenced_works") or []:
                referenced.add(str(reference).rsplit("/", 1)[-1])
    return fetched, referenced


def calculate_miss_causes(result: Json, gold: dict[str, Json], cache_dir: Path) -> dict[str, Json]:
    """Why each missed gold paper was missed: excluded at screening, fetched but never screened,
    seen only in the reference lists of fetched papers, or never seen."""
    papers = find_papers(result)
    fetched, referenced = read_cache_sightings(cache_dir)
    causes: dict[str, Json] = {}
    for gold_paper in gold["papers"]:
        if any(is_same_paper(p, gold_paper) and is_kept(p) for p in papers):
            continue
        gold_id = str(gold_paper.get("id") or "")
        if any(is_same_paper(p, gold_paper) for p in papers):
            cause = "excluded at screening"
        elif gold_id in fetched:
            cause = "fetched, not screened"
        elif gold_id in referenced:
            cause = "only in reference lists"
        else:
            cause = "never seen"
        causes[gold_paper["title"]] = cause
    return {"miss_causes": causes}


def calculate_evidence_accuracy(result: Json, corpus: str) -> dict[str, Json]:
    quotes = [q for q in find_quotes(result) if len(q.split()) >= MIN_QUOTE_WORDS]
    found = [is_quote_in_corpus(q, corpus) for q in quotes]
    return {
        "quotes_checked": len(quotes),
        "evidence_accuracy": calculate_share(found),
        "unverified_quotes": [q[:120] for q, ok in zip(quotes, found, strict=True) if not ok][:10],
    }


def find_cited_gold(
    node: Json, papers_by_local_id: dict[str, dict[str, Json]], gold: list[dict[str, Json]]
) -> list[str]:
    """Gold titles an opening cites, through local paper ids (P12) or inline identifiers."""
    text = json.dumps(node)
    cited = [
        papers_by_local_id[i] for i in re.findall(r"\bP\d+\b", text) if i in papers_by_local_id
    ]
    cited += [r for r in find_dicts(node) if to_paper_keys(r)]
    return [g["title"] for g in gold if any(is_same_paper(c, g) for c in cited)]


def calculate_gap_validity(result: Json, gold: dict[str, Json]) -> dict[str, Json]:
    papers_by_local_id = {
        str(p["id"]): p
        for p in find_papers(result)
        if re.fullmatch(r"P\d+", str(p.get("id") or ""))
    }
    status_by_assumption = {str(s["assumption"]): s for s in find_assumption_statuses(result)}
    review_rows: list[dict[str, Json]] = []
    for opening in find_openings(result):
        assumption = str(opening.get("assumption"))
        closers = [
            g
            for g in gold["papers"]
            if "closes_opening" in g["roles"] and assumption in g["assumptions"]
        ]
        # A closer is acknowledged in the opening itself or in its assumption's broken_by list.
        context = [opening, (status_by_assumption.get(assumption) or {}).get("broken_by")]
        cited = find_cited_gold(context, papers_by_local_id, closers)
        review_rows.append(
            {
                "opening": opening.get("id"),
                "assumption": assumption,
                "statement": str(opening.get("statement") or "")[:200],
                "gold_closers": [g["title"] for g in closers],
                "closers_cited": cited,
                "auto_valid": len(cited) == len(closers),
            }
        )
    statuses = find_assumption_statuses(result)
    status_rows = [
        {
            "assumption": s["assumption"],
            "status": s["status"],
            "should_be_broken": any(
                "closes_opening" in g["roles"] and s["assumption"] in g["assumptions"]
                for g in gold["papers"]
            ),
        }
        for s in statuses
    ]
    status_right = [
        (str(r["status"]).lower() in BROKEN_STATUSES) == r["should_be_broken"] for r in status_rows
    ]
    return {
        "openings": len(review_rows),
        "gap_validity": calculate_share([r["auto_valid"] for r in review_rows]),
        "assumption_status_accuracy": calculate_share(status_right),
        "review_rows": review_rows,
    }


def calculate_cost(run_dir: Path) -> dict[str, Json]:
    harness = read_json(run_dir / "harness.json") or {}
    usage = harness.get("usage") or {}
    scratch = run_dir / "scratch" / "lit"
    ledger = read_ledger_lines(run_dir)
    return {
        "usd": harness.get("total_cost_usd"),
        "turns": harness.get("num_turns"),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_input_tokens"),
        "cache_write_tokens": usage.get("cache_creation_input_tokens"),
        "wall_s": (read_json(run_dir / "meta.json") or {}).get("wall_s"),
        "network_requests": len(list((scratch / "cache").glob("*")))
        if (scratch / "cache").exists()
        else 0,
        "ledger_entries": len(ledger),
        "ledger_gaps": sum(1 for line in ledger if '"gap"' in line),
    }


def calculate_feature_coverage(result: Json, ledger_lines: list[str]) -> dict[str, Json]:
    """Counts for the v2.1 records; zero for versions that do not emit them."""
    records = list(find_dicts(result))
    relations = [r for r in records if {"from", "to", "type"} <= r.keys()]
    return {
        "relations": len(relations),
        "relations_with_evidence": sum(
            1 for r in relations if r.get("claims") or r.get("evidence")
        ),
        "watch_queries": sum(1 for r in records if re.fullmatch(r"WQ\d+", str(r.get("id") or ""))),
        "papers_with_cite_roles": sum(1 for r in records if r.get("cite_roles")),
        "claims_with_basis": sum(1 for r in records if r.get("basis") and r.get("quote")),
        "reading_notes": sum(1 for r in records if "failure_conditions" in r),
        "contradiction_queries": sum(
            1 for line in ledger_lines if '"kind": "contradiction"' in line
        ),
    }


def read_ledger_lines(run_dir: Path) -> list[str]:
    path = run_dir / "scratch" / "lit" / "ledger.jsonl"
    return path.read_text().splitlines() if path.exists() else []


def calculate_share(flags: list[bool]) -> float | None:
    return round(sum(flags) / len(flags), 3) if flags else None


def read_json(path: Path) -> Json:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return None


def to_must_screen(result: Json) -> list[Json]:
    must_screen = (result.get("payload") or {}).get("must_screen")
    return must_screen if isinstance(must_screen, list) else []


def build_case_score(run_dir: Path, gold: dict[str, Json]) -> dict[str, Json]:
    result = read_json(run_dir / "out" / "result.json")
    if result is None:
        return {
            "case": gold["case"],
            "error": "no valid result.json",
            "cost": calculate_cost(run_dir),
        }
    corpus = read_source_corpus(run_dir / "scratch")
    score: dict[str, Json] = {
        "case": gold["case"],
        "outcome": result.get("outcome"),
        "summary_says_thin": bool(re.search(r"\bthin\b", str(result.get("summary") or "").lower())),
        **calculate_recall(result, gold),
        **calculate_evidence_accuracy(result, corpus),
        **calculate_gap_validity(result, gold),
        **calculate_miss_causes(result, gold, run_dir / "scratch" / "lit" / "cache"),
        "must_screen": len(to_must_screen(result)),
        "features": calculate_feature_coverage(result, read_ledger_lines(run_dir)),
        "cost": calculate_cost(run_dir),
    }
    if gold.get("expect_thin"):
        score["thin_handled"] = score["outcome"] == "partial" and score["summary_says_thin"]
    return score


# ---------------------------------------------------------------------------------------- report


def build_table(scores_by_label: dict[str, list[dict[str, Json]]]) -> str:
    columns = [
        ("recall_kept", "recall"),
        ("recall_seen", "seen"),
        ("evidence_accuracy", "evidence"),
        ("gap_validity", "gaps"),
        ("assumption_status_accuracy", "assump."),
    ]
    header = (
        "| label | case | outcome | "
        + " | ".join(c[1] for c in columns)
        + " | target | renamed | contradicts | USD | out tok | net req | wall min |"
    )
    lines = [header, "|" + " --- |" * (header.count("|") - 1)]
    for label, scores in scores_by_label.items():
        for score in scores:
            by_role = score.get("recall_by_role") or {}
            cost = score.get("cost") or {}
            wall = cost.get("wall_s")
            cells = [label, score["case"], str(score.get("outcome") or score.get("error"))]
            cells += [to_cell(score.get(key)) for key, _ in columns]
            cells += [to_cell(by_role.get(role)) for role in ("target", "renamed", "contradicts")]
            cells += [
                to_cell(cost.get("usd")),
                to_cell(cost.get("output_tokens")),
                to_cell(cost.get("network_requests")),
            ]
            cells.append(to_cell(round(wall / 60, 1) if isinstance(wall, (int, float)) else None))
            lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def to_cell(value: Json) -> str:
    return "–" if value is None else str(value)


def save_review_sheet(path: Path, scores_by_label: dict[str, list[dict[str, Json]]]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "label",
                "case",
                "opening",
                "assumption",
                "statement",
                "gold_closers",
                "closers_cited",
                "auto_valid",
                "human_valid",
                "note",
            ]
        )
        for label, scores in scores_by_label.items():
            for score in scores:
                for row in score.get("review_rows") or []:
                    writer.writerow(
                        [
                            label,
                            score["case"],
                            row["opening"],
                            row["assumption"],
                            row["statement"],
                            "; ".join(row["gold_closers"]),
                            "; ".join(row["closers_cited"]),
                            row["auto_valid"],
                            "",
                            "",
                        ]
                    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", action="append", required=True)
    parser.add_argument("--review-sheet", type=Path)
    parser.add_argument("--json", type=Path, help="write every score as JSON here")
    args = parser.parse_args()
    scores_by_label: dict[str, list[dict[str, Json]]] = {}
    for label in args.label:
        scores_by_label[label] = [
            build_case_score(
                run_dir, json.loads((CASES_DIR / run_dir.name / "gold.json").read_text())
            )
            for run_dir in sorted((RUNS_DIR / label).iterdir())
            if (CASES_DIR / run_dir.name / "gold.json").exists()
        ]
    print(build_table(scores_by_label))
    for label, scores in scores_by_label.items():
        for case_score in scores:
            for title, cause in (case_score.get("miss_causes") or {}).items():
                print(f"- {label} {case_score['case']}: missed {title[:70]!r}: {cause}")
    if args.review_sheet:
        save_review_sheet(args.review_sheet, scores_by_label)
    if args.json:
        args.json.write_text(json.dumps(scores_by_label, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
