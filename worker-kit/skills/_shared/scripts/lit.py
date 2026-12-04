"""Literature client for the frontier-scan skill.

Stand-alone: standard library only, imports nothing from `arf` (the worker container lacks it).
The model chooses queries and reads; this script owns pacing, retries, caching, parsing, dedup
and the query ledger. Every command prints JSON lines on stdout: `paper`, `candidate`, `gap`,
`verdict` or `fulltext` records. A failed request is a `gap` record, never an empty list.

Commands: search, get, refs, cited-by, expand, roots, author, groups, venue, repo, fulltext,
verify, usage.
See `lit.py <command> -h`.
Exit codes: 0 done, 1 bad usage or a failed verification, 2 a source failed (see the gap records).

Environment:
    OPENALEX_API_KEY  optional; without it the shared per-IP budget is about 100 searches per day
    S2_API_KEY        optional; without it Semantic Scholar is skipped and a gap is recorded
    ARF_SCRATCH       optional; cache, ledger and full texts go to $ARF_SCRATCH/lit (default ./.lit)
    LIT_EXTRA_VENUES  optional; comma-separated acronyms from venues.json "extra" approved at G0
    LIT_MAX_REQUESTS  optional; hard cap on network requests for the task (cache hits are free)
    GITHUB_TOKEN      optional; raises the GitHub limit from 60 to 5,000 requests per hour
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import functools
import hashlib
import html
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Mapping
from difflib import SequenceMatcher
from typing import Any, cast

USER_AGENT = "arf-frontier-scan/1.0"
OPENALEX = "https://api.openalex.org"
ARXIV = "https://export.arxiv.org/api/query"
S2 = "https://api.semanticscholar.org/graph/v1"
CROSSREF = "https://api.crossref.org/works"
ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
ARXIV_ID = re.compile(r"^(arxiv:)?\d{4}\.\d{4,5}(v\d+)?$", flags=re.I)

# Minimum seconds between two requests to the same source, and cache lifetime in hours.
SPACING_S = {"openalex": 0.2, "arxiv": 3.1, "s2": 1.1, "crossref": 0.5, "web": 1.0, "github": 1.0}
CACHE_TTL_H = {"openalex": 72, "arxiv": 24, "s2": 72, "crossref": 168, "web": 168, "github": 24}
MAX_RETRY_WAIT_S = 60
# After this many failed requests in a row a source is skipped for BREAKER_COOLDOWN_S.
BREAKER_FAILURES = 3
BREAKER_COOLDOWN_S = 600
# An API that answers 403 or 406 has blocked this machine; retrying only extends the block.
BLOCKED_COOLDOWN_S = 6 * 3600
BLOCKING_SOURCES = {"arxiv", "openalex", "s2", "crossref"}
HIDDEN_AFTER_UNTIL: list[str] = []
QUERY_KINDS = (
    "core_method",
    "baseline_comparator",
    "benchmark_context",
    "architectural_shift",
    "assumption",
    "contradiction",
    "gap_check",
    "update",
    "refutation",
    "prior_art",
)
TITLE_MATCH = 0.75
MAX_FRONT_MATTER_CHARS = 15000
OPENALEX_ARXIV_SOURCE = "S4306400194"
OWN_CODE_PHRASE = re.compile(
    r"(our|the) (code|implementation|models?)"
    r"|code (and \w+ )?(is|are) (publicly )?(available|released|open-sourced)"
    r"|open-sourc|project (page|website)|we (release|open-source)",
    flags=re.I,
)
VENUES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venues.json")
CORE_RANKS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "core_ranks.json")
GENERIC_WORKS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "generic_works.json")
TOPIC_KEY = "_topic"
FIELD_ALIASES = {
    "nlp": "ai",
    "robotics": "ai",
    "vision": "cv",
    "ir": "data",
    "db": "data",
    "se": "se_pl",
    "pl": "se_pl",
}
CORE_RANK_CLASSES = {"A*": "astar", "A": "a"}
CORE_TITLE_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "the",
        "of",
        "on",
        "in",
        "for",
        "to",
        "with",
        "its",
        "acm",
        "ieee",
        "usenix",
        "siam",
        "international",
        "intl",
        "int",
        "annual",
        "conference",
        "conf",
        "proceedings",
        "proc",
        "symposium",
        "symp",
        "meeting",
        "joint",
        "jt",
    }
)
MIN_CORE_TITLE_SIMILARITY = 0.75
SEEN_KINDS = ("paper", "root_candidate")
SEEN_FIELDS = (
    "openalex_id",
    "arxiv_id",
    "doi",
    "title",
    "year",
    "venue_class",
    "core_rank",
    "cited_by_count",
    "found_by",
)
SEEN_ABSTRACT_CHARS = 1500
MIN_TERM_WORDS = 2
CONFERENCE_WORDS = re.compile(r"\b(conference|symposium|proceedings|meeting|congress)\b", re.I)
VENUE_ALIASES = {
    "nips": "NeurIPS",
    "s&p": "SP",
    "usenix security": "USENIX-Security",
    "siggraph asia": "SiggraphA",
    "acm mm": "ACMMM",
    "t-pami": "TPAMI",
    "thewebconf": "WWW",
    "the web conference": "WWW",
}
BRIEF_FIELDS = (
    "kind",
    "openalex_id",
    "doi",
    "arxiv_id",
    "title",
    "year",
    "publication_date",
    "venue_class",
    "venue_acronym",
    "core_rank",
    "cited_by_count",
    "citations_per_month",
    "last_author",
    "last_author_id",
    "trusted_orgs",
    "found_by",
    "dedup_key",
)
OPENALEX_FIELDS = (
    "id,doi,display_name,publication_year,publication_date,primary_location,best_oa_location,"
    "type,cited_by_count,is_retracted,authorships,referenced_works,abstract_inverted_index,locations"
)
S2_FIELDS = (
    "title,year,publicationDate,venue,externalIds,citationCount,abstract,authors,openAccessPdf,"
    "referenceCount"
)


class SourceError(Exception):
    """A request that still failed after its one retry, or a response that cannot be used."""


class BudgetError(SourceError):
    """The task's request budget (LIT_MAX_REQUESTS) is spent; no further network request is made."""


class CircuitOpenError(SourceError):
    """The source failed BREAKER_FAILURES times in a row and is skipped until its cooldown ends."""


class BlockedError(SourceError):
    """HTTP 403 or 406: the server refused this machine (an API) or this page (the web)."""


class OutageError(SourceError):
    """A 429, 5xx or network failure that persisted through the one retry."""


class RetryableError(Exception):
    """A 429, 5xx or network failure; `wait_s` is how long the source asked us to wait."""

    def __init__(self, message: str, wait_s: float) -> None:
        super().__init__(message)
        self.wait_s = wait_s


# ------------------------------------------------------------------------------------ output, cache


def resolve_scratch_dir() -> str:
    """Return the folder for cache, ledger and full texts, creating it on first use."""
    base = os.environ.get("ARF_SCRATCH")
    path = os.path.join(base, "lit") if base else ".lit"
    os.makedirs(os.path.join(path, "cache"), exist_ok=True)
    os.makedirs(os.path.join(path, "fulltext"), exist_ok=True)
    return path


def resolve_until() -> str | None:
    """LIT_UNTIL (YYYY-MM-DD): a historical cutoff for evaluations; None means no cutoff."""
    until = os.environ.get("LIT_UNTIL", "").strip()
    return until if re.fullmatch(r"\d{4}-\d{2}-\d{2}", until) else None


VERSION_FIELDS = (
    "doi",
    "venue",
    "venue_type",
    "venue_class",
    "venue_acronym",
    "venue_evidence",
    "core_rank",
)


def to_list(value: Any) -> list[Any]:
    """`value or []`, typed as a JSON list."""
    return cast(list[Any], value or [])


def to_object(value: Any) -> dict[str, Any]:
    """`value or {}`, typed as a JSON object."""
    return cast(dict[str, Any], value or {})


def to_record_date(record: dict[str, Any]) -> str | None:
    """The record's own date; a January 1st date or a bare year counts as the year's last day."""
    date = str(record.get("publication_date") or record.get("date_found") or "")
    if date and not date.endswith("-01-01"):
        return date
    year = record.get("year") or record.get("year_found") or date[:4]
    return f"{year}-12-31" if year else None


def to_arxiv_date(record: dict[str, Any]) -> str | None:
    found = re.match(r"^(\d{2})(\d{2})\.\d{4,5}", str(record.get("arxiv_id") or ""))
    return f"20{found.group(1)}-{found.group(2)}-01" if found else None


def to_time_capped_record(record: dict[str, Any], until: str) -> dict[str, Any] | None:
    """The record as it could be known at `until`, or None for work that did not exist then.

    Counts that grew later are blanked. A record whose own date is after `until` (or imprecise)
    but whose arXiv v1 is earlier may describe a later version, so it keeps only the preprint.
    """
    if not any(k in record for k in ("publication_date", "year", "year_found", "arxiv_id")):
        return record
    record_date, arxiv_date = to_record_date(record), to_arxiv_date(record)
    blanked = {k: None for k in ("cited_by_count", "citations_per_month") if k in record}
    if record_date and record_date <= until and (arxiv_date or "") <= until:
        return {**record, **blanked}
    if not arxiv_date or arxiv_date > until:
        return None
    preprint_only: dict[str, Any] = {k: None for k in VERSION_FIELDS if k in record}
    if "abstract" in record:
        preprint_only["abstract"] = ""
    if "publication_date" in record:
        preprint_only["publication_date"] = arxiv_date
    note = "later version withheld; read arXiv v1 with fulltext"
    return {**record, **blanked, **preprint_only, "as_of_cutoff": note}


def publish_record(record: dict[str, Any]) -> None:
    until = resolve_until()
    capped = to_time_capped_record(record, until) if until else record
    if capped is None and record.get("kind") == "verdict":
        capped = {"kind": "verdict", "id": record.get("id"), "verdict": "not_found"}
    if capped is None:
        HIDDEN_AFTER_UNTIL.append(str(record.get("kind")))
        return
    if capped.get("kind") in SEEN_KINDS:
        save_seen_paper(capped)
    print(json.dumps(capped, ensure_ascii=False), flush=True)


def save_seen_paper(record: dict[str, Any]) -> None:
    """Log every paper lit.py printed, so `pool` can see what the worker saw but never screened."""
    seen = {k: record.get(k) for k in SEEN_FIELDS if record.get(k) is not None}
    seen["abstract"] = str(record.get("abstract") or "")[:SEEN_ABSTRACT_CHARS]
    with open(os.path.join(resolve_scratch_dir(), "seen.jsonl"), "a") as handle:
        handle.write(json.dumps(seen, ensure_ascii=False) + "\n")


def publish_gap(source: str, step: str, error: str) -> None:
    publish_record({"kind": "gap", "source": source, "query_or_step": step, "error": error})


def save_ledger_entry(entry: dict[str, Any]) -> None:
    stamped = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **entry}
    with open(os.path.join(resolve_scratch_dir(), "ledger.jsonl"), "a") as handle:
        handle.write(json.dumps(stamped, ensure_ascii=False) + "\n")


