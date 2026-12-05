"""Check a refutation-scan result.json against references/verdicts.md and records.md.

Standard library only. With --scratch, every quote must also appear in the texts lit.py fetched.
Usage: python validate_result.py <result.json> [--bundle idea.json] [--scratch DIR]
       [--min-screened 40] [--min-fulltext 3]
Prints one JSON line per error. Exit codes: 0 valid, 1 invalid, 2 malformed input.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from collections.abc import Iterator
from typing import Any, TypeGuard, cast

VERDICTS = {"REFUTED", "DELTA_THIN", "DELTA_HOLDS", "INSUFFICIENT_SEARCH"}
LEVELS = ("L0", "L1", "L2", "L3", "L4", "L5")
COMPONENT_KINDS = {
    "problem",
    "mechanism",
    "claimed_effect",
    "evaluation",
    "dropped_assumption",
    "source_mapping",
}
LABELS = {
    "same",
    "subsumes",
    "same_mechanism_other_setting",
    "related",
    "contradicts_effect",
    "no_evidence",
}
COVERING_LABELS = {"same", "subsumes"}
OBSERVATION_VERDICTS = {
    "already_explained",
    "other_explanations_more_likely",
    "missing_piece",
    "neutral",
    "disproved",
}
OUTCOMES = {"complete", "partial", "blocked"}
IDENTIFIER_FIELDS = ("openalex_id", "doi", "arxiv_id")
MIN_COMPONENTS, MAX_COMPONENTS = 3, 5
MIN_QUERIES_PER_COMPONENT = 3
MIN_WATCH_QUERIES, MAX_WATCH_QUERIES = 2, 4
MIN_QUOTE_WORDS = 4


def is_json_object(value: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def is_json_array(value: Any) -> TypeGuard[list[Any]]:
    return isinstance(value, list)


def to_json_object(value: Any) -> dict[str, Any]:
    """value unchanged, or an empty object when it is falsy."""
    return value or {}


def to_json_array(value: Any) -> list[Any]:
    """value unchanged, or an empty list when it is falsy."""
    return value or []


def is_filled(value: Any) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def to_level_rank(level: Any) -> int:
    return LEVELS.index(level) if level in LEVELS else -1


def to_normal_text(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", ascii_text.lower())).strip()


def find_dicts(node: Any) -> Iterator[dict[str, Any]]:
    if is_json_object(node):
        yield node
        for child in node.values():
            yield from find_dicts(child)
    elif is_json_array(node):
        for child in node:
            yield from find_dicts(child)


# ----------------------------------------------------------------------------------- source text


def read_source_corpus(scratch: str) -> str:
    """Abstracts and full texts fetched by lit.py under scratch, normalized into one string."""
    texts: list[str] = []
    for root, _dirs, files in os.walk(scratch):
        for name in files:
            texts.extend(read_texts_from_file(os.path.join(root, name)))
    return " " + to_normal_text(" ".join(texts)) + " "


def read_texts_from_file(path: str) -> list[str]:
    with open(path, "rb") as handle:
        body = handle.read().decode("utf-8", "replace")
    if path.endswith(".txt"):
        return [body]
    records: list[Any] = []
    try:
        records.append(json.loads(body))
    except json.JSONDecodeError:
        for line in body.splitlines():
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    texts: list[str] = []
    for record in find_dicts(records):
        if isinstance(record.get("abstract_inverted_index"), dict):
            texts.append(to_abstract(record["abstract_inverted_index"]))
        for field in ("abstract", "summary", "title", "display_name"):
            if isinstance(record.get(field), str):
                texts.append(record[field])
    if not records:
        texts.append(re.sub(r"<[^>]+>", " ", body))
    return texts


def to_abstract(inverted_index: dict[str, list[int]]) -> str:
    words = {position: word for word, positions in inverted_index.items() for position in positions}
    return " ".join(words[i] for i in sorted(words))


def is_quote_in_corpus(quote: str, corpus: str) -> bool:
    fragments = [to_normal_text(f) for f in re.split(r"\.\.\.|…|\[\.\.\.\]", quote)]
    fragments = [f for f in fragments if len(f.split()) >= 2]
    return bool(fragments) and all(f" {f} " in corpus for f in fragments)


# --------------------------------------------------------------------------------------- checks


def build_component_errors(components: list[Any]) -> list[tuple[str, str]]:
    errors: list[tuple[str, str]] = []
    if not MIN_COMPONENTS <= len(components) <= MAX_COMPONENTS:
        errors.append(("components", f"has {len(components)}, expected 3 to 5"))
    kinds = [c.get("kind") for c in components]
    for required in ("problem", "mechanism", "claimed_effect"):
        if required not in kinds:
            errors.append(("components", f"no {required} component"))
    for index, component in enumerate(components):
        location = f"components[{index}]"
        if component.get("kind") not in COMPONENT_KINDS:
            errors.append((location, f"kind {component.get('kind')!r} is not in the enum"))
        if len(component.get("queries") or []) < MIN_QUERIES_PER_COMPONENT:
            errors.append((location, f"fewer than {MIN_QUERIES_PER_COMPONENT} queries"))
    return errors


def build_candidate_errors(candidates: list[Any], component_ids: set[str]) -> list[tuple[str, str]]:
    errors: list[tuple[str, str]] = []
    for index, candidate in enumerate(candidates):
        location = f"candidates[{index}]"
        if not any(is_filled(candidate.get(f)) for f in IDENTIFIER_FIELDS):
            errors.append((location, "has no openalex_id, doi or arxiv_id"))
        for label in to_json_array(candidate.get("labels")):
            if label.get("component") not in component_ids:
                errors.append((location, f"label for unknown component {label.get('component')!r}"))
            if label.get("label") not in LABELS:
                errors.append((location, f"label {label.get('label')!r} is not in the enum"))
            elif label["label"] != "no_evidence" and not is_filled(label.get("quote")):
                errors.append((location, f"label {label['label']} has no quote"))
    return errors


def find_covering_kinds(candidate: dict[str, Any], kind_by_id: dict[str, str]) -> set[str]:
    return {
        kind_by_id.get(str(label.get("component")), "")
        for label in to_json_array(candidate.get("labels"))
        if label.get("label") in COVERING_LABELS
    }


def build_verdict_errors(
    payload: dict[str, Any], kind_by_id: dict[str, str], *, min_screened: int, min_fulltext: int
) -> list[tuple[str, str]]:
    verdict = payload.get("verdict")
    if verdict not in VERDICTS:
        return [("verdict", f"{verdict!r} is not a verdict")]
    errors: list[tuple[str, str]] = []
    boundary = to_json_object(payload.get("search_boundary"))
    is_thin_search = (boundary.get("titles_screened") or 0) < min_screened or (
        boundary.get("fulltexts_read") or 0
    ) < min_fulltext
    if is_thin_search and verdict != "INSUFFICIENT_SEARCH":
        errors.append(("verdict", "search below min_screened or min_fulltext must be INSUFFICIENT"))
    candidates = to_json_array(payload.get("candidates"))
    covering = [
        c for c in candidates if {"problem", "mechanism"} <= find_covering_kinds(c, kind_by_id)
    ]
    if verdict == "REFUTED":
        refuting = [c for c in candidates if c.get("id") == payload.get("refuting_paper")]
        if not refuting:
            errors.append(("refuting_paper", "does not name a candidate"))
        elif refuting[0] not in covering:
            errors.append(
                ("refuting_paper", "is not labelled same or subsumes on problem and mechanism")
            )
        if not is_filled(payload.get("refuting_quote")):
            errors.append(("refuting_quote", "is empty"))
    if verdict == "DELTA_HOLDS" and covering:
        errors.append(
            ("verdict", "a candidate covers problem and mechanism; DELTA_HOLDS cannot hold")
        )
    if verdict in {"DELTA_HOLDS", "DELTA_THIN"} and not is_filled(payload.get("surviving_delta")):
        errors.append(("surviving_delta", "is empty"))
    steelman = to_json_object(payload.get("steelman"))
    if verdict == "DELTA_HOLDS" and not (
        is_filled(steelman.get("case")) and steelman.get("answers")
    ):
        errors.append(("steelman", "DELTA_HOLDS needs a case and point-by-point answers"))
    return errors


def build_level_errors(
    payload: dict[str, Any], bundle: dict[str, Any] | None
) -> list[tuple[str, str]]:
    level = payload.get("rerated_level")
    if to_level_rank(level) < 0 or to_level_rank(level) > 4:
        return [("rerated_level", f"{level!r} is not L0 to L4")]
    if bundle is None:
        return []
    target = to_json_object(bundle.get("contribution")).get("target_level")
    if to_level_rank(level) > to_level_rank(target):
        return [("rerated_level", f"{level} is above the bundle's target level {target}")]
    return []


def build_quote_errors(payload: dict[str, Any], corpus: str) -> list[tuple[str, str]]:
    quotes = [str(payload.get("refuting_quote") or "")]
    for candidate in to_json_array(payload.get("candidates")):
        quotes += [
            str(label.get("quote") or "") for label in to_json_array(candidate.get("labels"))
        ]
    return [
        ("quote", f"not found in fetched texts: {quote[:100]}")
        for quote in quotes
        if len(quote.split()) >= MIN_QUOTE_WORDS and not is_quote_in_corpus(quote, corpus)
    ]


def build_result_errors(
    result: dict[str, Any],
    *,
    bundle: dict[str, Any] | None,
    corpus: str | None,
    min_screened: int,
    min_fulltext: int,
) -> list[tuple[str, str]]:
    if result.get("outcome") not in OUTCOMES:
        return [("outcome", f"must be one of {sorted(OUTCOMES)}")]
    if result["outcome"] == "blocked":
        return [] if is_filled(result.get("blocked_reason")) else [("blocked_reason", "is empty")]
    payload = to_json_object(result.get("payload"))
    components = to_json_array(payload.get("components"))
    kind_by_id = {str(c.get("id")): str(c.get("kind")) for c in components}
    errors = build_component_errors(components)
    errors += build_candidate_errors(to_json_array(payload.get("candidates")), set(kind_by_id))
    errors += build_verdict_errors(
        payload, kind_by_id, min_screened=min_screened, min_fulltext=min_fulltext
    )
    errors += build_level_errors(payload, bundle)
    if payload.get("observation_verdict") not in OBSERVATION_VERDICTS:
        errors.append(("observation_verdict", f"{payload.get('observation_verdict')!r}"))
    watch_count = len(to_json_array(payload.get("watch_queries")))
    if not MIN_WATCH_QUERIES <= watch_count <= MAX_WATCH_QUERIES:
        errors.append(("watch_queries", f"has {watch_count}, expected 2 to 4"))
    if corpus is not None:
        errors += build_quote_errors(payload, corpus)
    return errors


def read_json(path: str) -> Any:
    with open(path) as handle:
        return json.load(handle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=cast(str, __doc__).splitlines()[0])
    parser.add_argument("result")
    parser.add_argument("--bundle", help="the idea bundle JSON the scan judged")
    parser.add_argument("--scratch", help="ARF_SCRATCH folder; enables the quote check")
    parser.add_argument("--min-screened", type=int, default=40)
    parser.add_argument("--min-fulltext", type=int, default=3)
    args = parser.parse_args(argv)
    try:
        result = read_json(args.result)
        bundle = read_json(args.bundle) if args.bundle else None
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read input: {err}"}))
        return 2
    if not is_json_object(result):
        print(json.dumps({"error": "result.json is not a JSON object"}))
        return 2
    corpus = read_source_corpus(args.scratch) if args.scratch else None
    errors = build_result_errors(
        result,
        bundle=bundle,
        corpus=corpus,
        min_screened=args.min_screened,
        min_fulltext=args.min_fulltext,
    )
    for location, message in errors:
        print(json.dumps({"at": location, "error": message}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
