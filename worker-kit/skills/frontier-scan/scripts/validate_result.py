"""Check a frontier-scan result.json against references/records.md. Standard library only.

Checks the payload's top-level record lists (never nested under another key), id prefixes and
uniqueness, enums, that every reference between records resolves, and that every must-screen paper
has a Paper record with a band and a reason (no silent drops).
Each opening lists the papers its assumption's status says partly break it. With --scratch, every
candidate in <scratch>/lit/must_screen.json (the pool lit.py computed) must have a Paper record.
Usage: python validate_result.py <result.json> [--scratch <ARF_SCRATCH>]
Prints one JSON line per error. Exit codes: 0 valid, 1 invalid, 2 malformed input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, TypeGuard, cast

Json = dict[str, Any]
OUTCOMES = {"complete", "partial", "blocked"}
REQUIRED_LISTS = {
    "review_questions": "Q",
    "papers": "P",
    "claims": "C",
    "key_groups": "K",
    "method_families": "F",
    "result_rows": "R",
    "assumption_status": None,
    "openings": "O",
    "gaps": "G",
}
REQUIRED_OTHER = ("screening_log", "must_screen", "query_ledger", "data_cutoff", "funnel")
PAPER_ID_KEYS = ("id", "openalex_id", "arxiv_id", "doi")
BANDS = {"recent", "foundation", "credible_preprint", "concurrent", "overlap", "excluded"}
KEPT_BANDS = BANDS - {"excluded"}
RECENT_VENUE_CLASSES = {"astar", "a", "top_journal", "extra_approved"}


def to_list(value: Any) -> list[Any]:
    """`value or []`, typed as a JSON list."""
    return cast(list[Any], value or [])


def to_object(value: Any) -> Json:
    """`value or {}`, typed as a JSON object."""
    return cast(Json, value or {})


def is_json_object(value: Any) -> TypeGuard[Json]:
    return isinstance(value, dict)


def build_shape_errors(payload: Json) -> list[str]:
    errors = [
        f"payload.{key} must be a list at the top level of payload"
        for key in REQUIRED_LISTS
        if not isinstance(payload.get(key), list)
    ]
    errors += [f"payload.{key} is missing" for key in REQUIRED_OTHER if key not in payload]
    if "records" in payload:
        errors.append("payload.records: put each record list directly under payload")
    return errors


def build_id_errors(payload: Json) -> list[str]:
    errors: list[str] = []
    for key, prefix in REQUIRED_LISTS.items():
        if prefix is None or not isinstance(payload.get(key), list):
            continue
        ids = [str(r.get("id")) for r in payload[key] if is_json_object(r)]
        if len(set(ids)) < len(ids):
            errors.append(f"{key}: ids are not unique")
        bad = [i for i in ids if not re.fullmatch(rf"{prefix}\d+", i)]
        if bad:
            errors.append(f"{key}: ids must look like {prefix}1, got {bad[:3]}")
    return errors


def build_paper_errors(papers: list[Json]) -> list[str]:
    errors: list[str] = []
    for paper in papers:
        name = paper.get("id")
        if not any(paper.get(k) for k in ("openalex_id", "doi", "arxiv_id")):
            errors.append(f"paper {name} has no openalex_id, doi or arxiv_id")
        if paper.get("band") not in BANDS:
            errors.append(f"paper {name} band {paper.get('band')!r} is not in the enum")
        if paper.get("band") == "recent" and paper.get("venue_class") not in RECENT_VENUE_CLASSES:
            errors.append(f"paper {name} is recent but venue_class is {paper.get('venue_class')!r}")
        if not str(paper.get("band_reason") or "").strip():
            errors.append(f"paper {name} has no band_reason")
    return errors


def build_must_screen_errors(must_screen: Any, papers: list[Json]) -> list[str]:
    """Every must-screen id names a Paper record, so no important paper is dropped silently."""
    if not isinstance(must_screen, list):
        return ["payload.must_screen must be a list of paper ids"]
    known = {str(p.get(k)).lower() for p in papers for k in PAPER_ID_KEYS if p.get(k)}
    missing = [str(i) for i in cast(list[Any], must_screen) if str(i).lower() not in known]
    if not missing:
        return []
    return [f"must_screen ids without a Paper record (screen them or exclude them): {missing[:10]}"]


def build_claim_errors(claims: list[Json], paper_ids: set[str]) -> list[str]:
    errors: list[str] = []
    for claim in claims:
        name = claim.get("id")
        if str(claim.get("paper")) not in paper_ids:
            errors.append(f"claim {name} cites paper {claim.get('paper')!r} not in papers")
        if not str(claim.get("quote") or "").strip():
            errors.append(f"claim {name} has no quote")
    return errors


def to_paper_keys(paper: Json) -> set[str]:
    keys = {str(paper.get(k)).lower() for k in PAPER_ID_KEYS[1:] if paper.get(k)}
    title = re.sub(r"[^a-z0-9]+", " ", str(paper.get("title") or "").lower()).strip()
    return keys | ({"title:" + title} if title else set())


def build_pool_errors(pool: list[Json], papers: list[Json]) -> list[str]:
    """Every pool candidate (computed by lit.py from what the scan saw) has a Paper record."""
    known: set[str] = set()
    for paper in papers:
        known |= to_paper_keys(paper)
    missing = [c for c in pool if not c.get("auto_excluded") and not to_paper_keys(c) & known]
    if not missing:
        return []
    names = [
        f"{c.get('openalex_id') or c.get('arxiv_id')} {str(c.get('title'))[:50]}" for c in missing
    ]
    return [f"{len(missing)} pool papers have no Paper record (screen them): {names[:8]}"]


def find_paper_refs(node: Any) -> set[str]:
    return set(re.findall(r"\bP\d+\b", json.dumps(node)))


def build_opening_errors(openings: list[Json], statuses: list[Json]) -> list[str]:
    """An opening on an assumption names every paper its AssumptionStatus says partly breaks it."""
    broken_by = {str(s.get("assumption")): find_paper_refs(s.get("broken_by")) for s in statuses}
    errors: list[str] = []
    for opening in openings:
        expected = broken_by.get(str(opening.get("assumption")), set())
        missing = sorted(expected - find_paper_refs(opening.get("nearest_attempts")))
        if missing:
            errors.append(
                f"opening {opening.get('id')} omits papers that partly break "
                f"{opening.get('assumption')}: {missing}"
            )
    return errors


def read_pool(scratch: str | None) -> list[Json] | None:
    if scratch is None:
        return None
    path = Path(scratch) / "lit" / "must_screen.json"
    if not path.is_file():
        return []
    return [c for c in to_list(json.loads(path.read_text()).get("candidates")) if is_json_object(c)]


def build_result_errors(result: Json, pool: list[Json] | None = None) -> list[tuple[str, str]]:
    """(location, message) pairs for every broken rule."""
    if result.get("outcome") not in OUTCOMES:
        return [("outcome", f"must be one of {sorted(OUTCOMES)}")]
    if result["outcome"] == "blocked":
        reason = result.get("blocked_reason")
        return [] if isinstance(reason, str) and reason.strip() else [("blocked_reason", "empty")]
    payload = to_object(result.get("payload"))
    shape = build_shape_errors(payload)
    if shape:
        return [("payload", e) for e in shape]
    paper_ids = {str(p.get("id")) for p in payload["papers"]}
    errors = [("ids", e) for e in build_id_errors(payload)]
    errors += [("papers", e) for e in build_paper_errors(payload["papers"])]
    errors += [("claims", e) for e in build_claim_errors(payload["claims"], paper_ids)]
    errors += [
        ("must_screen", e)
        for e in build_must_screen_errors(payload["must_screen"], payload["papers"])
    ]
    errors += [
        ("openings", e)
        for e in build_opening_errors(payload["openings"], payload["assumption_status"])
    ]
    if pool is not None:
        errors += [("must_screen", e) for e in build_pool_errors(pool, payload["papers"])]
    kept = [p for p in payload["papers"] if p.get("band") in KEPT_BANDS]
    if result["outcome"] == "complete" and not kept:
        errors.append(("papers", "a complete scan keeps at least one paper"))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("result")
    parser.add_argument("--scratch", help="the task's ARF_SCRATCH, to check the must-screen pool")
    args = parser.parse_args(argv)
    try:
        with open(args.result) as handle:
            result = json.load(handle)
        pool = read_pool(args.scratch)
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read input: {err}"}))
        return 2
    if not is_json_object(result):
        print(json.dumps({"error": "result.json is not a JSON object"}))
        return 2
    errors = build_result_errors(result, pool)
    for location, message in errors:
        print(json.dumps({"at": location, "error": message}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