def build_cache_path(url: str) -> str:
    keyless_url = re.sub(r"([?&])api_key=[^&]*", r"\1", url)
    digest = hashlib.sha256(keyless_url.encode()).hexdigest()
    if resolve_until():
        # Raw answers hold work after the cutoff; keep them outside every folder the worker reads.
        run_key = hashlib.sha256(os.path.abspath(resolve_scratch_dir()).encode()).hexdigest()[:16]
        hidden = os.path.join(resolve_host_dir(), f"cache-{run_key}")
        os.makedirs(hidden, exist_ok=True)
        return os.path.join(hidden, digest)
    return os.path.join(resolve_scratch_dir(), "cache", digest)


def find_cached_body(source: str, cache_path: str) -> bytes | None:
    if not os.path.exists(cache_path):
        return None
    if time.time() - os.path.getmtime(cache_path) > CACHE_TTL_H[source] * 3600:
        return None
    with open(cache_path, "rb") as handle:
        return handle.read()


# ------------------------------------------------------------------------------------------- HTTP


def resolve_spacing_key(source: str, url: str) -> str:
    """arxiv.org pages share the arXiv API's spacing: arXiv limits the host, not the endpoint."""
    host = urllib.parse.urlparse(url).hostname or ""
    return "arxiv" if host == "arxiv.org" or host.endswith(".arxiv.org") else source


def resolve_host_dir() -> str:
    """One folder per machine (LIT_HOST_DIR to override), so parallel tasks share the spacing."""
    path = os.environ.get("LIT_HOST_DIR") or os.path.join(tempfile.gettempdir(), "arf-lit")
    os.makedirs(path, exist_ok=True)
    return path


def wait_for_turn(source: str, url: str) -> None:
    """Sleep until the server's spacing has passed since any process on this machine called it."""
    key = resolve_spacing_key(source, url)
    with open(os.path.join(resolve_host_dir(), f".last_{key}"), "a+") as stamp:
        fcntl.flock(stamp, fcntl.LOCK_EX)
        stamp.seek(0)
        last = stamp.read().strip()
        elapsed = time.time() - float(last) if last else SPACING_S[key]
        time.sleep(max(0.0, SPACING_S[key] - elapsed))
        stamp.seek(0)
        stamp.truncate()
        stamp.write(str(time.time()))


def read_once(url: str, headers: dict[str, str]) -> bytes:
    """One GET. Raises RetryableError on 429, 5xx or network failure, SourceError otherwise."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            return reply.read()
    except urllib.error.HTTPError as err:
        if err.code in (403, 406):
            raise BlockedError(f"HTTP {err.code}") from err
        if err.code != 429 and err.code < 500:
            raise SourceError(f"HTTP {err.code}") from err
        retry_after = (err.headers.get("Retry-After") or "") if err.headers else ""
        is_seconds = retry_after.replace(".", "", 1).isdigit()
        raise RetryableError(f"HTTP {err.code}", float(retry_after) if is_seconds else 5.0) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise RetryableError(f"network: {err}", 3.0) from err


def read_url(source: str, url: str, headers: dict[str, str] | None = None) -> bytes:
    """GET with a read-first cache, a request budget, a circuit breaker, and one retry."""
    cache_path = build_cache_path(url)
    cached = find_cached_body(source, cache_path)
    if cached is not None:
        save_usage_event(source, "cache_hit")
        return cached
    try:
        body = read_with_one_retry(source, url, headers or {})
    except (BudgetError, CircuitOpenError):
        raise
    except BlockedError as err:
        is_api = source in BLOCKING_SOURCES
        save_usage_event(source, "blocked" if is_api else "success")
        raise BlockedError(f"{err}: {source} blocked this machine" if is_api else str(err)) from err
    except OutageError:
        save_usage_event(source, "failure")
        raise
    except SourceError:
        save_usage_event(source, "success")  # the source answered, e.g. 404 for an unknown id
        raise
    save_usage_event(source, "success")
    with open(cache_path, "wb") as handle:
        handle.write(body)
    return body


def read_with_one_retry(source: str, url: str, headers: dict[str, str]) -> bytes:
    try:
        return read_counted_once(source, url, headers)
    except RetryableError as first:
        if first.wait_s > MAX_RETRY_WAIT_S:
            raise OutageError(f"{first} (asked to wait {first.wait_s:.0f} s)") from first
        time.sleep(max(1.0, first.wait_s))
        try:
            return read_counted_once(source, url, headers)
        except RetryableError as second:
            raise OutageError(f"{second} after one retry") from second


def read_counted_once(source: str, url: str, headers: dict[str, str]) -> bytes:
    """One network request, refused when the breaker is open or the budget is spent."""
    usage = read_usage()
    assert_source_open(usage, source)
    assert_budget_left(usage)
    wait_for_turn(source, url)
    save_usage_event(source, "request")
    return read_once(url, headers)


# ------------------------------------------------------------------------- budget and breaker


def build_usage_path() -> str:
    return os.path.join(resolve_scratch_dir(), "usage.json")


def read_usage() -> dict[str, Any]:
    """Request counts, cache hits and breaker state, on disk because each command is a process."""
    try:
        with open(build_usage_path()) as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {"requests": {}, "cache_hits": {}, "failures_in_a_row": {}, "open_until": {}}


def save_usage_event(source: str, event: str) -> None:
    usage = read_usage()
    if event == "request":
        usage["requests"][source] = usage["requests"].get(source, 0) + 1
    elif event == "cache_hit":
        usage["cache_hits"][source] = usage["cache_hits"].get(source, 0) + 1
    elif event == "success":
        usage["failures_in_a_row"][source] = 0
    elif event == "failure":
        failures = usage["failures_in_a_row"].get(source, 0) + 1
        usage["failures_in_a_row"][source] = failures
        if failures >= BREAKER_FAILURES:
            usage["open_until"][source] = time.time() + BREAKER_COOLDOWN_S
    elif event == "blocked":
        usage["open_until"][source] = time.time() + BLOCKED_COOLDOWN_S
        usage.setdefault("blocked", {})[source] = True
    else:
        raise ValueError(f"unknown usage event {event}")
    with open(build_usage_path(), "w") as handle:
        json.dump(usage, handle)


def resolve_request_budget() -> int | None:
    """LIT_MAX_REQUESTS from the task's limits; None means no budget was set."""
    listed = os.environ.get("LIT_MAX_REQUESTS", "").strip()
    return int(listed) if listed.isdigit() else None


def assert_budget_left(usage: dict[str, Any]) -> None:
    budget = resolve_request_budget()
    spent = sum(usage["requests"].values())
    if budget is not None and spent >= budget:
        raise BudgetError(f"request budget spent ({spent} of {budget})")


def assert_source_open(usage: dict[str, Any], source: str) -> None:
    open_until = usage["open_until"].get(source, 0)
    if time.time() < open_until and usage.get("blocked", {}).get(source):
        raise CircuitOpenError(
            f"circuit open: {source} blocked this machine (HTTP 403/406); skipped for "
            f"{open_until - time.time():.0f} s more"
        )
    if time.time() < open_until:
        failures = usage["failures_in_a_row"].get(source, 0)
        raise CircuitOpenError(
            f"circuit open after {failures} failures in a row; skipped for "
            f"{open_until - time.time():.0f} s more"
        )


def read_seen_papers() -> dict[str, dict[str, Any]]:
    """Every paper lit.py printed in this task, merged by its first id; abstracts kept if any."""
    path = os.path.join(resolve_scratch_dir(), "seen.jsonl")
    merged: dict[str, dict[str, Any]] = {}
    if not os.path.exists(path):
        return merged
    with open(path) as handle:
        for line in handle:
            paper = json.loads(line)
            key = paper.get("openalex_id") or paper.get("arxiv_id") or paper.get("doi")
            if not key:
                continue
            known = merged.setdefault(key, {})
            abstract = known.get("abstract") or paper.get("abstract") or ""
            known.update({k: v for k, v in paper.items() if v})
            known["abstract"] = abstract
    return merged


def read_terms_file(path: str | None) -> dict[str, list[str]]:
    """terms.json as {key: [lowercased phrases]}; {} without a file."""
    if not path:
        return {}
    with open(path) as handle:
        terms = to_object(json.load(handle))
    return {
        str(k): [str(t).lower().strip() for t in to_list(v) if str(t).strip()]
        for k, v in terms.items()
    }


def to_assumption_terms(terms: dict[str, list[str]]) -> dict[str, list[str]]:
    """Assumption phrases of at least two words; `_topic` (names of the problem) is not one."""
    return {
        key: [t for t in phrases if len(t.split()) >= MIN_TERM_WORDS]
        for key, phrases in terms.items()
        if key != TOPIC_KEY
    }


@functools.lru_cache(maxsize=1)
def read_generic_patterns() -> list[tuple[str, re.Pattern[str]]]:
    """(category, pattern) for background works; [] when the list is not installed."""
    if not os.path.exists(GENERIC_WORKS_PATH):
        return []
    with open(GENERIC_WORKS_PATH) as handle:
        listed = to_object(json.load(handle))
    return [
        (category, re.compile(str(pattern)))
        for category, patterns in listed.items()
        if not category.startswith("_")
        for pattern in to_list(patterns)
    ]


def is_topic_paper(paper: dict[str, Any], terms: dict[str, list[str]]) -> bool:
    """True when the title or abstract names the problem: any phrase in terms.json, whole words."""
    text = f"{paper.get('title') or ''} {paper.get('abstract') or ''}".lower()
    phrases = [t for phrases in terms.values() for t in phrases]
    return any(re.search(r"\b" + re.escape(t) + r"\b", text) for t in phrases)


def find_generic_reason(
    candidate: dict[str, Any], paper: dict[str, Any], terms: dict[str, list[str]]
) -> str | None:
    """Why a pool candidate is a background work to skip, or None to screen it.

    Only works found through citations alone whose title matches generic_works.json qualify, and
    never one whose title or abstract contains a task phrase (citation counts are not used: highly
    cited works such as Reflexion are often exactly the closest work)."""
    if any(not r.startswith("cited by") for r in candidate["reasons"]) or is_topic_paper(
        paper, terms
    ):
        return None
    title = str(paper.get("title") or "").lower()
    for category, pattern in read_generic_patterns():
        if pattern.search(title):
            return f"generic {category}: title matches '{pattern.pattern}'"
    return None


def find_term_matches(
    seen: dict[str, dict[str, Any]], terms: dict[str, list[str]]
) -> dict[str, list[str]]:
    """Seen papers whose title or abstract contains an assumption phrase: id -> reasons."""
    matches: dict[str, list[str]] = {}
    for key, paper in seen.items():
        text = f"{paper.get('title') or ''} {paper.get('abstract') or ''}".lower()
        hits = [f"{a}: {t}" for a, phrases in terms.items() for t in phrases if t in text]
        if hits:
            matches[key] = hits
    return matches


def read_pool_file() -> dict[str, dict[str, Any]]:
    path = os.path.join(resolve_scratch_dir(), "must_screen.json")
    if not os.path.exists(path):
        return {}
    with open(path) as handle:
        return {c["key"]: c for c in to_list(json.load(handle).get("candidates"))}


def build_pool_candidate(key: str, paper: dict[str, Any], reasons: list[str]) -> dict[str, Any]:
    fields = ("openalex_id", "arxiv_id", "doi", "title", "year", "venue_class", "core_rank")
    return {"key": key, **{k: paper.get(k) for k in fields}, "reasons": reasons}


