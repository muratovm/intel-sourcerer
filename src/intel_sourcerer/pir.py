"""Priority intelligence requirements: load PIRs from TOML and match article titles and summaries against them.

A PIR matches when the title or feed summary holds at least one term from every required group.
Matching is deterministic keyword rules; each match carries the terms that caused it.
"""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
import sys
import tomllib

from bs4 import BeautifulSoup

MAX_TERM = 80
MAX_PIRS = 50


@dataclass(frozen=True)
class Term:
    text: str
    pattern: re.Pattern
    # Literal text any match must contain (casefolded), so most terms are ruled out by a fast substring check.
    needle: str | None = None


@dataclass(frozen=True)
class Pir:
    id: str
    question: str
    priority: int
    name: str
    require: dict[str, tuple[Term, ...]]
    boost: tuple[Term, ...] = ()
    exclude: tuple[Term, ...] = ()
    enabled: bool = True
    title_only: bool = False


@dataclass(frozen=True)
class Hit:
    term: str  # configured term, e.g. "ransom*"
    found: str  # text that matched, e.g. "Ransomware"
    field: str  # "title" or "summary"
    span: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class PirResult:
    pir: Pir
    hits: dict[str, Hit]
    missing: tuple[str, ...]
    boosts: tuple[Hit, ...]
    excluded_by: Hit | None

    @property
    def matched(self):
        return not self.missing and self.excluded_by is None

    @property
    def score(self):
        # A title hit is stronger evidence than a summary hit.
        return sum(2 if hit.field == "title" else 1 for hit in self.hits.values()) + len(self.boosts)

    def reason(self):
        return f"{self.pir.id}: {self.evidence()}"

    def evidence(self):
        parts = [f"{group}={hit.found.lower()}" + ("" if hit.field == "title" else " (summary)") for group, hit in self.hits.items()]
        if self.boosts:
            parts.append("boost: " + ", ".join(hit.found.lower() for hit in self.boosts))
        if self.missing:
            parts.append("missing: " + ", ".join(self.missing))
        return " · ".join(parts)


def compile_term(raw):
    """Whole word (plural allowed) by default; a trailing * makes it a prefix; spaces match any whitespace."""
    if not isinstance(raw, str):
        raise ValueError("Each PIR term must be a string.")
    if raw.startswith("re:"):
        # Escape hatch for families of names (APT28, TA584, UNC6671); the caller owns the pattern.
        try:
            return Term(raw, re.compile(rf"(?<!\w)(?:{raw[3:]})(?!\w)", re.I))  # no needle: any regex
        except re.error as exc:
            raise ValueError(f"Invalid PIR regex {raw!r}: {exc}") from exc
    text = " ".join(raw.split()).lower()
    prefix = text.endswith("*")
    body = text[:-1].rstrip() if prefix else text
    if not body or len(text) > MAX_TERM or not text.isprintable() or "*" in body:
        raise ValueError(f"Invalid PIR term {raw!r}: use 1–{MAX_TERM} characters, with * only at the end.")
    core = r"\s+".join(re.escape(word) for word in body.split(" "))
    tail = r"\w*" if prefix else r"(?:s|es)?(?!\w)"
    first_word = body.split(" ")[0]
    return Term(text, re.compile(rf"(?<!\w){core}{tail}", re.I), first_word.casefold() if first_word.isascii() else None)


def _terms(values, label):
    if not isinstance(values, list) or not values:
        raise ValueError(f"{label} must be a non-empty list of terms.")
    return tuple(compile_term(value) for value in values)


