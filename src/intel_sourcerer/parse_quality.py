"""Parse-quality checks over stored articles, grouped by source, for the account page.

These are the structural checks from the 2026-12 parsing sweep. They read only the
stored clean HTML, so they find leftovers the parser let through; they cannot see
text the parser dropped (that needs the original page).
"""
import json
import re
from collections import Counter
from html import escape

from bs4 import BeautifulSoup

from .content import THEME_IMAGE, _media_key, split_url

CHECKS = {
    "repeated": "Repeated lines",
    "dup_image": "Duplicate images",
    "chrome_image": "Logos & avatars",
    "empty": "Empty paragraphs",
    "line_numbers": "Numbered code",
    "no_description": "Images without description",
}
CHROME_IMAGE = re.compile(r"avatar|gravatar|headshot|/icons?/|(^|[-_/])logo([-_.]|$)|badge|sprite|emoji|1x1|pixel", re.I)
NO_DESCRIPTION = {"", "no description supplied"}
_cache = {}


def article_issues(html, media):
    """Count each kind of leftover in one stored article."""
    found = Counter()
    soup = BeautifulSoup(html or "", "html.parser")
    for p in soup.find_all("p"):
        if not p.get_text(strip=True) and not p.find(["img", "a", "br"]):
            found["empty"] += 1
    previous = None
    for block in soup.find_all(["p", "li", "h2", "h3", "h4", "blockquote", "pre"]):
        # Table cells and list items that only wrap a heading repeat by design.
        if block.find(["p", "li", "pre", "h2", "h3", "h4"]) or block.find_parent(["td", "th"]):
            previous = None
            continue
        text = " ".join(block.get_text(" ").split())
        if len(text) > 3 and text == previous:
            found["repeated"] += 1
        previous = text
    for pre in soup.find_all("pre"):
        # A code viewer's gutter glued onto the code: "1response = …", "2  model=…".
        numbers = [re.match(r"^(\d{1,4})(?=[A-Za-z_ ({\[\]})#/@.\'\"])", line) for line in pre.get_text().split("\n") if line.strip()]
        steps = sum(1 for a, b in zip(numbers, numbers[1:]) if a and b and int(b[1]) == int(a[1]) + 1)
        if len(numbers) >= 3 and steps >= 0.8 * (len(numbers) - 1):
            found["line_numbers"] += 1
    seen = set()
    for item in media:
        url = item.get("url") or ""
        if item.get("kind") == "image" and (item.get("description") or "").strip().lower() in NO_DESCRIPTION:
            found["no_description"] += 1
        if not url:
            continue
        path = split_url(url).path
        if CHROME_IMAGE.search(path) or THEME_IMAGE.search(path):
            found["chrome_image"] += 1
        key = _media_key(url)
        if key in seen:
            found["dup_image"] += 1
        seen.add(key)
    return found


def parse_quality(db):
    """Per-source counts, cached until the stored articles change."""
    signature = tuple(db.execute("SELECT COUNT(*), TOTAL(LENGTH(content_html)), TOTAL(LENGTH(media_json)) FROM articles").fetchone())
    key = db.execute("PRAGMA database_list").fetchone()[2]
    if key in _cache and _cache[key][0] == signature:
        return _cache[key][1]
    sources = {}
    rows = db.execute(
        "SELECT a.content_html, a.media_json, a.word_count, COALESCE(s.name, '') AS source, a.url"
        " FROM articles a LEFT JOIN sources s ON s.id = a.source_id"
        " WHERE a.content_html IS NOT NULL AND a.content_html <> ''"
    )
    for row in rows:
        name = row["source"] or split_url(row["url"]).netloc.removeprefix("www.") or "Other"
        try:
            media = json.loads(row["media_json"] or "[]")
        except ValueError:
            media = []
        issues = article_issues(row["content_html"], media if isinstance(media, list) else [])
        entry = sources.setdefault(name, {"articles": 0, "clean": 0, "words": 0, "issues": Counter()})
        entry["articles"] += 1
        entry["words"] += row["word_count"] or 0
        entry["clean"] += not any(issues[k] for k in CHECKS if k != "no_description")
        entry["issues"].update(issues)
    _cache[key] = (signature, sources)
    return sources


def render_parse_quality(sources, limit=12):
    if not sources:
        return ""
    articles = sum(s["articles"] for s in sources.values())
    clean = sum(s["clean"] for s in sources.values())
    totals = Counter()
    for s in sources.values():
        totals.update(s["issues"])
    worst = sorted(sources.items(), key=lambda kv: (kv[1]["clean"] / kv[1]["articles"], -kv[1]["articles"]))[:limit]
    rows = "".join(
        "<tr><th scope=\"row\">{name}<span class=\"parse-quality-detail\">{detail}</span></th><td>{n}</td><td>{words:,}</td><td>{clean}%</td></tr>".format(
            name=escape(name),
            n=s["articles"],
            words=s["words"] // s["articles"],
            clean=round(100 * s["clean"] / s["articles"]),
            detail=escape(" · ".join(f"{s['issues'][k]} {CHECKS[k].lower()}" for k in CHECKS if s["issues"][k] and k != "no_description") or "No leftovers"),
        )
        for name, s in worst
    )
    summary = " · ".join(f"{totals[k]} {label.lower()}" for k, label in CHECKS.items() if totals[k]) or "No leftovers found"
    return f"""<section class="account-panel parse-quality" aria-label="Parsing quality">
          <h2>Parsing quality</h2>
          <p class="muted">{clean} of {articles} saved articles ({round(100 * clean / articles)}%) show no leftover page clutter.</p>
          <p class="muted parse-quality-totals">{escape(summary)}</p>
          <div class="parse-quality-scroll">
            <table class="parse-quality-table">
              <thead><tr><th scope="col">Source</th><th scope="col">Articles</th><th scope="col">Avg words</th><th scope="col">Clean</th></tr></thead>
              <tbody>{rows}</tbody>
            </table>
          </div>
          <p class="muted account-hint">Sources with the most leftovers first. Checks read the stored article, so text the parser dropped does not show here.</p>
        </section>"""
