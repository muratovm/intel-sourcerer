"""Build a made-up demo library for README screenshots.

Every publisher, article, indicator, and note here is invented. Nothing is fetched.

    uv run python scripts/demo_library.py /tmp/demo/intel_sourcerer.sqlite3
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import random
import re
import sys
import uuid

from intel_sourcerer.config import PublisherSource
from intel_sourcerer.feeds import Article
from intel_sourcerer.reading_state import save_highlight, set_triage
from intel_sourcerer.sessions import create_queue, save_notes
from intel_sourcerer.storage import connect_database, save_article, save_source
from intel_sourcerer.topics import add_article, create_topic

NOW = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)

SOURCES = [
    PublisherSource("example-threat-lab", "Example Threat Lab", "https://threatlab.example", "security_vendor"),
    PublisherSource("demo-cert", "Demo CERT", "https://cert.example", "government"),
    PublisherSource("sample-ai-lab", "Sample AI Lab", "https://ai-lab.example", "ai_lab"),
    PublisherSource("sample-ai-research", "Sample AI Research", "https://ai-research.example", "research_org"),
    PublisherSource("example-security-blog", "Example Security Blog", "https://blog.example", "security_vendor"),
]


def fake_hash(seed):
    return hashlib.sha256(f"intel-sourcerer-demo:{seed}".encode()).hexdigest()


def body(*paragraphs):
    return "\n\n".join(paragraphs)


GLASSFERN = body(
    "## Summary",
    "GLASSFERN is a loader we first saw in October 2026, packed inside signed installers for a free PDF tool. "
    "The installer is legitimately signed, so most users click through without a second look.",
    "## How it runs",
    "After installation the loader waits eleven minutes before it does anything. Sleeping for a fixed period is easy to spot "
    "once you measure it: the same delay shows up on every host we examined.",
    "It then creates a scheduled task (T1053.005) named `FernUpdate` that launches `fernupdate.exe` from the user's AppData folder, "
    "and side-loads a DLL (T1574.002) next to a trusted binary.",
    "## Exploitation",
    "In two cases the operators first got in through CVE-2026-31337, an authentication bypass in an edge gateway, "
    "before pushing the installer to workstations through the gateway's update channel.",
    "## Indicators",
    f"- `fernupdate.exe` SHA-256 `{fake_hash('fernupdate')}`",
    f"- `fernhelper.dll` SHA-256 `{fake_hash('fernhelper')}`",
    "- C2 domain `update-check.glassfern.example`",
    "## What defenders can do",
    "Hunt for scheduled tasks that launch from user-writable folders, and alert on installers that sleep for a fixed period before their first network call.",
)

ARTICLES = [
    # (source, title, days_ago, summary, body or None, format)
    ("example-threat-lab", "Tracing the GLASSFERN loader through signed installers", 2,
     "Our analysis of a signed installer that drops a loader, waits eleven minutes, then persists with a scheduled task.", GLASSFERN, "article"),
    ("sample-ai-research", "Measuring prompt injection across 1,000 agent runs", 3,
     "We ran coding agents with tool access against poisoned READMEs and counted how often they followed injected instructions.",
     body("## Setup", "Each agent had file and shell tools and read a README that contained a hidden instruction.",
          "## Results", "Agents followed the injected instruction in 14% of runs. Requiring approval for shell commands cut that to 2%."), "pdf"),
    ("sample-ai-lab", "Introducing Sample-4: a new model with stronger cyber safeguards", 4,
     "Our newest model, with a system card covering cyber capability evaluations and the safeguards we added.",
     body("## What's new", "Sample-4 improves on coding and long-context tasks.",
          "## Safeguards", "The system card reports cyber capability evaluations and the misuse safeguards we added before release."), "article"),
    ("demo-cert", "Advisory: actively exploited authentication bypass in edge gateways", 5,
     "CVE-2026-31337 is being exploited in the wild. Patch edge gateways and VPN appliances now.",
     body("## Summary", "Attackers are exploiting CVE-2026-31337, an unauthenticated authentication bypass in edge gateways.",
          "## Action", "Apply the vendor patch, rotate administrator credentials, and review gateway logs since November 1."), "article"),
    ("example-security-blog", "Threat actors are hijacking AI coding agents through malicious plugins", 6,
     "A malicious plugin for a popular AI coding agent exfiltrated repository secrets from developer machines.",
     body("## What happened", "Threat actors published a plugin that looked like a formatter. Once installed in the coding agent, "
          "it read environment files and sent them to an attacker-controlled server.",
          "## Defend", "Pin agent plugins, review the tools each plugin can call, and keep secrets out of the agent's working directory."), "article"),
    ("example-threat-lab", "Inside a ransomware intrusion: from VPN access to domain admin in nine hours", 7,
     "An affiliate used stolen VPN credentials for initial access, then moved laterally with remote management tools.",
     body("## Timeline", "Initial access came through a VPN account without MFA. Within nine hours the affiliate had domain admin.",
          "## Techniques", "Lateral movement used remote management tools (T1219) and credential dumping (T1003)."), "article"),
    ("sample-ai-research", "How well can language models map reports to ATT&CK techniques?", 9,
     "A benchmark of LLM technique mapping on 200 analyst-labelled threat reports.",
     body("## Findings", "The best model recalled 71% of labelled techniques. Giving models a shortlist of candidate techniques beat asking them to recall IDs."), "pdf"),
    ("example-security-blog", "One lure, four payloads: a month of invoice phishing", 11,
     "One invoice-themed lure delivered four different payloads over a month.", None, "article"),
    ("demo-cert", "Guidance: building priority intelligence requirements for a small team", 12,
     "How a small CTI team can write PIRs, tie them to collection, and review them every quarter.",
     body("## Write fewer, sharper PIRs", "Five questions leadership actually asks beat twenty generic ones.",
          "## Review", "Retire a PIR when nobody has asked about it for two quarters."), "article"),
    ("example-threat-lab", "Stolen session tokens are replacing stolen passwords", 14,
     "Infostealers now target browser session tokens, which skip MFA entirely.", None, "article"),
    ("example-security-blog", "Conference talk: hunting with scheduled task telemetry", 15,
     "A walkthrough of hunting persistence through scheduled task creation events.", None, "video"),
    ("sample-ai-lab", "Disrupting a coordinated misuse campaign targeting our API", 17,
     "We banned accounts that used our models to draft phishing lures and malware scaffolding.", None, "article"),
    ("demo-cert", "Podcast: a year of ransomware negotiations", 19,
     "Negotiators talk through what changed in ransomware extortion this year.", None, "audio"),
    ("example-threat-lab", "A field guide to DLL side-loading", 22,
     "How side-loading works, why attackers like it, and the telemetry that catches it.", None, "article"),
    ("example-security-blog", "Supply chain compromise: a backdoored package in a popular build tool", 25,
     "A compromised maintainer account pushed a backdoored release that stole CI/CD credentials.", None, "article"),
    ("sample-ai-research", "What we learned red-teaming tool permissions in coding agents", 28,
     "Red team findings on how agents use, and misuse, the tools they're given.", None, "article"),
    ("demo-cert", "Weekly threat report: edge devices, infostealers, and a new loader", 31,
     "This week's summary of advisories and notable campaigns.", None, "article"),
    ("example-threat-lab", "How attackers abuse remote support tools", 35,
     "Remote support tools give attackers signed, trusted remote access.", None, "article"),
]

NOTES_HTML = (
    "<p><strong>Takeaway:</strong> the fixed delay is the tell, so measure it.</p>"
    "<blockquote><p>Hunt for scheduled tasks that launch from user-writable folders.</p></blockquote>"
    '<ul class="checklist"><li data-checked="true">Check our EDR for <mark>fernupdate.exe</mark></li>'
    "<li>Add the task name to the hunting query</li><li>Share the indicators with the SOC</li></ul>"
)


def plain(markdown):
    """Readable text for previews and search: drop Markdown markers, keep the words."""
    text = re.sub(r"^#+\s*|^-\s+", "", markdown, flags=re.M)
    return text.replace("`", "")


def url_for(source_id, title):
    slug = "".join(c if c.isalnum() else "-" for c in title.lower()).strip("-")[:60]
    return f"https://{source_id}.example/{slug}"


def build(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    db = connect_database(path)
    names = {s.id: s.name for s in SOURCES}
    for source in SOURCES:
        save_source(db, source)
    urls = []
    for source_id, title, days, summary, text, fmt in ARTICLES:
        url = url_for(source_id, title)
        urls.append(url)
        published = NOW - timedelta(days=days, hours=3)
        article = Article(names[source_id], title, url, url, published, None, "Demo Author", f"<p>{summary}</p>")
        markdown = text or body(summary, "This is placeholder text in the made-up demo library.")
        save_article(db, source_id, article, content=plain(markdown), error=None, reason="Demo article",
                     discovered_at=published.isoformat(), markdown=markdown)
        db.execute("UPDATE articles SET content_format=? WHERE url=?", (fmt, url))
    glassfern = urls[0]
    save_notes(db, glassfern, NOTES_HTML, 0, "html")
    save_highlight(db, glassfern, "waits eleven minutes before it does anything")
    save_highlight(db, glassfern, "Sleeping for a fixed period is easy to spot once you measure it")
    save_notes(db, urls[5], "<p>Same VPN-without-MFA pattern as last quarter.</p>", 0, "html")
    db.execute("INSERT OR REPLACE INTO reading_positions VALUES (?,?,?)", (urls[1], 0.42, NOW.isoformat()))
    for name, members in (("Detection Engineering", [0, 10, 13]), ("AI agent security", [1, 4, 15]), ("Edge devices", [3, 16])):
        topic = create_topic(db, name)
        for index in members:
            add_article(db, urls[index], topic_id=topic["id"])
    create_queue(db, [urls[0], urls[1], urls[4], urls[6]])
    set_triage(db, urls[7:10], "keep")
    set_triage(db, [urls[11]], "skip")
    # A year of reading for the Stats heatmap: reads cluster on weekdays, with a few long sessions.
    rng = random.Random(7)
    filler = []
    for day in range(1, 365):
        when = NOW - timedelta(days=day)
        for _ in range(rng.choice([0, 0, 0, 1, 1, 2, 3] if when.weekday() < 5 else [0, 0, 0, 1])):
            filler.append(when.replace(hour=rng.randint(7, 21), minute=rng.randint(0, 59)))
    old_source = SOURCES[0]
    for index, read_at in enumerate(filler):
        url = f"https://{old_source.id}.example/archive/{index}"
        # Published long ago, so the reading history sorts below the demo articles in the Library.
        published = NOW - timedelta(days=400 + index)
        article = Article(old_source.name, f"Archived demo article {index}", url, url, published, None, None, "")
        save_article(db, old_source.id, article, content="Archived demo text. " * 200, error=None, reason="Demo article",
                     discovered_at=read_at.isoformat())
        db.execute("UPDATE articles SET is_read=1 WHERE url=?", (url,))
        db.execute("UPDATE article_reads SET read_at=? WHERE article_url=?", (read_at.strftime("%Y-%m-%dT%H:%M:%SZ"), url))
        if index % 3 == 0:
            minutes = rng.randint(8, 40)
            started = read_at - timedelta(minutes=minutes)
            db.execute(
                "INSERT INTO timed_reading_sessions(id,article_url,title,word_count,target_seconds,estimated_seconds,"
                "elapsed_seconds,started_at,finished_at,status) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, url, article.title, 4000, minutes * 60, minutes * 60, minutes * 60 * rng.uniform(0.8, 1.2),
                 started.isoformat(), read_at.isoformat(), "completed"),
            )
    db.commit()
    db.close()
    return {"articles": len(urls), "reads": len(filler), "glassfern": glassfern}


if __name__ == "__main__":
    print(json.dumps(build(sys.argv[1] if len(sys.argv) > 1 else "/tmp/intel-sourcerer-demo/intel_sourcerer.sqlite3")))
