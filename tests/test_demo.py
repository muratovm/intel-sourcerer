"""Demo sessions: a scrubbed private copy of the owner's library per visitor."""
from contextlib import closing
from threading import Thread
import re
import sqlite3

import httpx

from intel_sourcerer.reading_state import save_highlight
from intel_sourcerer.sessions import save_notes
from intel_sourcerer.storage import connect_database
from intel_sourcerer.topics import add_article, create_topic
from intel_sourcerer.web import create_server

PUBLIC = "https://example.com/glassfern"


def csrf(response):
    return re.search(r'name="csrf_token" value="([^"]+)"', response.text)[1]


def owner_library(database):
    with closing(connect_database(database)) as db, db:
        db.execute("INSERT INTO sources VALUES('lab','Example Lab','security_vendor','https://example.com',1)")
        for url, title in [(PUBLIC, "Glassfern loader"), ("file:///Users/owner/private.pdf", "Private upload")]:
            db.execute(
                "INSERT INTO articles(url,source_id,title,published_at,content_text,summary_html,content_status,"
                "relevance_reason,discovered_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (url, "lab", title, "2026-12-01", "The loader waits eleven minutes.", "", "full_text", "", "2026-12-01"),
            )
        db.execute("UPDATE articles SET is_read=1")
    with closing(connect_database(database)) as db:
        save_notes(db, PUBLIC, "<p>secret owner note</p>", 0, "html")
        save_highlight(db, PUBLIC, "waits eleven minutes")
        topic = create_topic(db, "Loaders")
        add_article(db, PUBLIC, topic_id=topic["id"])
        db.execute("UPDATE topics SET notes='secret topic note'")
        db.commit()


def test_demo_gives_each_visitor_a_scrubbed_private_copy(tmp_path):
    database = tmp_path / "articles.sqlite3"
    config = tmp_path / "sources.toml"
    config.write_text('sources = []\n')
    server = create_server(database, 0, config)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    address = f"http://127.0.0.1:{server.server_port}"
    try:
        with httpx.Client(base_url=address) as owner, httpx.Client(base_url=address) as one, \
                httpx.Client(base_url=address) as two:
            owner.post("/auth/setup", data={"username": "owner", "password": "very-long-password",
                                            "csrf_token": csrf(owner.get("/setup"))})
            owner_config = owner_library_config(database)
            owner_config.write_text(
                'schema_version = 1\n[[sources]]\nid = "lab"\nname = "Example Lab"\nsource_type = "security_vendor"\n'
                'enabled = true\nparent_url = "https://example.com/"\nnotes = "private comment"\n'
            )
            owner_library(database)

            assert "/demo" in one.get("/login").text
            # Opening /demo only shows a button; nothing is copied until it is pressed.
            page = one.get("/demo")
            assert page.status_code == 200 and not (tmp_path / "demo").exists()
            started = one.post("/demo/start", data={"csrf_token": csrf(page)})
            assert started.status_code == 303 and started.headers["location"] == "/"
            two.post("/demo/start", data={"csrf_token": csrf(two.get("/demo"))})

            token = csrf(one.get("/account"))
            state = one.get("/api/state").json()
            assert [a["url"] for a in state["articles"]] == [PUBLIC]
            article = one.get("/api/article", params={"url": PUBLIC}).json()
            assert "secret" not in str(article) and not article.get("highlights")
            assert one.get("/api/library", params={"q": "secret"}).json().get("fts_urls", []) == []
            assert "secret" not in one.get("/topics").text and "Loaders" in one.get("/topics").text
            assert "private comment" not in one.get("/sources").text

            # Changes stay in the visitor's own copy.
            assert one.post("/api/notes", json={"url": PUBLIC, "text": "visitor note", "revision": 0},
                            headers={"X-CSRF-Token": token}).status_code == 200
            assert "visitor note" not in str(two.get("/api/article", params={"url": PUBLIC}).json())
            with closing(sqlite3.connect(database)) as db:
                assert "secret owner note" in db.execute("SELECT notes FROM articles WHERE url=?", (PUBLIC,)).fetchone()[0]

            # Nothing that fetches, uploads, or touches accounts.
            for path in ("/api/link", "/api/jobs/discover", "/api/ai-assist", "/api/source-add"):
                response = one.post(path, json={"url": "https://example.org"}, headers={"X-CSRF-Token": token})
                assert response.status_code == 403, path
            assert one.get("/account/backup").status_code == 403
            assert one.post("/auth/create-user", data={"username": "x-visitor", "password": "another-long-password",
                                                       "csrf_token": token}).status_code == 400
            account = one.get("/account").text
            assert "End demo" in account and "Delete account" not in account and "Back up now" not in account

            # Ending the demo deletes the copy.
            copies = list((tmp_path / "demo" / "sessions").iterdir())
            assert len(copies) == 2
            assert one.post("/auth/logout", data={"csrf_token": token}).status_code == 303
            assert len(list((tmp_path / "demo" / "sessions").iterdir())) == 1
            assert one.get("/api/state").status_code == 401
    finally:
        server.shutdown(); server.server_close(); thread.join()


def owner_library_config(database):
    with closing(sqlite3.connect(database.parent / "accounts.sqlite3")) as db:
        return __import__("pathlib").Path(db.execute("SELECT config_path FROM users").fetchone()[0])


def test_expired_demo_copies_are_swept(tmp_path):
    from intel_sourcerer.auth import Accounts
    from intel_sourcerer.demo import Demo

    accounts = Accounts(tmp_path / "articles.sqlite3", tmp_path / "missing.toml")
    demo = Demo(accounts)
    (demo.sessions / "100-old").mkdir(parents=True)
    (demo.sessions / "99999999999-live").mkdir()
    assert demo.sweep() == 1
    assert [p.name for p in demo.sessions.iterdir()] == ["99999999999-live"]