def publish_pool(args: argparse.Namespace) -> int:
    """The must-screen pool, computed from what the task saw; it only grows between calls.

    Intake papers, works cited by at least --min-count core papers (any year, any venue), and
    seen papers matching an assumption's phrases (the --max-term-matches most cited)."""
    pool = read_pool_file()
    seen = read_seen_papers()

    def add(key: str, paper: dict[str, Any], reason: str) -> None:
        candidate = pool.setdefault(key, build_pool_candidate(key, paper, []))
        if reason not in candidate["reasons"]:
            candidate["reasons"].append(reason)

    try:
        for paper in read_openalex_batch(args.intake or [], "intake"):
            add(paper["openalex_id"], paper, "intake")
        core_ids = resolve_openalex_ids(args.core or [])
        references = read_reference_lists(core_ids)
    except SourceError as err:
        publish_gap("openalex", "pool", str(err))
        return 2
    citing_core: dict[str, set[str]] = {}
    for core_id, cited in references.items():
        for work_id in cited:
            citing_core.setdefault(work_id, set()).add(core_id)
    min_count = max(args.min_count, math.ceil(len(references) * args.min_share))
    frequent = sorted(
        (w for w, c in citing_core.items() if len(c) >= min_count),
        key=lambda w: -len(citing_core[w]),
    )
    terms = read_terms_file(args.terms)
    fetched: dict[str, dict[str, Any]] = {}
    try:
        for paper in read_openalex_batch(frequent, "pool"):
            count = len(citing_core[paper["openalex_id"]])
            fetched[paper["openalex_id"]] = paper
            add(paper["openalex_id"], paper, f"cited by {count} of {len(references)} core")
    except SourceError as err:
        publish_gap("openalex", "pool batch", str(err))
    if terms:
        matches = find_term_matches(seen, to_assumption_terms(terms))
        ranked = sorted(
            matches, key=lambda k: (-len(matches[k]), -(seen[k].get("cited_by_count") or 0))
        )
        for key in ranked[: args.max_term_matches]:
            for reason in matches[key]:
                add(key, seen[key], "assumption " + reason)
    for key, candidate in pool.items():
        paper = fetched.get(key) or seen.get(key) or candidate
        reason = find_generic_reason(candidate, paper, terms)
        if reason:
            candidate["auto_excluded"] = reason
        else:
            candidate.pop("auto_excluded", None)
    with open(os.path.join(resolve_scratch_dir(), "must_screen.json"), "w") as handle:
        json.dump({"candidates": list(pool.values())}, handle, ensure_ascii=False, indent=1)
    skipped = [c for c in pool.values() if c.get("auto_excluded")]
    for candidate in pool.values():
        if not candidate.get("auto_excluded"):
            publish_record({"kind": "pool_candidate", **candidate})
    for candidate in skipped:
        title = str(candidate.get("title"))[:70]
        print(f"# auto_excluded {candidate['key']} {title}: {candidate['auto_excluded']}")
    save_ledger_entry(
        {
            "step": "pool",
            "core": len(references),
            "min_count": min_count,
            "candidates": len(pool),
            "auto_excluded": len(skipped),
        }
    )
    return 0


def publish_core_ranks(args: argparse.Namespace) -> int:
    """CORE ICORE2026 entries for a venue name or acronym: exact acronym first, then by title."""
    query = args.name.strip()
    conferences = read_core_ranks()
    exact = [c for c in conferences if str(c.get("acronym", "")).lower() == query.lower()]
    scored = sorted(
        ((calculate_core_title_similarity(str(c.get("title")), query), c) for c in conferences),
        key=lambda pair: -pair[0],
    )
    similar = [c for score, c in scored[:5] if score >= MIN_CORE_TITLE_SIMILARITY / 2]
    matches = exact + [c for c in similar if c not in exact]
    for conference in matches:
        publish_record({"kind": "core_rank", "query": query, **conference})
    if not matches:
        publish_record({"kind": "core_rank", "query": query, "rank": "not found"})
    return 0


def publish_usage(args: argparse.Namespace) -> int:
    """Print requests, cache hits, budget left and open breakers for this task."""
    usage = read_usage()
    budget = resolve_request_budget()
    spent = sum(usage["requests"].values())
    open_sources = [s for s, until in usage["open_until"].items() if time.time() < until]
    publish_record(
        {
            "kind": "usage",
            "requests": usage["requests"],
            "cache_hits": usage["cache_hits"],
            "spent": spent,
            "budget": budget,
            "left": None if budget is None else max(0, budget - spent),
            "open_breakers": open_sources,
            "blocked_sources": sorted(usage.get("blocked", {})),
        }
    )
    return 0


def read_text_url(source: str, url: str, headers: dict[str, str] | None = None) -> str:
    return read_url(source, url, headers).decode("utf-8", "replace")


def read_json_url(source: str, url: str, headers: dict[str, str] | None = None) -> Any:
    try:
        return json.loads(read_text_url(source, url, headers))
    except json.JSONDecodeError as err:
        raise SourceError(f"invalid JSON from {source}") from err


# ------------------------------------------------------------------------------------ normalization


def to_normal_title(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", ascii_title.lower())).strip()


def calculate_title_similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, to_normal_title(left), to_normal_title(right)).ratio()


def build_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    """Rebuild OpenAlex's abstract_inverted_index into plain text."""
    words_by_position = {
        position: word
        for word, positions in (inverted_index or {}).items()
        for position in positions
    }
    return " ".join(words_by_position[i] for i in sorted(words_by_position))


def to_short_openalex_id(url_or_id: str | None) -> str | None:
    return url_or_id.rsplit("/", 1)[-1] if url_or_id else None


def to_bare_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    return re.sub(r"^(doi:|https?://(dx\.)?doi\.org/)", "", doi.strip(), flags=re.I).lower()


def to_bare_arxiv_id(arxiv_id: str) -> str:
    return re.sub(r"v\d+$", "", re.sub(r"^arxiv:", "", arxiv_id.strip(), flags=re.I))


def is_arxiv_id(identifier: str) -> bool:
    return bool(ARXIV_ID.match(identifier.strip()))


def find_arxiv_id(doi: str | None, urls: list[str]) -> str | None:
    """Find the arXiv id in an arXiv DOI (10.48550/arXiv.X) or in an arxiv.org/abs/ landing URL."""
    found = re.match(r"10\.48550/arxiv\.(.+)$", doi or "", flags=re.I)
    if found:
        return found.group(1)
    for url in urls:
        found = re.search(r"arxiv\.org/abs/([0-9.]+)", url or "")
        if found:
            return found.group(1)
    return None


# -------------------------------------------------------------------- venues and ranking signals


@functools.lru_cache(maxsize=1)
def read_venue_list() -> dict[str, Any]:
    with open(VENUES_PATH) as handle:
        return json.load(handle)


def resolve_extra_acronyms() -> set[str]:
    """Extra venues approved for this campaign, from LIT_EXTRA_VENUES (comma-separated acronyms)."""
    listed = os.environ.get("LIT_EXTRA_VENUES", "")
    return {a.strip().lower() for a in listed.split(",") if a.strip()}


def build_venue_classes() -> list[tuple[str, dict[str, Any]]]:
    """(venue_class, venue) pairs in match order: A* conferences, top journals, approved extras."""
    venue_list = read_venue_list()
    extras = resolve_extra_acronyms()
    return (
        [("astar", v) for v in venue_list["conferences"]]
        + [("top_journal", v) for v in venue_list["journals"]]
        + [("extra_approved", v) for v in venue_list["extra"] if v["acronym"].lower() in extras]
    )


def is_venue_name_match(venue: dict[str, Any], source_name: str) -> bool:
    name = source_name.lower().strip()
    if re.search(read_venue_list()["global_exclude"], name):
        return False
    if venue["exclude"] and re.search(venue["exclude"], name):
        return False
    return bool(re.search(venue["include"], name))


def find_venue(source_names: list[str]) -> dict[str, str] | None:
    """The best-ranked listed venue among a paper's source names, or None."""
    for venue_class, venue in build_venue_classes():
        matched = [n for n in source_names if n and is_venue_name_match(venue, n)]
        if matched:
            return {
                "venue_class": venue_class,
                "venue_acronym": venue["acronym"],
                "venue_evidence": "openalex location: " + matched[0],
            }
    return None


def find_venue_claim(comment: str) -> dict[str, str] | None:
    """A listed venue named with a year in an arXiv comment ("Accepted to CVPR 2025")."""
    text = comment.lower()
    if not text or re.search(r"workshop|under review|submitted to|in submission", text):
        return None
    for venue_class, venue in build_venue_classes():
        names = [venue["acronym"].lower()] + [
            k for k, v in VENUE_ALIASES.items() if v == venue["acronym"]
        ]
        pattern = r"\b(" + "|".join(re.escape(n) for n in names) + r")\s*['’]?\s*(19|20)?\d{2}\b"
        if re.search(pattern, text):
            claimed_class = "astar_claimed" if venue_class == "astar" else venue_class + "_claimed"
            return {
                "venue_class": claimed_class,
                "venue_acronym": venue["acronym"],
                "venue_evidence": "arxiv comment: " + comment[:160],
            }
    return find_core_venue_claim(text, comment)


def find_core_venue_claim(text: str, comment: str) -> dict[str, str] | None:
    """A CORE A* or A conference the curated list lacks, named with a year in an arXiv comment."""
    for conference in read_core_ranks():
        rank_class = CORE_RANK_CLASSES.get(str(conference.get("rank")))
        acronym = str(conference.get("acronym") or "")
        if rank_class is None or len(acronym) < 3:
            continue
        pattern = r"\b" + re.escape(acronym.lower()) + r"\s*['’]?\s*(19|20)?\d{2}\b"
        if re.search(pattern, text):
            return {
                "venue_class": rank_class + "_claimed",
                "venue_acronym": acronym,
                "venue_evidence": "arxiv comment: " + comment[:160],
                "core_rank": str(conference.get("rank")),
            }
    return None


def calculate_age_months(publication_date: str | None) -> float | None:
    if not publication_date:
        return None
    try:
        published = datetime.date.fromisoformat(publication_date[:10])
    except ValueError:
        return None
    return max(0.5, (datetime.date.today() - published).days / 30.44)


def calculate_citations_per_month(
    cited_by_count: int | None, publication_date: str | None
) -> float | None:
    age_months = calculate_age_months(publication_date)
    if cited_by_count is None or age_months is None:
        return None
    return round(cited_by_count / age_months, 2)


def find_trusted_orgs(institutions: list[str]) -> list[str]:
    examples = [o.lower() for o in read_venue_list()["trusted_orgs_examples"]]
    return [i for i in institutions if any(e in i.lower() for e in examples)]


def build_author_fields(authorships: list[dict[str, Any]]) -> dict[str, Any]:
    institutions = sorted(
        {i.get("display_name") or "" for a in authorships for i in to_list(a.get("institutions"))}
        - {""}
    )
    last = to_object(authorships[-1].get("author")) if authorships else {}
    return {
        "authors": [to_object(a.get("author")).get("display_name") or "" for a in authorships[:6]],
        "last_author": last.get("display_name"),
        "last_author_id": to_short_openalex_id(last.get("id")),
        "institutions": institutions[:10],
        "trusted_orgs": find_trusted_orgs(institutions),
    }


