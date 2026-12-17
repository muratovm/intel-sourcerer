"""Throwaway demo libraries, so visitors can try every page without an account.

The administrator's library is snapshotted into a template with personal data removed: notes,
highlights, reading history, timers, queues, AI results, uploaded files, and the comments in the
source list. Each visitor gets a private copy of that template (an APFS clone where possible, so
it costs almost no disk) that disappears when its session ends. Demo copies live outside the
accounts table, so the scheduled feed refresh never touches them, and anything that would make
the server fetch from the network or spend money is refused in demo sessions.
"""
import hashlib
import hmac
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from .net_safety import RateLimiter

DEMO_SECONDS = 2 * 3600
DEMO_MAX_LIVE = 25
TEMPLATE_MAX_AGE = 24 * 3600
DEMO_STARTS = RateLimiter(6, 600)

# Requests a demo session may not make: each fetches from the network, runs a paid model,
# accepts uploads, or changes the account itself.
BLOCKED_POSTS = frozenset({
    "/api/file-upload", "/api/pdf-upload", "/api/transcript-audio", "/api/transcribe",
    "/api/source-add", "/api/jobs/check-source", "/api/jobs/discover", "/api/jobs/playlist",
    "/api/discover", "/api/link", "/api/ai-assist",
})
ALLOWED_AUTH_POSTS = frozenset({"/auth/logout"})
BLOCKED_GETS = frozenset({"/account/backup"})
BLOCKED_MESSAGE = "Not available in the demo. It can't fetch new articles, take uploads, or change accounts."

PERSONAL_TABLES = (
    "article_reads", "timed_reading_sessions", "article_highlights", "reading_positions",
    "queue_items", "reading_queues", "ai_results", "import_runs", "excluded_dismissals",
)
SOURCE_NOTE = re.compile(r"^\s*notes\s*=\s*\"(?:[^\"\\]|\\.)*\"\s*$", re.M)


def demo_enabled():
    return os.environ.get("INTEL_DEMO", "on").strip().lower() not in {"0", "off", "false", "no"}