def parse_pirs(data):
    if data.get("schema_version", 1) != 1:
        raise ValueError("Unsupported pir.toml schema_version; expected 1.")
    entries = data.get("pir", [])
    if not isinstance(entries, list) or len(entries) > MAX_PIRS:
        raise ValueError(f"pir.toml must hold up to {MAX_PIRS} [[pir]] entries.")
    pirs, seen = [], set()
    for entry in entries:
        pir_id = str(entry.get("id", "")).strip()
        if not pir_id or pir_id in seen:
            raise ValueError(f"Each PIR needs a unique id (got {pir_id!r}).")
        seen.add(pir_id)
        question = str(entry.get("question", "")).strip()
        if not question:
            raise ValueError(f"{pir_id}: question is required.")
        priority = entry.get("priority", 3)
        if not isinstance(priority, int) or not 1 <= priority <= 5:
            raise ValueError(f"{pir_id}: priority must be a whole number from 1 to 5.")
        require = entry.get("require")
        if not isinstance(require, dict) or not require:
            raise ValueError(f"{pir_id}: [pir.require] needs at least one term group.")
        pirs.append(Pir(
            id=pir_id,
            question=question,
            priority=priority,
            name=str(entry.get("name", "")).strip() or pir_id,
            require={group: _terms(values, f"{pir_id} require.{group}") for group, values in require.items()},
            boost=_terms(entry["boost"], f"{pir_id} boost") if entry.get("boost") else (),
            exclude=_terms(entry["exclude"], f"{pir_id} exclude") if entry.get("exclude") else (),
            enabled=bool(entry.get("enabled", True)),
            title_only=bool(entry.get("title_only", False)),
        ))
    return pirs


def load_pirs(path):
    with Path(path).open("rb") as handle:
        return parse_pirs(tomllib.load(handle))


_ACTIVE = {"key": None, "pirs": []}


def pir_config_path():
    """INTEL_PIR_CONFIG, else config/pir.toml beside the working directory (where sources.toml lives)."""
    return Path(os.environ.get("INTEL_PIR_CONFIG") or "config/pir.toml")


def active_pirs():
    """Enabled PIRs, reloaded when the file changes; a missing or broken file means no PIRs, never a broken page."""
    path = pir_config_path()
    try:
        key = (str(path.resolve()), path.stat().st_mtime_ns)
    except OSError:
        return []
    if _ACTIVE["key"] != key:
        try:
            pirs = [pir for pir in load_pirs(path) if pir.enabled]
        except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
            print(f"intel-sourcerer: ignoring {path}: {exc}", file=sys.stderr)
            pirs = []
        _ACTIVE.update(key=key, pirs=pirs)
    return _ACTIVE["pirs"]


def summary_text(summary):
    if not summary:
        return ""
    text = BeautifulSoup(summary, "html.parser").get_text(" ", strip=True) if "<" in summary else summary
    return " ".join(text.split())


def _first_hit(terms, fields, used=()):
    """First term found, title before summary; skips text another group already claimed."""
    for field, text, folded in fields:
        for term in terms:
            if term.needle is not None and term.needle not in folded:
                continue  # the regex needs this literal text, so it can't match here
            for found in term.pattern.finditer(text):
                span = found.span()
                if not any(f == field and s < span[1] and span[0] < e for f, (s, e) in used):
                    return Hit(term.text, found.group(0), field, span)
    return None


def article_fields(title, summary=""):
    """Normalise an article once so several PIRs can be checked without re-parsing its summary."""
    title_text, summary_plain = " ".join((title or "").split()), summary_text(summary)
    return (("title", title_text, title_text.casefold()), ("summary", summary_plain, summary_plain.casefold()))


def evaluate(pir, title, summary="", *, fields=None):
    """Check one PIR against an article; the result records hits, missing groups and any veto."""
    fields = fields or article_fields(title, summary)
    if pir.title_only:
        fields = fields[:1]
    excluded_by = _first_hit(pir.exclude, fields[:1])
    hits, missing, used = {}, [], []
    for group, terms in pir.require.items():
        # One word can't satisfy two groups ("exploits" as both analysis and technique).
        hit = _first_hit(terms, fields, used)
        if hit:
            hits[group] = hit
            used.append((hit.field, hit.span))
        else:
            missing.append(group)
    boosts = tuple(hit for term in pir.boost if (hit := _first_hit((term,), fields)))
    return PirResult(pir, hits, tuple(missing), boosts, excluded_by)


