"""Check what the user filled in, before any worker runs. Standard library only.

`--kind form` checks the intake form; `--kind taste` checks the optional taste answers. The control
plane runs it on every submission and shows `display` to the user until `is_valid`.
Usage: python check_input.py <file.json> [--kind form|taste] [--today YYYY-MM-DD]
Prints the report as JSON. Exit codes: 0 valid, 1 invalid, 2 malformed input.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any, TypeGuard

Json = dict[str, Any]
RANKS_PATH = Path(__file__).resolve().parent / "core_ranks.json"
TASTES_PATH = Path(__file__).resolve().parent / "venue_tastes.json"
FOR_FIELDS = {
    "4602": "ai",
    "4603": "cv",
    "4604": "security",
    "4605": "data",
    "4606": "systems",
    "4607": "graphics",
    "4608": "hci",
    "4611": "ml",
    "4612": "se_pl",
    "4613": "theory",
}
MAX_TASTE_ITEMS, MAX_TASTE_TEXT, MAX_TASTE_MODELS = 5, 300, 3
TARGET_RANKS = ("A*", "A", "B")
ALIASES = {"nips": "neurips"}
MIN_WORDS, MAX_WORDS = 6, 60
MAX_PAPERS = 10
MAX_DESCRIPTION = 500
YEARS_AHEAD = 2
PAPER_PATTERNS = (
    r"10\.\d{4,9}/\S+",
    r"(arxiv:)?\d{4}\.\d{4,5}(v\d+)?",
    r"[a-z\-]+(\.[a-z]{2})?/\d{7}(v\d+)?",
    r"w\d+",
    r"https?://\S+",
)
LOCATION_PATTERN = r"(https?://|git@)\S+"


def is_json_object(value: Any) -> TypeGuard[Json]:
    return isinstance(value, dict)


def is_any_list(value: Any) -> TypeGuard[list[Any]]:
    return isinstance(value, list)


def is_text_list(value: Any) -> TypeGuard[list[str]]:
    return is_any_list(value) and all(isinstance(entry, str) for entry in value)


def to_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def to_title_key(title: str) -> str:
    return to_key(re.sub(r"\(.*?\)", "", title))


def read_conferences() -> list[Json]:
    with open(RANKS_PATH) as handle:
        return json.load(handle)["conferences"]


def read_venue_tastes() -> Json:
    with open(TASTES_PATH) as handle:
        return json.load(handle)


def resolve_taste_cluster(conference: Json, tastes: Json) -> str:
    """The cluster naming the acronym, else the one for the first CORE field, else general."""
    acronym = conference["acronym"].casefold()
    for cluster_id, cluster in tastes["clusters"].items():
        if acronym in {a.casefold() for a in cluster["acronyms"]}:
            return cluster_id
    fields = [FOR_FIELDS[c] for c in conference.get("for_codes", []) if c in FOR_FIELDS]
    if not fields:
        return "general"
    return tastes["field_fallback"].get(fields[0], "general")


def build_check(field: str, status: str, message: str) -> Json:
    return {"field": field, "status": status, "message": message}


def build_question_checks(question: Any) -> list[Json]:
    field = "research_question"
    if not isinstance(question, str) or not question.strip():
        return [build_check(field, "error", "Enter your research question. It is required.")]
    text = question.strip()
    words = len(text.split())
    errors: list[str] = []
    if re.fullmatch(r"(https?://|/|\./)\S*", text):
        errors.append("This looks like a link or a path. Write the question itself in words.")
    if words < MIN_WORDS:
        errors.append(
            f"It has {words} words. A topic such as 'world models for RL' is not a question: "
            "say what you want to find out, about what, and how you would know."
        )
    if words > MAX_WORDS:
        errors.append(f"It has {words} words. Keep one question within {MAX_WORDS} words.")
    if not text.endswith("?") or text.count("?") != 1:
        errors.append("Write exactly one question, ending with a single '?'.")
    if errors:
        return [build_check(field, "error", message) for message in errors]
    return [build_check(field, "ok", "Format accepted; the content is checked next.")]


def find_venue_matches(name: str, conferences: list[Json]) -> list[Json]:
    key = to_key(name)
    key = ALIASES.get(key, key)
    by_acronym = [c for c in conferences if to_key(c["acronym"]) == key]
    if by_acronym:
        return by_acronym
    return [c for c in conferences if key in (to_key(c["title"]), to_title_key(c["title"])) and key]


def build_venue_suggestions(name: str, conferences: list[Json]) -> list[str]:
    targets = {c["acronym"]: c for c in conferences if c["rank"] in TARGET_RANKS and c["acronym"]}
    key = to_key(name)
    scored = [
        (sorted(key) == sorted(to_key(a)), difflib.SequenceMatcher(None, key, to_key(a)).ratio(), a)
        for a in targets
    ]
    close = [
        a for is_anagram, ratio, a in sorted(scored, reverse=True) if is_anagram or ratio >= 0.6
    ]
    return [f"{a} ({targets[a]['title']}, CORE {targets[a]['rank']})" for a in close[:3]]


def to_venue_record(conference: Json, year: int) -> Json:
    return {
        "acronym": conference["acronym"],
        "title": conference["title"],
        "year": year,
        "tier": conference["rank"],
        "fields": conference["fields"],
        "taste_cluster": resolve_taste_cluster(conference, read_venue_tastes()),
        "source": "CORE ICORE2026",
    }


def resolve_venue_name(venue: Json) -> tuple[str, Any]:
    """Split 'ICLR 2027' typed into the name box into name and year."""
    name = str(venue.get("name") or "").strip()
    found = re.fullmatch(r"(.+?)\s*'?(\d{4})", name)
    if found and venue.get("year") in (None, ""):
        return found.group(1), int(found.group(2))
    return (found.group(1) if found else name), venue.get("year")


def build_year_checks(year: Any, today: datetime.date) -> list[Json]:
    last = today.year + YEARS_AHEAD
    if not isinstance(year, int) or not today.year <= year <= last:
        message = f"Enter the edition you will submit to, a year from {today.year} to {last}."
        return [build_check("venue.year", "error", message)]
    return []


def build_rank_check(conference: Json) -> Json:
    name, rank = conference["acronym"] or conference["title"], conference["rank"]
    if rank in TARGET_RANKS:
        return build_check("venue", "ok", f"{name}: {conference['title']}, CORE {rank}.")
    if rank == "C":
        message = f"{name} is ranked C in CORE. ARF targets only B, A or A* conferences."
    else:
        message = f"{name} has CORE rank '{rank}', not B, A or A*. Pick an international B+ venue."
    return build_check("venue", "error", message)


def build_venue_checks(
    venue: Any, conferences: list[Json], today: datetime.date
) -> tuple[list[Json], Json | None]:
    """(checks, venue record or None)."""
    if not is_json_object(venue) or not str(venue.get("name") or "").strip():
        message = "Enter the conference you want to submit to, e.g. ICLR, and its year. Required."
        return [build_check("venue", "error", message)], None
    name, year = resolve_venue_name(venue)
    checks = build_year_checks(year, today)
    matches = find_venue_matches(name, conferences)
    if not matches and "workshop" in name.casefold():
        message = "Workshops are not targets. Enter a CORE B, A or A* conference."
        return [build_check("venue", "error", message), *checks], None
    if not matches:
        hints = build_venue_suggestions(name, conferences)
        hint = f" Did you mean: {'; '.join(hints)}?" if hints else ""
        message = f"'{name}' is not a conference in CORE ICORE2026.{hint} Journals are not targets."
        return [build_check("venue", "error", message), *checks], None
    if len(matches) > 1:
        titles = "; ".join(f"{c['title']} (CORE {c['rank']})" for c in matches)
        message = f"'{name}' names several conferences: {titles}. Enter the full title."
        return [build_check("venue", "error", message), *checks], None
    rank_check = build_rank_check(matches[0])
    if rank_check["status"] != "ok" or checks:
        return [rank_check, *checks], None
    return [rank_check], to_venue_record(matches[0], year)


def is_paper_reference(reference: str, form_dir: Path) -> bool:
    text = reference.strip()
    if text.casefold().endswith(".pdf") and not re.match(r"https?://", text):
        return (form_dir / text).is_file()
    return any(re.fullmatch(p, text, flags=re.IGNORECASE) for p in PAPER_PATTERNS)


def build_paper_checks(papers: Any, form_dir: Path) -> list[Json]:
    field = "reference_papers"
    if papers in (None, []):
        return []
    if not is_text_list(papers):
        return [build_check(field, "error", "Give reference papers as a list of identifiers.")]
    checks: list[Json] = []
    if len(papers) > MAX_PAPERS:
        checks.append(build_check(field, "error", f"At most {MAX_PAPERS} reference papers."))
    if len({p.strip().casefold() for p in papers}) < len(papers):
        checks.append(build_check(field, "error", "Remove the duplicate reference papers."))
    for paper in papers:
        if not is_paper_reference(paper, form_dir):
            message = (
                f"'{paper}' is not a DOI, an arXiv id, an OpenAlex id, a link, or a PDF file "
                "next to the form. Fix it or remove it."
            )
            checks.append(build_check(field, "error", message))
    return checks


def build_material_checks(field: str, material: Any, form_dir: Path) -> list[Json]:
    if material is None:
        return []
    if not is_json_object(material) or not str(material.get("location") or "").strip():
        return [build_check(field, "error", f"Give the {field} location, or leave {field} empty.")]
    location = str(material["location"]).strip()
    checks: list[Json] = []
    if not re.fullmatch(LOCATION_PATTERN, location) and not (form_dir / location).exists():
        message = (
            f"The {field} at '{location}' was not found. Give a path next to the form or a URL."
        )
        checks.append(build_check(field, "error", message))
    if len(str(material.get("description") or "")) > MAX_DESCRIPTION:
        message = f"Keep the {field} description within {MAX_DESCRIPTION} characters."
        checks.append(build_check(field, "error", message))
    return checks


def to_display(checks: list[Json], is_valid: bool) -> str:
    if is_valid:
        return "Form accepted. Next: intake checks whether the research question is well posed."
    lines = ["Please fix the following, then submit the form again:"]
    lines += [f"- {c['field']}: {c['message']}" for c in checks if c["status"] == "error"]
    return "\n".join(lines)


def build_report(form: Json, *, form_dir: Path, today: datetime.date) -> Json:
    conferences = read_conferences()
    venue_checks, venue = build_venue_checks(form.get("venue"), conferences, today)
    checks = (
        build_question_checks(form.get("research_question"))
        + venue_checks
        + build_paper_checks(form.get("reference_papers"), form_dir)
        + build_material_checks("dataset", form.get("dataset"), form_dir)
        + build_material_checks("code", form.get("code"), form_dir)
    )
    is_valid = all(c["status"] != "error" for c in checks)
    return {
        "is_valid": is_valid,
        "checks": checks,
        "venue": venue,
        "display": to_display(checks, is_valid),
    }


def build_text_list_checks(field: str, entries: Any) -> list[Json]:
    if entries in (None, "", []):
        return []
    if isinstance(entries, str):
        entries = [entries]
    if not is_text_list(entries):
        return [build_check(field, "error", "Write each point as a short sentence.")]
    if len(entries) > MAX_TASTE_ITEMS or any(len(e) > MAX_TASTE_TEXT for e in entries):
        message = f"At most {MAX_TASTE_ITEMS} points, each within {MAX_TASTE_TEXT} characters."
        return [build_check(field, "error", message)]
    return []


def build_model_checks(field: str, models: Any, *, needs_paper: bool) -> list[Json]:
    if models in (None, []):
        return []
    if not is_any_list(models) or len(models) > MAX_TASTE_MODELS:
        return [build_check(field, "error", f"Give at most {MAX_TASTE_MODELS} entries.")]
    checks: list[Json] = []
    for model in models:
        entry: Json = model if is_json_object(model) else {}
        paper = str(entry.get("paper") or "").strip()
        researcher = str(entry.get("researcher") or "").strip()
        if paper and not any(re.fullmatch(p, paper, flags=re.IGNORECASE) for p in PAPER_PATTERNS):
            message = f"'{paper}' is not a DOI, an arXiv id, an OpenAlex id or a link."
            checks.append(build_check(field, "error", message))
        if needs_paper and not paper:
            checks.append(build_check(field, "error", "Name the paper by DOI, arXiv id or link."))
        if not needs_paper and not (paper or researcher):
            checks.append(build_check(field, "error", "Name a researcher, a paper, or both."))
        if not str(entry.get("what_to_emulate") or "").strip():
            message = "Say in one sentence what you like about it."
            checks.append(build_check(field, "error", message))
    return checks


def is_taste_empty(taste: Json) -> bool:
    keys = ("deprioritized", "preferred", "contribution_models", "writing_models")
    return not any(taste.get(k) for k in keys)


def build_taste_report(taste: Json) -> Json:
    """All taste answers are optional; empty answers mean the user has no specific taste."""
    checks = (
        build_text_list_checks("deprioritized", taste.get("deprioritized"))
        + build_text_list_checks("preferred", taste.get("preferred"))
        + build_model_checks(
            "contribution_models", taste.get("contribution_models"), needs_paper=True
        )
        + build_model_checks("writing_models", taste.get("writing_models"), needs_paper=False)
    )
    is_valid = not checks
    is_empty = is_taste_empty(taste)
    display = to_display(checks, is_valid)
    if is_valid:
        display = "No specific taste recorded." if is_empty else "Taste answers accepted."
    return {"is_valid": is_valid, "is_empty": is_empty, "checks": checks, "display": display}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("form")
    parser.add_argument("--kind", choices=("form", "taste"), default="form")
    parser.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
    args = parser.parse_args(argv)
    try:
        with open(args.form) as handle:
            form = json.load(handle)
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read the form: {err}"}))
        return 2
    if not is_json_object(form):
        print(json.dumps({"error": "the form is not a JSON object"}))
        return 2
    if args.kind == "taste":
        report = build_taste_report(form)
    else:
        report = build_report(form, form_dir=Path(args.form).resolve().parent, today=args.today)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["is_valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