@functools.lru_cache(maxsize=1)
def read_core_ranks() -> list[dict[str, Any]]:
    """CORE ICORE2026 conferences ({acronym, title, rank}); [] when the list is not installed."""
    if not os.path.exists(CORE_RANKS_PATH):
        return []
    with open(CORE_RANKS_PATH) as handle:
        return to_list(json.load(handle).get("conferences"))


def to_core_title_tokens(name: str) -> frozenset[str]:
    words = re.findall(r"[a-z]+", name.lower())
    return frozenset(w for w in words if w not in CORE_TITLE_STOPWORDS and len(w) > 1)


def calculate_core_title_similarity(core_title: str, source_name: str) -> float:
    """Jaccard similarity of content words; for titles of 4+ words, the share of them the source
    name contains, since proceedings names add words ("Human Language Technologies")."""
    core_words, source_words = to_core_title_tokens(core_title), to_core_title_tokens(source_name)
    if len(core_words) < 2 or not source_words:
        return 0.0
    shared = len(core_words & source_words)
    containment = shared / len(core_words) if len(core_words) >= 4 else 0.0
    return max(shared / len(core_words | source_words), containment)


def find_core_conference(source_name: str) -> tuple[dict[str, Any], str] | None:
    """The CORE entry a conference source name refers to: by its acronym, then by its title.

    Title matching needs a conference word in the name, so journals ("Machine Learning",
    "Neural Networks") never match a conference that shares their words."""
    name = source_name.strip()
    if not name or re.search(read_venue_list()["global_exclude"], name.lower()):
        return None
    conferences = read_core_ranks()
    by_acronym = {str(c.get("acronym", "")).lower(): c for c in conferences}
    named = re.findall(r"\(([A-Za-z][\w&-]{1,15})\)", name) + re.findall(r"\b[A-Z]{3,}\b", name)
    for acronym in named:
        if acronym.lower() in by_acronym:
            return by_acronym[acronym.lower()], "CORE acronym in source name: " + name
    if not CONFERENCE_WORDS.search(name):
        return None
    scored = [(calculate_core_title_similarity(str(c.get("title")), name), c) for c in conferences]
    best_score, best = max(scored, key=lambda pair: pair[0], default=(0.0, None))
    if best is None or best_score < MIN_CORE_TITLE_SIMILARITY:
        return None
    return best, f"CORE title match ({best_score:.2f}, check it): {best.get('title')} ~ {name}"


def find_core_venue(source_names: list[str]) -> dict[str, str | None] | None:
    """Venue fields from the CORE list for a source the curated list does not name."""
    for name in source_names:
        match = find_core_conference(name or "")
        if match is None:
            continue
        conference, evidence = match
        rank = str(conference.get("rank"))
        return {
            "venue_class": CORE_RANK_CLASSES.get(rank, "other"),
            "venue_acronym": conference.get("acronym"),
            "venue_evidence": evidence,
            "core_rank": rank,
        }
    return None


def build_venue_fields(source_names: list[str], fallback_class: str) -> Mapping[str, str | None]:
    """Curated list first, then the CORE list; `core_rank` is "not found" when neither knows it."""
    venue = find_venue(source_names)
    if venue:
        rank = "A*" if venue["venue_class"] == "astar" else None
        return {**venue, "core_rank": rank}
    core_venue = find_core_venue(source_names) if fallback_class != "preprint" else None
    if core_venue:
        return core_venue
    return {
        "venue_class": fallback_class,
        "venue_acronym": None,
        "venue_evidence": None,
        "core_rank": "not found",
    }


def to_paper_from_openalex(work: dict[str, Any], found_by: str) -> dict[str, Any]:
    location = to_object(work.get("primary_location"))
    best_location = to_object(work.get("best_oa_location"))
    venue = to_object(location.get("source"))
    doi = to_bare_doi(work.get("doi"))
    landing_urls = [
        location.get("landing_page_url") or "",
        best_location.get("landing_page_url") or "",
    ]
    source_names = [
        to_object(loc.get("source")).get("display_name") or ""
        for loc in to_list(work.get("locations"))
    ]
    is_preprint_only = all(
        re.search(r"arxiv|biorxiv|medrxiv|ssrn|repository|research ?gate", n.lower())
        for n in source_names
        if n
    )
    return {
        "kind": "paper",
        "openalex_id": to_short_openalex_id(work.get("id")),
        "doi": doi,
        "arxiv_id": find_arxiv_id(doi, landing_urls),
        "title": work.get("display_name") or "",
        "year": work.get("publication_year"),
        "publication_date": work.get("publication_date"),
        "venue": venue.get("display_name"),
        "venue_type": venue.get("type"),
        **build_venue_fields(source_names, "preprint" if is_preprint_only else "other"),
        "type": work.get("type"),
        **build_author_fields(to_list(work.get("authorships"))),
        "cited_by_count": work.get("cited_by_count"),
        "citations_per_month": calculate_citations_per_month(
            work.get("cited_by_count"), work.get("publication_date")
        ),
        "is_retracted": bool(work.get("is_retracted")),
        "oa_pdf_url": best_location.get("pdf_url"),
        "abstract": build_abstract(work.get("abstract_inverted_index")),
        "n_references": len(to_list(work.get("referenced_works"))),
        "source": "openalex",
        "found_by": found_by,
    }


def read_atom_text(entry: ET.Element, tag: str) -> str:
    return re.sub(r"\s+", " ", entry.findtext(tag, "", ATOM) or "").strip()


def to_paper_from_arxiv(entry: ET.Element, found_by: str) -> dict[str, Any]:
    arxiv_id = to_bare_arxiv_id(read_atom_text(entry, "a:id").rsplit("/abs/", 1)[-1])
    published = read_atom_text(entry, "a:published")[:10]
    comment = read_atom_text(entry, "arxiv:comment")
    journal_ref = read_atom_text(entry, "arxiv:journal_ref")
    venue = find_venue([journal_ref]) or find_venue_claim(comment) or find_venue_claim(journal_ref)
    return {
        "kind": "paper",
        "openalex_id": None,
        "doi": to_bare_doi(read_atom_text(entry, "arxiv:doi")),
        "arxiv_id": arxiv_id,
        "title": read_atom_text(entry, "a:title"),
        "year": int(published[:4]) if published else None,
        "publication_date": published,
        "venue": journal_ref or None,
        "venue_type": "repository",
        **(venue or {"venue_class": "preprint", "venue_acronym": None, "venue_evidence": None}),
        "arxiv_comment": comment or None,
        "updated": read_atom_text(entry, "a:updated")[:10],
        "type": "preprint",
        "authors": [read_atom_text(a, "a:name") for a in entry.findall("a:author", ATOM)][:6],
        "cited_by_count": None,
        "citations_per_month": None,
        "is_retracted": False,
        "oa_pdf_url": f"https://arxiv.org/pdf/{arxiv_id}",
        "abstract": read_atom_text(entry, "a:summary"),
        "n_references": None,
        "source": "arxiv",
        "found_by": found_by,
    }


def to_paper_from_s2(s2_paper: dict[str, Any], found_by: str) -> dict[str, Any]:
    external_ids = to_object(s2_paper.get("externalIds"))
    return {
        "kind": "paper",
        "openalex_id": None,
        "s2_id": s2_paper.get("paperId"),
        "doi": to_bare_doi(external_ids.get("DOI")),
        "arxiv_id": external_ids.get("ArXiv"),
        "title": s2_paper.get("title") or "",
        "year": s2_paper.get("year"),
        "publication_date": s2_paper.get("publicationDate"),
        "venue": s2_paper.get("venue") or None,
        "venue_type": None,
        **build_venue_fields([s2_paper.get("venue") or ""], "other"),
        "type": None,
        "authors": [a.get("name", "") for a in to_list(s2_paper.get("authors"))[:6]],
        "cited_by_count": s2_paper.get("citationCount"),
        "citations_per_month": calculate_citations_per_month(
            s2_paper.get("citationCount"), s2_paper.get("publicationDate")
        ),
        "is_retracted": False,
        "oa_pdf_url": to_object(s2_paper.get("openAccessPdf")).get("url"),
        "abstract": s2_paper.get("abstract") or "",
        "n_references": s2_paper.get("referenceCount"),
        "source": "s2",
        "found_by": found_by,
    }


def build_dedup_key(paper: dict[str, Any]) -> str:
    """Key by DOI, then arXiv id, then OpenAlex id, then title; an arXiv DOI counts as arXiv."""
    return build_alias_keys(paper)[0]


def build_alias_keys(paper: dict[str, Any]) -> list[str]:
    """Every id the paper is known by, in dedup order; two records sharing any key are one paper."""
    doi = paper.get("doi") or ""
    keys = ["doi:" + doi] if doi and not doi.startswith("10.48550/") else []
    if paper.get("arxiv_id"):
        keys.append("arxiv:" + to_bare_arxiv_id(paper["arxiv_id"]))
    if paper.get("openalex_id"):
        keys.append("openalex:" + paper["openalex_id"])
    return keys + ["title:" + to_normal_title(paper.get("title", ""))]


def to_truncated_abstract(paper: dict[str, Any], max_chars: int) -> dict[str, Any]:
    """Shorten the abstract to max_chars; max_chars < 0 keeps only the brief fields (title scan)."""
    if max_chars < 0:
        return {k: paper[k] for k in BRIEF_FIELDS if k in paper and paper[k] not in (None, [], "")}
    abstract = paper.get("abstract") or ""
    if max_chars and len(abstract) > max_chars:
        return {**paper, "abstract": abstract[:max_chars] + " [...]"}
    return paper


def publish_papers(papers: list[dict[str, Any]], max_abstract: int) -> int:
    """Print papers once each, in order, with their dedup key; return how many were printed."""
    seen_keys: set[str] = set()
    printed = 0
    for paper in papers:
        alias_keys = build_alias_keys(paper)
        if seen_keys.intersection(alias_keys):
            continue
        seen_keys.update(alias_keys)
        publish_record(
            {
                **to_truncated_abstract(paper, max_abstract),
                "dedup_key": alias_keys[0],
                "alias_keys": alias_keys[:-1],
            }
        )
        printed += 1
    return printed


# --------------------------------------------------------------------------------------- OpenAlex


def build_openalex_url(path: str, params: dict[str, str]) -> str:
    key = os.environ.get("OPENALEX_API_KEY")
    keyed_params = {**params, "api_key": key} if key else params
    return f"{OPENALEX}{path}?{urllib.parse.urlencode(keyed_params, safe=':,|')}"


def build_openalex_work_path(identifier: str) -> str:
    ident = identifier.strip()
    if re.match(r"^W\d+$", ident, flags=re.I):
        return f"/works/{ident.upper()}"
    if is_arxiv_id(ident):
        return f"/works/doi:10.48550/arXiv.{to_bare_arxiv_id(ident)}"
    if re.match(r"^(doi:|https?://(dx\.)?doi\.org/)?10\.", ident, flags=re.I):
        return f"/works/doi:{to_bare_doi(ident)}"
    raise SourceError(f"unrecognised id {identifier!r}: use W..., a DOI or an arXiv id")


def get_openalex_work(identifier: str) -> dict[str, Any]:
    path = build_openalex_work_path(identifier)
    return read_json_url("openalex", build_openalex_url(path, {"select": OPENALEX_FIELDS}))


