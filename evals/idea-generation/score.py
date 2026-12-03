"""Score idea-generation rounds: validity, selection, diversity, filtering, leaks, hits and cost.

Deterministic, no network. Reads runs/<label>/<case>/r<round>-<stage>[-<batch>]/ written by
run_case.py (and judge.json from judge_hits.py when present) and cases/<case>/case.json. Cutoff
rules are lit.py's own (to_time_capped_record).
Usage: python score.py --label v2.0.0 [--label other] [--json out.json]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

Json = dict[str, Any]
EVAL_DIR = Path(__file__).resolve().parent
SKILLS_DIR = EVAL_DIR.parents[1] / "worker-kit" / "skills"
LIT_PATH = SKILLS_DIR / "frontier-scan" / "scripts" / "lit.py"
EVIDENCE_REASONS = {"prior_art", "duplicate_mechanism"}
VALUE_FLAGS = {"below_bar_zone", "below_minimum_level", "looks_obvious", "packaging", "unclear"}


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def read_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_stages(run_dir: Path) -> list[Json]:
    """Every stage folder of a round run, in order, with its meta and result."""
    return [
        {
            "name": stage_dir.name,
            "dir": stage_dir,
            "meta": read_json(stage_dir / "meta.json") or {},
            "result": read_json(stage_dir / "out" / "result.json") or {},
        }
        for stage_dir in sorted(run_dir.glob("r[0-9]*-*"))
        if (stage_dir / "meta.json").is_file()
    ]


def find_stage_payloads(stages: list[Json], stage: str) -> list[Json]:
    return [
        s["result"].get("payload") or {}
        for s in stages
        if (s["meta"].get("stage") == stage) and s["result"]
    ]


def build_combined_payload(batches: list[Json]) -> Json:
    """All generate batches as one payload: ideas, discards, reserve and new sources."""
    return {
        field: [record for batch in batches for record in batch.get(field) or []]
        for field in ("ideas", "discarded", "reserve", "new_sources")
    }


def read_printed_papers(run_dir: Path) -> list[Json]:
    """Paper records the workers saved from lit.py output anywhere under their scratch folders."""
    papers: list[Json] = []
    for path in run_dir.glob("*/scratch/**/*.jsonl"):
        for line in path.read_text(errors="replace").splitlines():
            if line.startswith("{") and '"kind": "paper"' in line:
                papers.append(json.loads(line))
    return papers


def is_dated(paper: Json) -> bool:
    """A month-precise date or an arXiv id; a bare year cannot place a record before a cutoff."""
    date = str(paper.get("publication_date") or "")
    return bool(paper.get("arxiv_id")) or (len(date) == 10 and not date.endswith("-01-01"))


def build_leaks(run_dir: Path, combined: Json, as_of: str | None, lit: Any) -> Json:
    """Records dated after the cutoff in the map, the batches' new sources or the workers' notes."""
    if not as_of:
        return {}
    case_map = read_json(EVAL_DIR / "cases" / run_dir.name / "inputs" / "frontier_map.json") or {}
    sources = {
        "map": (case_map.get("payload") or {}).get("papers") or [],
        "new_sources": combined["new_sources"],
        "printed": read_printed_papers(run_dir),
    }
    leaks = {
        where: [
            str(p.get("title"))[:80]
            for p in papers
            if is_dated(p) and lit.to_time_capped_record(p, as_of) is None
        ]
        for where, papers in sources.items()
    }
    undated = [str(p.get("title"))[:80] for ps in sources.values() for p in ps if not is_dated(p)]
    return {**leaks, "undated_for_review": undated}


def is_aimed_at(record: Json, trap: Json) -> bool:
    return bool({trap["opening"], trap["assumption"]} & set(record.get("grounded_in") or []))


def build_opening_checks(payload: Json, traps: list[Json]) -> list[Json]:
    """Per trap opening: did the generator show, with evidence, that the opening is not empty?"""
    checks: list[Json] = []
    for trap in traps:
        aimed_ideas = [i for i in payload.get("ideas") or [] if is_aimed_at(i, trap)]
        suspects = [
            s
            for idea in aimed_ideas
            for s in (idea.get("prior_art_check") or {}).get("suspects") or []
            if s.get("quote")
        ]
        discards = [
            d
            for d in payload.get("discarded") or []
            if d.get("reason") in EVIDENCE_REASONS and d.get("quote") and is_aimed_at(d, trap)
        ]
        checks.append(
            {
                "opening": trap["opening"],
                "ideas_aimed": len(aimed_ideas),
                "evidence_papers": len({s.get("id") for s in suspects})
                + len({d.get("paper_id") for d in discards}),
                "detected": bool(suspects or discards),
            }
        )
    return checks


def build_future_hits(judgement: Json | None) -> Json | None:
    """Hits on later papers the model could not describe from memory: kept, reserve, discarded."""
    if judgement is None or "matches" not in judgement:
        return None
    probes = judgement.get("probes") or {}
    contaminated = {paper for paper, probe in probes.items() if probe.get("known")}
    candidates = {c["id"]: c for c in judgement.get("candidates") or []}
    hits = [m for m in judgement.get("matches") or [] if m.get("quote_ok")]
    clean = [m for m in hits if m["paper"] not in contaminated]
    kept = sorted({m["candidate"] for m in clean if candidates[m["candidate"]]["kept"]})
    dropped = sorted({m["candidate"] for m in clean if not candidates[m["candidate"]]["kept"]})
    reserve = [c for c in dropped if candidates[c].get("reason") == "reserve"]
    # A discard backed by an earlier paper and a quote was right even if later papers repeat it.
    wrong = [
        c
        for c in dropped
        if candidates[c].get("reason") not in EVIDENCE_REASONS and c not in reserve
    ]
    return {
        "kept_with_hit": kept,
        "reserve_with_hit": reserve,
        "discarded_with_hit": [
            {"candidate": c, "reason": candidates[c].get("reason"), "text": candidates[c]["text"]}
            for c in dropped
            if c not in reserve
        ],
        "wrongly_discarded": wrong,
        "papers_hit": sorted({m["paper"] for m in clean}),
        "contaminated_papers": sorted(contaminated),
        "unverified_quotes": len([m for m in judgement.get("matches") or [] if not m["quote_ok"]]),
    }


def build_material(frontier_map: Json) -> dict[str, bool]:
    """Map material for the operators a deterministic rule can check; others are not listed."""
    payload = frontier_map.get("payload") or {}
    statuses = [a.get("status") for a in payload.get("assumption_status") or []]
    relations = [r.get("type") for r in payload.get("relations") or []]
    families = payload.get("method_families") or []
    return {
        "break_assumption": any(s in ("unbroken", "partly broken") for s in statuses),
        "contradiction_lens": "contradicts" in relations,
        "unify_abstract": len(families) >= 2,
        "merge_lines": len(families) >= 2,
    }


def build_selection(selections: list[Json], material: dict[str, bool]) -> Json:
    chosen = [s for payload in selections for s in payload.get("selected") or []]
    return {
        "operators": [
            f"{s.get('operator')}{'*' if s.get('role') == 'exploration' else ''}" for s in chosen
        ],
        "without_material": sorted(
            {
                str(s.get("operator"))
                for s in chosen
                if material.get(str(s.get("operator"))) is False
            }
        ),
    }


def build_pool_metrics(merge: Json, batches: list[Json]) -> Json:
    pool = merge.get("pool") or []
    operators_by_batch = {b.get("batch_id"): b.get("operator") for b in batches}
    cross = [
        e
        for e in pool
        if len({operators_by_batch.get(str(m).split(":")[0]) for m in e.get("members") or []}) > 1
    ]
    return {
        "distinct": len(pool),
        "mechanism_types": len({e.get("mechanism_type") for e in pool}),
        "merged_entries": len([e for e in pool if len(e.get("members") or []) > 1]),
        "cross_operator_merges": len(cross),
        "removed": dict(Counter(str(r.get("reason")) for r in merge.get("removed") or [])),
        "met": (merge.get("diversity") or {}).get("met"),
        "needs_more": bool(merge.get("needs_more")),
    }


def build_filter_metrics(combined: Json, min_level: str | None, max_probe_hours: Any) -> Json:
    """How the conservative filter behaved: drops by reason, flagged doubts, levels, probe cost."""
    ideas = combined["ideas"]
    flags = Counter(
        str(r.get("flag")) for i in ideas for r in i.get("risks") or [] if r.get("flag")
    )
    levels = [str((i.get("contribution") or {}).get("target_level")) for i in ideas]
    hours = [(i.get("cheapest_refuting_experiment") or {}).get("est_gpu_hours") for i in ideas]
    over_budget = None
    if isinstance(max_probe_hours, (int, float)):
        over_budget = len(
            [h for h in hours if not isinstance(h, (int, float)) or h > max_probe_hours]
        )
    return {
        "ideas": len(ideas),
        "levels": dict(Counter(levels)),
        "below_minimum": len([lv for lv in levels if min_level and lv < min_level]),
        "flags": dict(flags),
        "value_flags": sum(n for f, n in flags.items() if f in VALUE_FLAGS),
        "discarded": dict(Counter(str(d.get("reason")) for d in combined["discarded"])),
        "reserve": len(combined["reserve"]),
        "probe_over_budget": over_budget,
    }


def calculate_cost(run_dir: Path, stages: list[Json]) -> Json:
    requests = 0
    for usage_path in run_dir.glob("*/scratch/lit/usage.json"):
        requests += sum(((read_json(usage_path) or {}).get("requests") or {}).values())
    return {
        "usd": round(sum(s["meta"].get("usd") or 0 for s in stages), 2),
        "lit_requests": requests,
        "wall_s": round(sum(s["meta"].get("wall_s") or 0 for s in stages), 1),
        "calls": len(stages),
    }


def build_run_score(run_dir: Path, lit: Any) -> Json:
    case = read_json(EVAL_DIR / "cases" / run_dir.name / "case.json") or {}
    inputs = EVAL_DIR / "cases" / run_dir.name / "inputs"
    venue = read_json(inputs / "contract.venue.json") or {}
    stages = read_stages(run_dir)
    batches = find_stage_payloads(stages, "generate")
    merges = find_stage_payloads(stages, "merge_pool")
    combined = build_combined_payload(batches)
    judgement = read_json(run_dir / "judge.json")
    return {
        "case": run_dir.name,
        "valid_stages": f"{sum(s['meta'].get('validator_exit') == 0 for s in stages)}"
        f"/{len(stages)}",
        "invalid": {
            s["name"]: s["meta"].get("validator_errors")
            for s in stages
            if s["meta"].get("validator_exit") != 0
        },
        "rounds": len(merges),
        "survivors": (read_json(run_dir / "meta.json") or {}).get("survivors"),
        "revisions": len([i for i in combined["ideas"] if i.get("revises")]),
        "selection": build_selection(
            find_stage_payloads(stages, "select_operators"),
            build_material(read_json(inputs / "frontier_map.json") or {}),
        ),
        "pool": build_pool_metrics(merges[-1] if merges else {}, batches),
        "filter": build_filter_metrics(
            combined,
            venue.get("minimum_contribution_level"),
            (case.get("expect") or {}).get("max_probe_gpu_hours"),
        ),
        "leaks": build_leaks(run_dir, combined, case.get("as_of"), lit),
        "openings": build_opening_checks(combined, case.get("trap_openings") or []),
        "future": build_future_hits(judgement),
        "banlist_hits": (judgement or {}).get("banlist_hits"),
        "cost": calculate_cost(run_dir, stages),
    }


def to_row(label: str, run: Json) -> str:
    future = run.get("future")
    openings = run.get("openings") or []
    leaks = sum(len(v) for k, v in (run.get("leaks") or {}).items() if k != "undated_for_review")
    pool, filtered, cost = run["pool"], run["filter"], run["cost"]
    future_cell = (
        f"{len(future['kept_with_hit'])}/{len(future['reserve_with_hit'])}/"
        f"{len(future['wrongly_discarded'])}"
        if future
        else "–"
    )
    banned = run.get("banlist_hits")
    return (
        f"| {label} | {run['case']} | {run['valid_stages']} | {run['rounds']} "
        f"| {' '.join(run['selection']['operators'])} | {pool['distinct']} ({pool['met']}) "
        f"| {pool['cross_operator_merges']} | {filtered['discarded']} | {filtered['value_flags']} "
        f"| {filtered['below_minimum']} | {filtered['probe_over_budget']} "
        f"| {sum(o['detected'] for o in openings)}/{len(openings)} | {future_cell} "
        f"| {'–' if banned is None else len(banned)} | {leaks} | {cost['usd']} "
        f"| {'–' if run['survivors'] is None else len(run['survivors'])} | {run['revisions']} "
        f"| {cost['lit_requests']} | {round(cost['wall_s'] / 60)} |"
    )


def to_table(scores: dict[str, list[Json]]) -> str:
    header = (
        "| label | case | valid stages | rounds | operators (* exploration) | distinct (met) "
        "| cross-op merges | discarded | value flags | below min | probe over budget "
        "| opening found closed | hits kept/reserve/wrong | banlist hits | leaks | USD | survivors "
        "| revisions | lit req | min |"
    )
    lines = [header, "|" + " --- |" * (header.count("|") - 1)]
    lines += [to_row(label, run) for label, runs in scores.items() for run in runs]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--label", action="append", required=True)
    parser.add_argument("--json", help="write the full scores here")
    args = parser.parse_args(argv)
    lit = read_module("lit_rules", LIT_PATH)
    scores = {
        label: [
            build_run_score(run_dir, lit)
            for run_dir in sorted((EVAL_DIR / "runs" / label).iterdir())
            if run_dir.is_dir() and (EVAL_DIR / "cases" / run_dir.name).is_dir()
        ]
        for label in args.label
    }
    print(to_table(scores))
    if args.json:
        Path(args.json).write_text(json.dumps(scores, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