_MATCH_CACHE = {}
MATCH_CACHE_SIZE = 20_000


def match_article(pirs, title, summary=""):
    """Matched PIRs for an article, highest priority first, then strongest evidence."""
    # Results depend only on the PIR list and the text, so repeat Library renders reuse them.
    key = (tuple(id(pir) for pir in pirs), title, summary)
    cached = _MATCH_CACHE.get(key)
    if cached is not None and all(a is b for a, b in zip(cached[0], pirs)):
        return list(cached[1])
    fields = article_fields(title, summary)
    results = [evaluate(pir, title, fields=fields) for pir in pirs if pir.enabled]
    matched = sorted((r for r in results if r.matched), key=lambda r: (r.pir.priority, -r.score, r.pir.id))
    if len(_MATCH_CACHE) >= MATCH_CACHE_SIZE:
        _MATCH_CACHE.clear()
    _MATCH_CACHE[key] = (tuple(pirs), tuple(matched))
    return matched


def _print_result_rows(rows, limit):
    for published, title, result in rows[:limit]:
        print(f"  {published[:10]}  {title}")
        print(f"              {result.reason()}")
    if len(rows) > limit:
        print(f"  … {len(rows) - limit} more")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Match saved articles (or one title) against PIRs. Read-only.")
    parser.add_argument("--config", default="config/pir.toml", help="PIR TOML file (default: config/pir.toml)")
    parser.add_argument("--db", default="data/intel_sourcerer.sqlite3", help="Article database, opened read-only")
    parser.add_argument("--title", help="Test one title instead of the database")
    parser.add_argument("--summary", default="", help="Summary text to test with --title")
    parser.add_argument("--limit", type=int, default=10, help="Articles shown per PIR (default: 10)")
    parser.add_argument("--near", action="store_true", help="Also show articles missing exactly one group, for tuning terms")
    args = parser.parse_args(argv)
    try:
        pirs = [pir for pir in load_pirs(args.config) if pir.enabled]
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        parser.error(str(exc))

    if args.title:
        results = [evaluate(pir, args.title, args.summary) for pir in pirs]
        for result in sorted(results, key=lambda r: (not r.matched, r.pir.priority, -r.score)):
            status = "MATCH" if result.matched else ("vetoed" if result.excluded_by else "no")
            print(f"{status:7} {result.reason()}" + (f" · vetoed by {result.excluded_by.found}" if result.excluded_by else ""))
        return 0

    db_path = Path(args.db).resolve()
    if not db_path.exists():
        parser.error(f"Database not found: {db_path}")
    db = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    articles = db.execute("SELECT title, summary_html, published_at FROM articles ORDER BY published_at DESC").fetchall()
    db.close()

    matched_any = 0
    by_pir = {pir.id: ([], []) for pir in pirs}
    for title, summary, published in articles:
        hit = False
        for pir in pirs:
            result = evaluate(pir, title, summary)
            if result.matched:
                by_pir[pir.id][0].append((published, title, result))
                hit = True
            elif args.near and len(result.missing) == 1 and result.excluded_by is None:
                by_pir[pir.id][1].append((published, title, result))
        matched_any += hit

    for pir in sorted(pirs, key=lambda p: (p.priority, p.id)):
        matches, near = by_pir[pir.id]
        matches.sort(key=lambda row: -row[2].score)
        print(f"\n{pir.id} · P{pir.priority} · {len(matches)} articles\n  {pir.question}")
        _print_result_rows(matches, args.limit)
        if args.near and near:
            print(f"  near misses ({len(near)}):")
            _print_result_rows(near, args.limit)
    print(f"\n{matched_any} of {len(articles)} articles match at least one PIR.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