def read_openalex_works(
    filters: list[str], *, sort: str | None, limit: int, search: str | None = None
) -> list[dict[str, Any]]:
    params = {"select": OPENALEX_FIELDS, "per_page": str(min(limit, 200))}
    until = resolve_until()
    joined_filters = ",".join(f for f in [*filters, until and f"to_publication_date:{until}"] if f)
    if joined_filters:
        params["filter"] = joined_filters
    if search:
        # Title and abstract only: full-text matching returns ~20x more, mostly off-topic, records.
        search_filter = "title_and_abstract.search:" + re.sub(r"[,:]", " ", search)
        params["filter"] = ",".join(f for f in [joined_filters, search_filter] if f)
    if sort:
        params["sort"] = sort
    return read_json_url("openalex", build_openalex_url("/works", params)).get("results", [])


def read_openalex_batch(openalex_ids: list[str], found_by: str) -> list[dict[str, Any]]:
    """Fetch works by id, 50 per request with an OR-ed filter."""
    papers: list[dict[str, Any]] = []
    short_ids = [to_short_openalex_id(i) or "" for i in openalex_ids]
    for start in range(0, len(short_ids), 50):
        id_filter = "openalex_id:" + "|".join(short_ids[start : start + 50])
        works = read_openalex_works([id_filter], sort=None, limit=50)
        papers += [to_paper_from_openalex(w, found_by) for w in works]
    # The id filter silently misses some works that /works/{id} returns, so fetch those one by one.
    returned = {p.get("openalex_id") for p in papers}
    for missing_id in [i for i in short_ids if i and i not in returned]:
        try:
            papers.append(to_paper_from_openalex(get_openalex_work(missing_id), found_by))
        except SourceError as err:
            publish_gap("openalex", f"{found_by} {missing_id}", str(err))
    return papers


def resolve_venue_selection(selection: str) -> list[dict[str, Any]]:
    """Venues named by `--venues`: 'astar', 'top' (A* + top journals + approved extras), a field
    key from venues.json, or comma-separated acronyms."""
    pairs = build_venue_classes()
    wanted = {w.strip().lower() for w in selection.split(",") if w.strip()}
    if wanted == {"astar"}:
        return [v for c, v in pairs if c == "astar"]
    if wanted == {"top"}:
        return [v for _, v in pairs]
    fields = set(read_venue_list()["fields"])
    acronyms = {v["acronym"].lower() for _, v in pairs}
    wanted = {FIELD_ALIASES.get(w, w) for w in wanted}
    unknown = sorted(wanted - fields - acronyms)
    if unknown:
        raise SourceError(
            f"--venues: unknown field or venue {unknown}; fields are {sorted(fields)}"
        )
    by_field = [v for _, v in pairs if wanted & set(v["fields"])]
    by_acronym = [v for _, v in pairs if v["acronym"].lower() in wanted and v not in by_field]
    return by_field + by_acronym


def build_venue_filter(venues: list[dict[str, Any]], step: str) -> str:
    """OpenAlex source-id filter for the selected venues; venues without ids are reported once."""
    source_ids = [i for v in venues for i in v["openalex_ids"]]
    unfiltered = [v["acronym"] for v in venues if not v["openalex_ids"]]
    if unfiltered:
        publish_record(
            {
                "kind": "note",
                "query_or_step": step,
                "note": "matched by name only, not by source id (run an unfiltered "
                "query too if they matter): " + ", ".join(unfiltered),
            }
        )
    return "locations.source.id:" + "|".join(source_ids[:100]) if source_ids else ""


def read_openalex_search(args: argparse.Namespace) -> list[dict[str, Any]]:
    sort = {"relevance": None, "cited": "cited_by_count:desc", "date": "publication_date:desc"}
    venues = resolve_venue_selection(args.venues) if args.venues else []
    if args.venues and not venues:
        raise SourceError(f"--venues {args.venues!r} matches no venue in venues.json")
    filters = [
        f"from_publication_date:{args.since}" if args.since else "",
        f"to_publication_date:{args.until}" if args.until else "",
        # OpenAlex mishandles two OR-filters together, so a source filter replaces the type filter.
        f"type:{args.types}" if args.types and not (venues or args.arxiv_only) else "",
        build_venue_filter(venues, args.query) if venues else "",
        f"locations.source.id:{OPENALEX_ARXIV_SOURCE}" if args.arxiv_only and not venues else "",
    ]
    works = read_openalex_works(filters, sort=sort[args.sort], limit=args.limit, search=args.query)
    papers = [to_paper_from_openalex(w, f"query:{args.qid or args.query}") for w in works]
    if not venues:
        return papers
    acronyms = {v["acronym"] for v in venues}
    return [p for p in papers if p.get("venue_acronym") in acronyms]


# ------------------------------------------------------------------------------------------ arXiv


def read_arxiv_entries(params: dict[str, str]) -> list[ET.Element]:
    try:
        root = ET.fromstring(read_text_url("arxiv", f"{ARXIV}?{urllib.parse.urlencode(params)}"))
    except ET.ParseError as err:
        raise SourceError("arXiv returned malformed XML") from err
    entries = root.findall("a:entry", ATOM)
    # arXiv reports a bad query as HTTP 200 with a single entry titled "Error".
    if len(entries) == 1 and read_atom_text(entries[0], "a:title") == "Error":
        raise SourceError("arXiv error entry: " + read_atom_text(entries[0], "a:summary"))
    return entries


def build_arxiv_query(query: str, category: str | None) -> str:
    """AND every word or quoted phrase over abstracts; never drops a term."""
    terms = [t for t in re.findall(r'"[^"]+"|\S+', query) if t.upper() not in {"AND", "OR"}]
    expression = " AND ".join(f"abs:{t}" for t in terms)
    return f"({expression}) AND cat:{category}" if category else expression


def read_arxiv_search(args: argparse.Namespace) -> list[dict[str, Any]]:
    """Page through results (100 per request, at most `--limit`); a date-sorted search stops at
    `--since`, so the newest work is covered to the date asked for, not to a fixed count."""
    sort = {"relevance": "relevance", "cited": "relevance", "date": "submittedDate"}
    found_by = f"query:{args.qid or args.query}"
    papers: list[dict[str, Any]] = []
    for start in range(0, min(args.limit, 300), 100):
        params = {
            "search_query": build_arxiv_query(args.query, args.category),
            "sortBy": sort[args.sort],
            "sortOrder": "descending",
            "start": str(start),
            "max_results": str(min(args.limit - start, 100)),
        }
        page = [to_paper_from_arxiv(e, found_by) for e in read_arxiv_entries(params)]
        papers += page
        is_past_since = bool(args.since) and any(
            (p["publication_date"] or "") < args.since for p in page
        )
        if len(page) < 100 or (args.sort == "date" and is_past_since):
            break
    return [p for p in papers if not args.since or (p["publication_date"] or "") >= args.since]


def find_arxiv_paper(arxiv_id: str, found_by: str) -> dict[str, Any] | None:
    entries = read_arxiv_entries({"id_list": to_bare_arxiv_id(arxiv_id)})
    return to_paper_from_arxiv(entries[0], found_by) if entries else None


# ------------------------------------------------------------------------------- Semantic Scholar


def read_s2_search(args: argparse.Namespace) -> list[dict[str, Any]]:
    key = os.environ.get("S2_API_KEY")
    if not key:
        raise SourceError("skipped: no S2_API_KEY")
    params = {"query": args.query, "limit": str(min(args.limit, 100)), "fields": S2_FIELDS}
    if args.since:
        params["year"] = args.since[:4] + "-"
    url = f"{S2}/paper/search?{urllib.parse.urlencode(params)}"
    found = read_json_url("s2", url, {"x-api-key": key}).get("data", [])
    return [to_paper_from_s2(p, f"query:{args.qid or args.query}") for p in found]


# ---------------------------------------------------------------------------------------- commands


def read_search_papers(args: argparse.Namespace) -> tuple[list[dict[str, Any]], str | None]:
    """Papers for a search, and a note when OpenAlex's arXiv copies stood in for the arXiv API."""
    readers = {"openalex": read_openalex_search, "arxiv": read_arxiv_search, "s2": read_s2_search}
    try:
        return readers[args.source](args), None
    except (BlockedError, CircuitOpenError, OutageError) as err:
        if args.source != "arxiv":
            raise
        fallback = argparse.Namespace(**{**vars(args), "arxiv_only": True, "venues": None})
        note = f"arXiv API unavailable ({err}); searched OpenAlex works with an arXiv copy instead"
        if args.category:
            note += f", without the {args.category} category filter"
        return read_openalex_search(fallback), note


def publish_search(args: argparse.Namespace) -> int:
    entry = {
        "qid": args.qid,
        "source": args.source,
        "query": args.query,
        "sort": args.sort,
        "since": args.since,
        "category": args.category,
        "kind": args.kind,
    }
    try:
        papers, fallback_note = read_search_papers(args)
    except SourceError as err:
        publish_gap(args.source, f"{args.qid or '-'} {args.query}", str(err))
        save_ledger_entry({**entry, "hits": 0, "gap": str(err)})
        return 2
    if fallback_note:
        publish_gap(args.source, f"{args.qid or '-'} {args.query}", fallback_note)
        entry = {**entry, "fallback": "openalex_arxiv_only", "gap": fallback_note}
    save_ledger_entry({**entry, "hits": publish_papers(papers, args.max_abstract)})
    return 0