def clone_file(source, target):
    """Copy-on-write clone on APFS, a plain copy elsewhere."""
    try:
        subprocess.run(["cp", "-c", str(source), str(target)], check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        shutil.copyfile(source, target)


def scrub_library(path):
    """Remove everything personal from a library snapshot, in place."""
    with closing(sqlite3.connect(path)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        with db:
            # Uploaded files and pasted text are private; only articles from the public web stay.
            db.execute("DELETE FROM articles WHERE url NOT LIKE 'http://%' AND url NOT LIKE 'https://%'")
            db.execute(
                "UPDATE articles SET notes='', notes_revision=0, notes_format='plain', notes_updated_at=NULL,"
                " is_read=0, triage=NULL"
            )
            for table in PERSONAL_TABLES:
                if table in tables:
                    db.execute(f"DELETE FROM {table}")
            db.execute("UPDATE topics SET notes='', notes_revision=0, notes_updated_at=NULL")
            # The search index stores notes and highlight text, so build it again from what is left.
            db.execute("DELETE FROM articles_fts")
            db.execute(
                "INSERT INTO articles_fts(url,title,publisher,content_text,notes,highlights,tags)"
                " SELECT a.url, a.title, coalesce(s.name, ''), coalesce(a.content_text, ''), '', '',"
                " coalesce((SELECT group_concat(tp.name, ' ') FROM topic_articles ta JOIN topics tp"
                " ON tp.id=ta.topic_id WHERE ta.article_url=a.url), '')"
                " FROM articles a LEFT JOIN sources s ON s.id=a.source_id"
            )
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("VACUUM")


class Demo:
    def __init__(self, accounts):
        self.accounts = accounts
        self.root = accounts.legacy.parent / "demo"
        self.template = self.root / "template"
        self.sessions = self.root / "sessions"
        self.lock = threading.Lock()
        self.build_lock = threading.Lock()
        self.key = hashlib.sha256(b"intel-sourcerer-demo:" + accounts._anon_key).digest()

    # Template -------------------------------------------------------------------------

    def owner(self):
        """The library the demo copies: the first administrator's."""
        with self.accounts.transaction() as db:
            return db.execute(
                "SELECT database_path, config_path FROM users WHERE admin=1 ORDER BY rowid LIMIT 1"
            ).fetchone()

    def build_template(self):
        with self.build_lock:
            owner = self.owner()
            if not owner:
                raise ValueError("The demo needs an administrator's library to copy.")
            source_db, source_config = Path(owner["database_path"]), Path(owner["config_path"])
            fresh = self.root / f"template-{uuid.uuid4().hex}"
            fresh.mkdir(parents=True)
            try:
                library = fresh / "articles.sqlite3"
                with closing(sqlite3.connect(source_db)) as src, closing(sqlite3.connect(library)) as dst:
                    src.backup(dst)
                scrub_library(library)
                config = source_config.read_text() if source_config.is_file() else "sources = []\n"
                (fresh / "sources.toml").write_text(SOURCE_NOTE.sub("", config))
                assets = source_db.parent / "pdf-assets"
                if assets.is_dir():
                    with closing(sqlite3.connect(library)) as db:
                        text = "\n".join(
                            row[0] for row in db.execute(
                                "SELECT coalesce(content_html,'') || coalesce(content_markdown,'') || media_json FROM articles"
                            )
                        )
                    (fresh / "pdf-assets").mkdir()
                    for asset in assets.iterdir():
                        if asset.is_file() and asset.name in text:
                            clone_file(asset, fresh / "pdf-assets" / asset.name)
                (fresh / "built").write_text(str(time.time()))
                old = self.root / f"template-old-{uuid.uuid4().hex}"
                if self.template.exists():
                    self.template.rename(old)
                fresh.rename(self.template)
                shutil.rmtree(old, ignore_errors=True)
            finally:
                shutil.rmtree(fresh, ignore_errors=True)

    def template_age(self):
        try:
            return time.time() - float((self.template / "built").read_text())
        except (OSError, ValueError):
            return None

    def ensure_template(self):
        age = self.template_age()
        if age is None:
            self.build_template()
        elif age > TEMPLATE_MAX_AGE and not self.build_lock.locked():
            threading.Thread(target=self._rebuild_quietly, name="demo-template", daemon=True).start()

    def _rebuild_quietly(self):
        try:
            self.build_template()
        except (OSError, sqlite3.Error, ValueError):
            pass

    # Sessions -------------------------------------------------------------------------

    def _sign(self, identifier, expires):
        return hmac.new(self.key, f"demo:{identifier}.{expires}".encode(), hashlib.sha256).hexdigest()

    def _csrf(self, identifier):
        return hmac.new(self.key, f"demo-csrf:{identifier}".encode(), hashlib.sha256).hexdigest()

    def _directory(self, identifier, expires):
        return self.sessions / f"{expires}-{identifier}"

    def sweep(self, now=None):
        now = time.time() if now is None else now
        live = 0
        for entry in self.sessions.iterdir() if self.sessions.is_dir() else ():
            expires = entry.name.split("-", 1)[0]
            if not expires.isdigit() or int(expires) <= now:
                shutil.rmtree(entry, ignore_errors=True)
            else:
                live += 1
        return live

    def start(self, client):
        """Make a private copy of the demo library; returns (token, csrf, max_age)."""
        if not demo_enabled():
            raise ValueError("The demo is turned off.")
        if not DEMO_STARTS.allow(client):
            raise ValueError("Too many demos started from here. Try again in a few minutes.")
        self.ensure_template()
        with self.lock:
            if self.sweep() >= DEMO_MAX_LIVE:
                raise ValueError("The demo is busy right now. Try again later.")
            identifier, expires = uuid.uuid4().hex, int(time.time() + DEMO_SECONDS)
            directory = self._directory(identifier, expires)
            directory.mkdir(parents=True)
        try:
            clone_file(self.template / "articles.sqlite3", directory / "articles.sqlite3")
            shutil.copyfile(self.template / "sources.toml", directory / "sources.toml")
            if (self.template / "pdf-assets").is_dir():
                (directory / "pdf-assets").symlink_to(self.template / "pdf-assets")
        except OSError:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        token = f"demo.{identifier}.{expires}.{self._sign(identifier, expires)}"
        return token, self._csrf(identifier), expires - int(time.time())

    def session(self, token):
        parts = token.split(".")
        if len(parts) != 4 or not re.fullmatch(r"[0-9a-f]{32}", parts[1]) or not parts[2].isdigit():
            return None
        _, identifier, expires, signature = parts
        if int(expires) <= time.time() or not hmac.compare_digest(signature, self._sign(identifier, int(expires))):
            return None
        directory = self._directory(identifier, int(expires))
        if not (directory / "articles.sqlite3").is_file():
            return None
        return {
            "token_hash": None,
            "user_id": "demo-" + identifier,
            "csrf": self._csrf(identifier),
            "expires": float(expires),
            "username": "demo",
            "admin": 0,
            "database_path": str(directory / "articles.sqlite3"),
            "config_path": str(directory / "sources.toml"),
            "demo": True,
        }

    def end(self, session):
        if session and session.get("demo"):
            shutil.rmtree(Path(session["database_path"]).parent, ignore_errors=True)
