"""Rebuild the README screenshots from the made-up demo library (scripts/demo_library.py).

    uv run --with playwright python scripts/readme_screenshots.py [--out docs/screenshots]

Starts a throwaway server on the demo database with accounts off; nothing touches a real library.
Set CHROME to a Chrome/Chromium binary if Playwright's bundled browser isn't installed.
"""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo_library import build  # noqa: E402

from intel_sourcerer.article_links import article_href  # noqa: E402
from intel_sourcerer.web import create_server  # noqa: E402

DESKTOP = {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="docs/screenshots")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="intel-sourcerer-demo-"))
    demo = build(work / "intel_sourcerer.sqlite3")
    server = create_server(work / "intel_sourcerer.sqlite3", 0, "config/sources.toml", auth_enabled=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    hero = demo["glassfern"]
    reader = base + article_href(hero, "Tracing the GLASSFERN loader through signed installers")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        launch = {"executable_path": os.environ["CHROME"]} if os.environ.get("CHROME") else {}
        browser = p.chromium.launch(**launch)

        def page(theme="light", device=None, **storage):
            context = browser.new_context(**(device or DESKTOP))
            items = {"intel-theme": theme, **storage}
            context.add_init_script(
                "".join(f"localStorage.setItem({k!r}, {v!r});" for k, v in items.items())
            )
            tab = context.new_page()
            errors = []
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.errors = errors
            return tab

        def shot(tab, name, wait=600):
            tab.wait_for_timeout(wait)
            tab.screenshot(path=str(out / name))
            if tab.errors:
                raise SystemExit(f"{name}: page errors {tab.errors}")
            print("wrote", out / name)

        tab = page("dark")
        tab.goto(reader, wait_until="networkidle")
        shot(tab, "reader-dark.png")
        tab.close()

        # Indicators pulled from the article.
        tab = page()
        tab.goto(reader, wait_until="networkidle")
        tab.evaluate("document.getElementById('iocs-panel').open = true")
        tab.locator("#iocs-panel").scroll_into_view_if_needed()
        shot(tab, "iocs.png")
        tab.close()

        tab = page()
        tab.goto(base + "/", wait_until="networkidle")
        shot(tab, "home.png")
        tab.goto(base + "/stats", wait_until="networkidle")
        shot(tab, "stats.png")
        tab.close()

        # Library: PIR chips on rows, and the selected article's preview with its PIR match and notes.
        tab = page()
        tab.goto(f"{base}/library?selected={hero}", wait_until="networkidle")
        shot(tab, "library.png")
        tab.click(".lib-more-filters > summary")
        tab.locator(".lib-more-popover details.lib-filter-menu summary", has_text="PIR").click()
        shot(tab, "library-pir-filter.png", 400)
        tab.close()

        phone = p.devices["iPhone 15 Pro"]
        tab = page(device=phone)
        tab.goto(reader, wait_until="networkidle")
        shot(tab, "phone-read.png")
        tab.click("#tab-notes")
        shot(tab, "phone-notes.png")
        tab.goto(base + "/library", wait_until="networkidle")
        tab.locator(".lib-list .lib-item:visible", has_text="actively exploited").first.click()
        shot(tab, "phone-library.png", 900)
        tab.close()

        # Reader: highlights beside notes, with the timer running. Last, because the timer session it starts
        # would otherwise show up, paused, in every later reader screenshot.
        tab = page()
        tab.goto(reader, wait_until="networkidle")
        tab.click("#focus-start")
        shot(tab, "reader.png", 1500)
        tab.close()
        browser.close()
    server.shutdown()
    server.server_close()


if __name__ == "__main__":
    main()