def find_paper_anywhere(identifier: str, found_by: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Try OpenAlex, then arXiv for arXiv ids; return the paper (or None) and the errors met."""
    errors: list[str] = []
    try:
        paper = to_paper_from_openalex(get_openalex_work(identifier), found_by)
        if is_arxiv_id(identifier) and not paper["arxiv_id"]:
            paper["arxiv_id"] = to_bare_arxiv_id(identifier)
        return paper, errors
    except SourceError as err:
        errors.append(f"openalex: {err}")
    if not is_arxiv_id(identifier):
        return None, errors
    try:
        return find_arxiv_paper(identifier, found_by), errors
    except SourceError as err:
        errors.append(f"arxiv: {err}")
    return None, errors


def publish_papers_by_id(args: argparse.Namespace) -> int:
    exit_code = 0
    for identifier in args.ids:
        paper, errors = find_paper_anywhere(identifier, f"get:{identifier}")
        if paper is None:
            publish_gap("openalex", f"get {identifier}", "; ".join(errors) or "not found")
            exit_code = 2
            continue
        publish_papers([paper], args.max_abstract)
    return exit_code


def publish_references(args: argparse.Namespace) -> int:
    try:
        work = get_openalex_work(args.id)
        reference_ids = to_list(work.get("referenced_works"))
        papers = read_openalex_batch(
            reference_ids[: args.limit], f"ref_of:{to_short_openalex_id(work['id'])}"
        )
    except SourceError as err:
        publish_gap("openalex", f"refs {args.id}", str(err))
        return 2
    if not reference_ids:
        publish_gap("openalex", f"refs {args.id}", "OpenAlex lists no references for this work")
        return 2
    papers.sort(key=lambda p: -(p.get("cited_by_count") or 0))
    publish_papers(papers, args.max_abstract)
    save_ledger_entry(
        {"step": "refs", "id": args.id, "hits": len(papers), "of": len(reference_ids)}
    )
    return 0


def publish_citing_works(args: argparse.Namespace) -> int:
    sort = {"date": "publication_date:desc", "cited": "cited_by_count:desc", "relevance": None}
    try:
        openalex_id = to_short_openalex_id(get_openalex_work(args.id)["id"])
        filters = [
            f"cites:{openalex_id}",
            f"from_publication_date:{args.since}" if args.since else "",
        ]
        works = read_openalex_works(
            filters, sort=sort[args.sort], limit=args.limit, search=args.query
        )
    except SourceError as err:
        publish_gap("openalex", f"cited-by {args.id}", str(err))
        return 2
    papers = [to_paper_from_openalex(w, f"cites:{openalex_id}") for w in works]
    publish_papers(papers, args.max_abstract)
    save_ledger_entry(
        {
            "step": "cited-by",
            "id": args.id,
            "since": args.since,
            "query": args.query,
            "hits": len(papers),
        }
    )
    return 0


def read_seed_links(seed: str, per_seed: int) -> tuple[str, set[str]]:
    """Return a seed's OpenAlex id and the ids of the works it cites plus those citing it."""
    work = get_openalex_work(seed)
    seed_id = to_short_openalex_id(work["id"]) or seed
    linked = {to_short_openalex_id(r) or "" for r in to_list(work.get("referenced_works"))}
    for sort in ("cited_by_count:desc", "publication_date:desc"):
        citing = read_openalex_works([f"cites:{seed_id}"], sort=sort, limit=max(1, per_seed // 2))
        linked |= {to_short_openalex_id(w.get("id")) or "" for w in citing}
    return seed_id, linked - {""}


def publish_expansion(args: argparse.Namespace) -> int:
    """Rank the union of the seeds' references and citing works by how many seeds each touches."""
    seeds_by_work: dict[str, set[str]] = {}
    seed_ids: set[str] = set()
    for seed in args.seeds:
        try:
            seed_id, linked = read_seed_links(seed, args.per_seed)
        except SourceError as err:
            publish_gap("openalex", f"expand seed {seed}", str(err))
            continue
        seed_ids.add(seed_id)
        for work_id in linked:
            seeds_by_work.setdefault(work_id, set()).add(seed_id)
    if not seed_ids:
        return 2
    threshold = max(2, math.ceil(len(seed_ids) / 3)) if len(seed_ids) > 1 else 1
    ranked = sorted(
        (w for w, s in seeds_by_work.items() if len(s) >= threshold and w not in seed_ids),
        key=lambda w: -len(seeds_by_work[w]),
    )[: args.cap]
    try:
        papers = read_openalex_batch(ranked, "expand")
    except SourceError as err:
        publish_gap("openalex", "expand batch", str(err))
        return 2
    for paper in sorted(papers, key=lambda p: -len(seeds_by_work[p["openalex_id"]])):
        linked_seeds = sorted(seeds_by_work[paper["openalex_id"]])
        publish_record(
            {
                **to_truncated_abstract(paper, args.max_abstract),
                "kind": "candidate",
                "seed_hits": len(linked_seeds),
                "linked_seeds": linked_seeds,
                "found_by": "expand:" + ",".join(linked_seeds),
            }
        )
    save_ledger_entry(
        {
            "step": "expand",
            "seeds": sorted(seed_ids),
            "threshold": threshold,
            "kept": len(ranked),
            "union": len(seeds_by_work),
        }
    )
    return 0


def read_reference_lists(openalex_ids: list[str]) -> dict[str, list[str]]:
    """Map each work id to the ids it cites, 50 works per request."""
    references: dict[str, list[str]] = {}
    short_ids = [to_short_openalex_id(i) or "" for i in openalex_ids]
    for start in range(0, len(short_ids), 50):
        params = {
            "filter": "openalex_id:" + "|".join(short_ids[start : start + 50]),
            "select": "id,referenced_works",
            "per_page": "50",
        }
        works = read_json_url("openalex", build_openalex_url("/works", params)).get("results", [])
        for work in works:
            cited = [to_short_openalex_id(r) or "" for r in to_list(work.get("referenced_works"))]
            references[to_short_openalex_id(work["id"]) or ""] = cited
    for missing_id in [i for i in short_ids if i and i not in references]:
        try:
            path = build_openalex_work_path(missing_id)
            work = read_json_url(
                "openalex", build_openalex_url(path, {"select": "referenced_works"})
            )
        except SourceError as err:
            publish_gap("openalex", f"references {missing_id}", str(err))
            continue
        cited = [to_short_openalex_id(r) or "" for r in to_list(work.get("referenced_works"))]
        references[missing_id] = cited
    return references


def resolve_openalex_ids(identifiers: list[str]) -> list[str]:
    """OpenAlex W-ids for W-ids, DOIs or arXiv ids; ids that fail become gap records."""
    resolved: list[str] = []
    for identifier in identifiers:
        if re.match(r"^W\d+$", identifier, flags=re.I):
            resolved.append(identifier.upper())
            continue
        try:
            resolved.append(to_short_openalex_id(get_openalex_work(identifier)["id"]) or "")
        except SourceError as err:
            publish_gap("openalex", f"resolve {identifier}", str(err))
    return [r for r in resolved if r]


def publish_roots(args: argparse.Namespace) -> int:
    """Older works that many of the given core papers cite: candidates for the field's roots."""
    try:
        core_ids = resolve_openalex_ids(args.core)
        references = read_reference_lists(core_ids)
    except SourceError as err:
        publish_gap("openalex", "roots", str(err))
        return 2
    citing_core: dict[str, set[str]] = {}
    for core_id, cited in references.items():
        for work_id in cited:
            citing_core.setdefault(work_id, set()).add(core_id)
    share_threshold = math.ceil(len(references) * args.min_share)
    threshold = max(2, args.min_count if args.min_count else share_threshold)
    ranked = sorted(
        (w for w, c in citing_core.items() if len(c) >= threshold),
        key=lambda w: -len(citing_core[w]),
    )
    try:
        papers = read_openalex_batch(ranked[: args.cap * 3], "roots")
    except SourceError as err:
        publish_gap("openalex", "roots batch", str(err))
        return 2
    before = args.before or "9999"
    older = [p for p in papers if (p.get("publication_date") or "9999") < before]
    older.sort(key=lambda p: (-len(citing_core[p["openalex_id"]]), -(p.get("cited_by_count") or 0)))
    for paper in older[: args.cap]:
        cited_by_core = len(citing_core[paper["openalex_id"]])
        publish_record(
            {
                **to_truncated_abstract(paper, args.max_abstract),
                "kind": "root_candidate",
                "cited_by_core": cited_by_core,
                "core_share": round(cited_by_core / len(references), 2),
            }
        )
    save_ledger_entry(
        {
            "step": "roots",
            "core": len(references),
            "threshold": threshold,
            "before": args.before,
            "kept": min(len(older), args.cap),
        }
    )
    return 0


def resolve_author_id(name_or_id: str) -> str:
    if re.match(r"^A\d+$", name_or_id, flags=re.I):
        return name_or_id.upper()
    params = {
        "search": name_or_id,
        "per_page": "1",
        "select": "id,display_name,works_count,cited_by_count,last_known_institutions",
    }
    matches = read_json_url("openalex", build_openalex_url("/authors", params)).get("results", [])
    if not matches:
        raise SourceError(f"no OpenAlex author matches {name_or_id!r}")
    institutions = [
        i.get("display_name") for i in to_list(matches[0].get("last_known_institutions"))
    ]
    publish_record(
        {
            "kind": "note",
            "note": "author resolved by name; check it is the right person",
            "author_id": to_short_openalex_id(matches[0]["id"]),
            "name": matches[0].get("display_name"),
            "institutions": institutions,
            "works_count": matches[0].get("works_count"),
        }
    )
    return to_short_openalex_id(matches[0]["id"]) or ""


def publish_author_works(args: argparse.Namespace) -> int:
    """Recent works of one author or group lead: how a researcher follows the key people."""
    sort = {"date": "publication_date:desc", "cited": "cited_by_count:desc", "relevance": None}
    try:
        author_id = resolve_author_id(args.author)
        filters = [
            f"authorships.author.id:{author_id}",
            f"from_publication_date:{args.since}" if args.since else "",
        ]
        works = read_openalex_works(
            filters, sort=sort[args.sort], limit=args.limit, search=args.query
        )
    except SourceError as err:
        publish_gap("openalex", f"author {args.author}", str(err))
        return 2
    papers = [to_paper_from_openalex(w, f"author:{author_id}") for w in works]
    publish_papers(papers, args.max_abstract)
    venue_counts = Counter(p.get("venue_class") for p in papers)
    publish_record(
        {
            "kind": "author_summary",
            "author_id": author_id,
            "works_listed": len(papers),
            "by_venue_class": dict(venue_counts),
        }
    )
    save_ledger_entry(
        {"step": "author", "author": author_id, "since": args.since, "hits": len(papers)}
    )
    return 0


def publish_groups(args: argparse.Namespace) -> int:
    """Count last authors and institutions over saved paper records (JSON lines); no network."""
    with open(args.file) as handle:
        papers = [json.loads(line) for line in handle if line.strip().startswith("{")]
    papers = [p for p in papers if p.get("kind") in ("paper", "candidate", "root_candidate")]
    lead_counts = Counter(
        (p.get("last_author"), p.get("last_author_id")) for p in papers if p.get("last_author")
    )
    institution_counts = Counter(i for p in papers for i in to_list(p.get("institutions")))
    for (name, author_id), count in lead_counts.most_common(args.top):
        if count >= 2:
            publish_record(
                {"kind": "group_lead", "name": name, "author_id": author_id, "papers": count}
            )
    for name, count in institution_counts.most_common(args.top):
        if count >= 2:
            publish_record({"kind": "group_institution", "name": name, "papers": count})
    return 0


def publish_venue(args: argparse.Namespace) -> int:
    """Best venue evidence for each id: OpenAlex locations first, then the arXiv comment."""
    exit_code = 0
    for identifier in args.ids:
        paper, errors = find_paper_anywhere(identifier, "venue")
        if paper is None:
            publish_gap("openalex", f"venue {identifier}", "; ".join(errors) or "not found")
            exit_code = 2
            continue
        is_listed = paper.get("venue_class") in ("astar", "a", "top_journal", "extra_approved")
        if not is_listed and paper.get("arxiv_id") and paper.get("source") != "arxiv":
            try:
                arxiv_paper = find_arxiv_paper(paper["arxiv_id"], "venue")
            except SourceError as err:
                publish_gap("arxiv", f"venue {identifier}", str(err))
                arxiv_paper = None
            if arxiv_paper and arxiv_paper.get("venue_acronym"):
                paper = {
                    **paper,
                    **{
                        k: arxiv_paper.get(k)
                        for k in ("venue_class", "venue_acronym", "venue_evidence", "core_rank")
                    },
                }
        publish_record(
            {
                k: paper.get(k)
                for k in (
                    "openalex_id",
                    "arxiv_id",
                    "doi",
                    "title",
                    "year",
                    "publication_date",
                    "venue_class",
                    "venue_acronym",
                    "venue_evidence",
                    "core_rank",
                )
            }
            | {"kind": "venue"}
        )
    return exit_code


GITHUB_REPO = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", flags=re.I)


def find_repo_names(texts: list[str]) -> list[str]:
    """owner/name of every GitHub repository linked in the texts, first-seen order."""
    names: list[str] = []
    for text in texts:
        for owner, name in GITHUB_REPO.findall(text or ""):
            full_name = owner + "/" + re.sub(r"(\.git|[.)\]]+)$", "", name)
            if full_name.lower() not in [n.lower() for n in names]:
                names.append(full_name)
    return names


def read_saved_fulltext(identifier: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", identifier) + ".txt"
    path = os.path.join(resolve_scratch_dir(), "fulltext", name)
    if not os.path.exists(path):
        return ""
    with open(path) as handle:
        return handle.read()


def find_project_pages(text: str) -> list[str]:
    pages = re.findall(r"https?://[a-z0-9-]+\.github\.io[^\s<>)\"']*", text or "", flags=re.I)
    return list(dict.fromkeys(pages))


def find_project_page_repos(front_text: str) -> list[str]:
    """Repositories linked from the paper's project pages (owner.github.io), where code often is."""
    names: list[str] = []
    for page_url in find_project_pages(front_text)[:2]:
        try:
            names += find_repo_names([read_text_url("web", page_url)])
        except SourceError as err:
            publish_gap("web", f"project page {page_url}", str(err))
    return names


def split_front_matter(fulltext: str) -> tuple[str, str]:
    """Split at the Related Work heading (or MAX_FRONT_MATTER_CHARS). Title, abstract and
    introduction come first, which is where authors link their own code."""
    found = re.search(
        r"\n## *(\d+\.? *)?(related work|background|preliminar)", fulltext, flags=re.I
    )
    cut = min(found.start() if found else MAX_FRONT_MATTER_CHARS, MAX_FRONT_MATTER_CHARS)
    return fulltext[:cut], fulltext[cut:]


def find_own_code_mentions(text: str) -> str:
    """The text right after phrases such as "our code is available" or "project page"."""
    return "\n".join(text[m.start() : m.end() + 250] for m in OWN_CODE_PHRASE.finditer(text))


def build_repo_candidates(paper: dict[str, Any] | None, identifier: str) -> list[tuple[str, str]]:
    """(repo, where) pairs. Links in the front matter, next to an own-code phrase, or on the project
    page are probably the paper's own code; other links in the body point to code it uses."""
    front, body = split_front_matter(read_saved_fulltext(identifier))
    front = "\n".join(
        [
            (paper or {}).get("abstract") or "",
            (paper or {}).get("arxiv_comment") or "",
            front,
            find_own_code_mentions(body),
        ]
    )
    candidates = [(n, "front_matter") for n in find_repo_names([front])]
    candidates += [(n, "project_page") for n in find_project_page_repos(front)]
    candidates += [(n, "cited_in_body") for n in find_repo_names([body])]
    unique: dict[str, tuple[str, str]] = {}
    for name, where in candidates:
        unique.setdefault(name.lower(), (name, where))
    return list(unique.values())


def read_repo_stats(full_name: str) -> dict[str, Any]:
    token = os.environ.get("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    repo = read_json_url("github", f"https://api.github.com/repos/{full_name}", headers)
    age_months = calculate_age_months((repo.get("created_at") or "")[:10])
    stars = repo.get("stargazers_count")
    return {
        "repo": repo.get("full_name"),
        "stars": stars,
        "forks": repo.get("forks_count"),
        "stars_per_month": round(stars / age_months, 1)
        if stars is not None and age_months
        else None,
        "created_at": (repo.get("created_at") or "")[:10],
        "pushed_at": (repo.get("pushed_at") or "")[:10],
        "is_archived": bool(repo.get("archived")),
        "owner_type": to_object(repo.get("owner")).get("type"),
    }


def publish_repos(args: argparse.Namespace) -> int:
    """GitHub repositories of each paper, with stars; cited repos only with --all.
    Stars show popularity, not quality; the model checks that the repo is the paper's own."""
    exit_code = 0
    for identifier in args.ids:
        paper, _ = find_paper_anywhere(identifier, "repo")
        candidates = [(u, "given") for u in to_list(args.url)] + build_repo_candidates(
            paper, identifier
        )
        shown = [c for c in candidates if args.all or c[1] != "cited_in_body"]
        if not shown:
            hint = "" if read_saved_fulltext(identifier) else "; run fulltext first"
            publish_record(
                {"kind": "note", "id": identifier, "note": "no own GitHub repository found" + hint}
            )
            continue
        for full_name, where in shown[:5]:
            try:
                stats = read_repo_stats(full_name)
            except SourceError as err:
                publish_gap("github", f"repo {full_name}", str(err))
                exit_code = 2
                continue
            publish_record({"kind": "repo", "id": identifier, "link_found_in": where, **stats})
    return exit_code


def to_text_from_html(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", page)
    # Keep link targets ("Code <https://github.com/...>"): code and project links live in hrefs.
    page = re.sub(r'(?is)<a\s[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', r"\2 <\1>", page)
    page = re.sub(r"(?i)<h[1-4][^>]*>", "\n\n## ", page)
    page = re.sub(r"(?i)</(p|div|li|h[1-4]|tr|section|figcaption)>", "\n", page)
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def read_arxiv_html(arxiv_id: str) -> str:
    page = read_text_url("web", f"https://arxiv.org/html/{to_versioned_arxiv_id(arxiv_id)}")
    if "ltx_document" not in page and "ltx_page" not in page:
        raise SourceError("no LaTeXML HTML rendering")
    return to_text_from_html(page)


def read_pdf_text(pdf_url: str) -> str:
    if not shutil.which("pdftotext"):
        raise SourceError("pdftotext not installed")
    pdf_path = os.path.join(resolve_scratch_dir(), "fulltext", "download.pdf")
    with open(pdf_path, "wb") as handle:
        handle.write(read_url("web", pdf_url))
    try:
        converted = subprocess.run(
            ["pdftotext", "-layout", pdf_path, "-"], capture_output=True, timeout=120, check=False
        )
    except subprocess.TimeoutExpired as err:
        raise SourceError("pdftotext timed out") from err
    return converted.stdout.decode("utf-8", "replace")


def to_versioned_arxiv_id(arxiv_id: str) -> str:
    """Under LIT_UNTIL, the first version: later versions may add work done after the cutoff."""
    bare = to_bare_arxiv_id(arxiv_id)
    return f"{bare}v1" if resolve_until() else bare


def resolve_fulltext_locations(identifier: str) -> tuple[str | None, str | None]:
    """Return (arXiv id, open PDF URL) for an id; OpenAlex supplies both for non-arXiv ids."""
    until = resolve_until()
    if is_arxiv_id(identifier):
        arxiv_id = to_bare_arxiv_id(identifier)
        if until and to_time_capped_record({"arxiv_id": arxiv_id}, until) is None:
            raise SourceError("after LIT_UNTIL")
        return arxiv_id, f"https://arxiv.org/pdf/{to_versioned_arxiv_id(arxiv_id)}"
    paper = to_paper_from_openalex(get_openalex_work(identifier), "fulltext")
    if until and to_time_capped_record(paper, until) is None:
        raise SourceError("after LIT_UNTIL")
    arxiv_id = paper.get("arxiv_id")
    arxiv_pdf = f"https://arxiv.org/pdf/{to_versioned_arxiv_id(arxiv_id)}" if arxiv_id else None
    return arxiv_id, (arxiv_pdf if until else None) or paper.get("oa_pdf_url") or arxiv_pdf


def read_fulltext(identifier: str) -> tuple[str, str, list[str]]:
    """Try arXiv HTML, then the open PDF; return (text, how it was read, errors met)."""
    errors: list[str] = []
    try:
        arxiv_id, pdf_url = resolve_fulltext_locations(identifier)
    except SourceError as err:
        return "", "", [f"openalex: {err}"]
    if arxiv_id:
        try:
            return read_arxiv_html(arxiv_id), "arxiv_html", errors
        except SourceError as err:
            errors.append(f"arxiv html: {err}")
    if not pdf_url:
        return "", "", errors + ["no open PDF location"]
    try:
        return read_pdf_text(pdf_url), "pdf", errors
    except SourceError as err:
        return "", "", errors + [f"pdf: {err}"]


def find_section_headings(text: str, via: str) -> list[str]:
    if via == "arxiv_html":
        return re.findall(r"(?m)^## (.{3,90})$", text)[:40]
    return re.findall(r"(?m)^\s*(\d{1,2}(?:\.\d)?\s+[A-Z][A-Za-z ,:-]{2,60})\s*$", text)[:40]


def save_fulltext(args: argparse.Namespace) -> int:
    """Save open full text to scratch; print its path and headings for reading with grep/sed."""
    text, via, errors = read_fulltext(args.id)
    if len(text) < 2000:
        publish_gap(
            "fulltext", f"fulltext {args.id}", "; ".join(errors) or "text too short to be a paper"
        )
        return 2
    path = os.path.join(
        resolve_scratch_dir(), "fulltext", re.sub(r"[^A-Za-z0-9._-]+", "_", args.id) + ".txt"
    )
    with open(path, "w") as handle:
        handle.write(text)
    publish_record(
        {
            "kind": "fulltext",
            "id": args.id,
            "via": via,
            "path": path,
            "chars": len(text),
            "sections": find_section_headings(text, via),
        }
    )
    return 0


def find_crossref_record(doi: str) -> dict[str, Any]:
    work = read_json_url("crossref", f"{CROSSREF}/{urllib.parse.quote(doi)}").get("message", {})
    issued = (to_object(work.get("issued")).get("date-parts") or [[None]])[0][0]
    return {
        "title": (work.get("title") or [""])[0],
        "year": issued,
        "source": "crossref",
        "authors": [a.get("family", "") for a in to_list(work.get("author"))],
    }


def find_records_for_verification(identifier: str) -> tuple[list[dict[str, Any]], list[str]]:
    """All records an id resolves to. OpenAlex may merge a preprint into its published version,
    so arXiv ids are also looked up on arXiv, and DOIs missing from OpenAlex on Crossref."""
    errors: list[str] = []
    records: list[dict[str, Any]] = []
    try:
        records.append(to_paper_from_openalex(get_openalex_work(identifier), "verify"))
    except SourceError as err:
        errors.append(f"openalex: {err}")
    if is_arxiv_id(identifier):
        try:
            records += [p for p in [find_arxiv_paper(identifier, "verify")] if p is not None]
        except SourceError as err:
            errors.append(f"arxiv: {err}")
    is_doi = bool(re.match(r"^(doi:)?10\.", identifier, flags=re.I))
    if records or not is_doi:
        return records, errors
    try:
        return [find_crossref_record(to_bare_doi(identifier) or "")], errors
    except SourceError as err:
        return [], errors + [f"crossref: {err}"]


def is_author_match(claimed_author: str | None, authors: list[str]) -> bool:
    if not claimed_author:
        return True
    surname = to_normal_title(claimed_author).split()[-1:]
    return bool(surname) and any(surname[0] in to_normal_title(a) for a in authors)


def is_year_match(claimed_year: Any, found_year: Any) -> bool:
    return (
        claimed_year is None or found_year is None or abs(int(claimed_year) - int(found_year)) <= 1
    )


def build_match(claimed: dict[str, Any], found: dict[str, Any]) -> dict[str, Any]:
    claimed_title = claimed.get("title") or ""
    similarity = (
        calculate_title_similarity(claimed_title, found.get("title", "")) if claimed_title else None
    )
    is_title_ok = similarity is None or similarity >= TITLE_MATCH
    is_year_ok = is_year_match(claimed.get("year"), found.get("year"))
    is_author_ok = is_author_match(claimed.get("author"), found.get("authors") or [])
    is_verified = is_title_ok and is_year_ok and is_author_ok
    return {
        "kind": "verdict",
        "id": str(claimed.get("id", "")),
        "verdict": "verified" if is_verified else "mismatch",
        "title_found": found.get("title"),
        "year_found": found.get("year"),
        "date_found": found.get("publication_date"),
        "source": found.get("source"),
        "is_retracted": found.get("is_retracted", False),
        "title_similarity": None if similarity is None else round(similarity, 3),
        "year_ok": is_year_ok,
        "author_ok": is_author_ok,
    }


def build_verdict(claimed: dict[str, Any]) -> dict[str, Any]:
    """Resolve an id; compare title, year and first-author surname. One index's miss is no fake."""
    identifier = str(claimed.get("id", ""))
    records, errors = find_records_for_verification(identifier)
    if not records:
        was_missing_everywhere = bool(errors) and all("404" in e for e in errors)
        return {
            "kind": "verdict",
            "id": identifier,
            "verdict": "not_found" if was_missing_everywhere else "unchecked",
            "tried": errors,
        }
    matches = [build_match(claimed, r) for r in records]
    return max(matches, key=lambda m: (m["verdict"] == "verified", m["title_similarity"] or 0))


def publish_verdicts(args: argparse.Namespace) -> int:
    if args.file:
        with open(args.file) as handle:
            claimed_papers = json.load(handle)
    else:
        claimed_papers = [
            {"id": args.id, "title": args.title, "year": args.year, "author": args.author}
        ]
    verdicts = [build_verdict(c) for c in claimed_papers]
    for verdict in verdicts:
        publish_record(verdict)
    counts = Counter(v["verdict"] for v in verdicts)
    publish_record({"kind": "verify_summary", **counts})
    return 0 if set(counts) <= {"verified"} else 1


# --------------------------------------------------------------------------------------------- CLI


def add_abstract_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-abstract", type=int, default=1500, help="truncate abstracts (0 = full)"
    )
    parser.add_argument(
        "--brief",
        action="store_true",
        help="ids, title, year, venue and citations only (title scan)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lit.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)

    search = commands.add_parser("search", help="keyword search on one source")
    search.add_argument("--source", choices=["openalex", "arxiv", "s2"], default="openalex")
    search.add_argument("--query", required=True, help='3-6 words, one concept; "quote" phrases')
    search.add_argument("--qid", help="query id from your plan, e.g. Q3; written to the ledger")
    search.add_argument("--kind", choices=QUERY_KINDS, help="query category; written to the ledger")
    search.add_argument("--sort", choices=["relevance", "cited", "date"], default="relevance")
    search.add_argument("--since", help="YYYY-MM-DD lower bound on publication date")
    search.add_argument("--until", help="YYYY-MM-DD upper bound (OpenAlex only)")
    search.add_argument("--category", help="arXiv category filter, e.g. cs.LG")
    search.add_argument(
        "--types",
        default="article|preprint|review",
        help="OpenAlex work types, |-separated ('' = all)",
    )
    search.add_argument("--limit", type=int, default=25)
    search.add_argument(
        "--arxiv-only",
        action="store_true",
        help="OpenAlex only: works with an arXiv copy (the fallback when the arXiv API is down)",
    )
    search.add_argument(
        "--venues",
        help="OpenAlex only: 'astar', 'top', a field (cv, ml, ai...) or acronyms CVPR,ICCV",
    )
    add_abstract_option(search)
    search.set_defaults(handler=publish_search)

    get = commands.add_parser("get", help="records by id: W..., DOI or arXiv id")
    get.add_argument("ids", nargs="+")
    add_abstract_option(get)
    get.set_defaults(handler=publish_papers_by_id)

    refs = commands.add_parser("refs", help="works a paper cites (backward), most cited first")
    refs.add_argument("id")
    refs.add_argument("--limit", type=int, default=100)
    add_abstract_option(refs)
    refs.set_defaults(handler=publish_references)

    cited_by = commands.add_parser("cited-by", help="works citing a paper (forward), newest first")
    cited_by.add_argument("id")
    cited_by.add_argument("--since", help="YYYY-MM-DD")
    cited_by.add_argument("--query", help="optional search within the citing works")
    cited_by.add_argument("--sort", choices=["date", "cited", "relevance"], default="date")
    cited_by.add_argument("--limit", type=int, default=50)
    add_abstract_option(cited_by)
    cited_by.set_defaults(handler=publish_citing_works)

    expand = commands.add_parser("expand", help="co-occurrence expansion over several seeds")
    expand.add_argument("seeds", nargs="+")
    expand.add_argument("--per-seed", type=int, default=100, help="citing works fetched per seed")
    expand.add_argument("--cap", type=int, default=12)
    add_abstract_option(expand)
    expand.set_defaults(handler=publish_expansion)

    roots = commands.add_parser(
        "roots", help="works cited by many core papers (older ones with --before)"
    )
    roots.add_argument("core", nargs="+", help="ids of the core papers")
    roots.add_argument("--before", help="YYYY-MM-DD; only works published earlier (default: any)")
    roots.add_argument(
        "--min-count", type=int, help="cited by at least this many core papers (overrides share)"
    )
    roots.add_argument(
        "--min-share", type=float, default=0.25, help="share of core papers citing it"
    )
    roots.add_argument("--cap", type=int, default=12)
    add_abstract_option(roots)
    roots.set_defaults(handler=publish_roots)

    author = commands.add_parser(
        "author", help="recent works of one author (OpenAlex A-id or name)"
    )
    author.add_argument("author")
    author.add_argument("--since", help="YYYY-MM-DD")
    author.add_argument("--query", help="optional search within the author's works")
    author.add_argument("--sort", choices=["date", "cited", "relevance"], default="date")
    author.add_argument("--limit", type=int, default=25)
    add_abstract_option(author)
    author.set_defaults(handler=publish_author_works)

    groups = commands.add_parser("groups", help="recurring group leads and institutions in a file")
    groups.add_argument("file", help="JSON lines saved from other commands")
    groups.add_argument("--top", type=int, default=15)
    groups.set_defaults(handler=publish_groups)

    venue = commands.add_parser("venue", help="venue evidence for ids (locations, arXiv comment)")
    venue.add_argument("ids", nargs="+")
    venue.set_defaults(handler=publish_venue)

    repo = commands.add_parser("repo", help="GitHub repositories linked from papers, with stars")
    repo.add_argument("ids", nargs="+")
    repo.add_argument("--url", action="append", help="owner/name to check directly (repeatable)")
    repo.add_argument("--all", action="store_true", help="also list repos cited in the body")
    repo.set_defaults(handler=publish_repos)

    fulltext = commands.add_parser("fulltext", help="save open full text and list its sections")
    fulltext.add_argument("id")
    fulltext.set_defaults(handler=save_fulltext)

    verify = commands.add_parser("verify", help="check ids resolve and match title/year/author")
    verify.add_argument("--id")
    verify.add_argument("--title")
    verify.add_argument("--year", type=int)
    verify.add_argument("--author", help="first author's surname")
    verify.add_argument("--file", help='JSON list of {"id", "title", "year", "author"}')
    verify.set_defaults(handler=publish_verdicts)

    batch = commands.add_parser("batch", help="run a JSON list of commands; one deduped table")
    batch.add_argument(
        "file", help='JSON list of argument lists, e.g. [["search", "--query", "x"]]'
    )
    batch.set_defaults(handler=publish_batch)

    pool = commands.add_parser("pool", help="the must-screen pool (only grows; see SKILL.md)")
    pool.add_argument("--core", nargs="*", help="ids of every core paper kept so far")
    pool.add_argument("--intake", nargs="*", help="ids of the intake papers")
    pool.add_argument("--terms", help='JSON file {"A1": ["two-word phrase", ...], ...}')
    pool.add_argument("--min-count", type=int, default=3)
    pool.add_argument(
        "--min-share", type=float, default=0.0, help="and at least this share of the core papers"
    )
    pool.add_argument("--max-term-matches", type=int, default=40)
    pool.set_defaults(handler=publish_pool)

    core_rank = commands.add_parser("core-rank", help="CORE ICORE2026 rank of a conference")
    core_rank.add_argument("name", help="acronym or name, e.g. DAC or 'Design Automation'")
    core_rank.set_defaults(handler=publish_core_ranks)

    usage = commands.add_parser("usage", help="requests, cache hits, budget left, open breakers")
    usage.set_defaults(handler=publish_usage)
    return parser


def to_table_row(record: dict[str, Any], sources: list[str]) -> str:
    """One compact line per paper for title screening."""
    venue = " ".join(
        str(record.get(k)) for k in ("venue_class", "venue_acronym", "core_rank") if record.get(k)
    )
    paper_id = record.get("openalex_id") or record.get("arxiv_id") or record.get("doi")
    return (
        f"{paper_id} | {record.get('year')} | {venue} | {record.get('cited_by_count') or 0} cites"
        f" | {str(record.get('title') or '')[:110]} | {','.join(sources)}"
    )


def publish_batch(args: argparse.Namespace) -> int:
    """Run many lit.py commands in one call; save each one's records, print one deduped table.

    The batch file is a JSON list of argument lists, e.g. [["search", "--query", "x", "--qid",
    "Q1"]]. Full records go to <scratch>/batch/<n>.jsonl; the table shows each paper once."""
    with open(args.file) as handle:
        commands = [[str(a) for a in to_list(c)] for c in to_list(json.load(handle))]
    out_dir = os.path.join(resolve_scratch_dir(), "batch")
    os.makedirs(out_dir, exist_ok=True)
    first_seen: dict[str, dict[str, Any]] = {}
    sources: dict[str, list[str]] = {}
    for index, command in enumerate(commands, start=1):
        if command[:1] == ["batch"]:
            continue
        label = command[command.index("--qid") + 1] if "--qid" in command else f"#{index}"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            try:
                main(command)
            except SystemExit:
                print(json.dumps({"kind": "gap", "query_or_step": label, "error": "bad arguments"}))
        lines = buffer.getvalue().splitlines()
        with open(os.path.join(out_dir, f"{index:03d}.jsonl"), "w") as handle:
            handle.write("\n".join(lines) + "\n")
        records = [json.loads(line) for line in lines if line.startswith("{")]
        papers = [r for r in records if r.get("kind") in SEEN_KINDS]
        print(f"# {label} {' '.join(command[:1])}: {len(papers)} papers -> batch/{index:03d}.jsonl")
        for record in records:
            if record.get("kind") in ("gap", "note"):
                print("# " + json.dumps(record, ensure_ascii=False))
        for paper in papers:
            key = str(paper.get("dedup_key") or paper.get("openalex_id") or paper.get("title"))
            first_seen.setdefault(key, paper)
            sources.setdefault(key, []).append(label)
    for key, paper in first_seen.items():
        print(to_table_row(paper, sources[key]))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "brief", False):
        args.max_abstract = -1
    if args.command == "verify" and not (args.file or args.id):
        print("verify needs --id or --file", file=sys.stderr)
        return 1
    exit_code = int(args.handler(args))
    if HIDDEN_AFTER_UNTIL:
        note = f"{len(HIDDEN_AFTER_UNTIL)} records dated after LIT_UNTIL were not printed"
        print(json.dumps({"kind": "note", "note": note}), flush=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
