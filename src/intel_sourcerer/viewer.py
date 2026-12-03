"""Stateless frontend server: templates locally, private data over HTTP.

No database, account store, source config, or uploaded files are opened here.
The browser talks to this origin; only this server knows the backend address
and service key. Session cookies are forwarded, never interpreted or stored.
"""
from .article_links import read_path_id

import argparse
import json
import os
import threading
from html import escape
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from .guest_routes import guest_option
from .http_common import (
    SHARED_STATIC_FILES as STATIC_FILES,
    build_csp,
    is_safe_proxy_path,
    post_size_limit,
    send_security_headers,
)
from .net_safety import BoundedHTTPServer, client_address, env_flag, forwarded_https, trusted_proxies
from .templates import SETUP_FIELD, UI_ROOT, load_template, render_template

CSP = build_csp(include_pwa=False, ancestors="'none'")
FORWARDED_HEADERS = (
    "Cookie",
    "Content-Type",
    "X-CSRF-Token",
    "X-Filename",
    "X-Article-URL",
    "Range",
    "If-Range",
)
RESPONSE_HEADERS = (
    "Content-Type",
    "Location",
    "Set-Cookie",
    "Accept-Ranges",
    "Content-Range",
    "Content-Disposition",
)


def create_viewer(backend_url, service_key, port=8765, host="127.0.0.1"):
    """Serve the frontend against one explicitly configured private backend."""
    parsed = urlsplit(backend_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError(
            "Backend URL must be an HTTP(S) origin, without a path or credentials."
        )
    if not service_key or len(service_key) < 32:
        raise ValueError(
            "Set INTEL_BACKEND_KEY to a secret of at least 32 characters for both services."
        )
    backend_url = backend_url.rstrip("/")

    proxies = trusted_proxies()
    secure_cookies = env_flag("INTEL_SECURE_COOKIES")
    upload_slots = threading.BoundedSemaphore(2)

    def backend_client(timeout):
        """Fresh Client per request prevents cross-user cookie jars and concurrent transport close races."""
        return httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False)

    class ViewerHandler(BaseHTTPRequestHandler):
        timeout = 30

        def over_https(self):
            return secure_cookies or forwarded_https(self.client_address[0], self.headers, proxies)

        def upstream_headers(self):
            headers = {
                name: self.headers[name]
                for name in FORWARDED_HEADERS
                if name in self.headers
            }
            # Client-supplied service keys and forwarding headers are never trusted.
            headers.update(
                {
                    "X-Intel-Service-Key": service_key,
                    "X-Intel-Client-IP": client_address(self.client_address[0], self.headers, proxies),
                    "X-Intel-Client-Proto": "https" if self.over_https() else "http",
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                }
            )
            return headers

        def reply(
            self,
            body="",
            status=200,
            content_type="text/html; charset=utf-8",
            headers=None,
        ):
            body = body.encode() if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.security_headers()
            for name, value in getattr(self, "session_cookies", []):
                self.send_header(name, value)
            for name, value in headers or []:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def security_headers(self):
            send_security_headers(self, csp=CSP, over_https=self.over_https())

        def redirect(self, location):
            self.reply(status=303, headers=[("Location", location)])

        def json_error(self, message, status):
            # Uploads read errors as JSON, so plain text would hide the real message.
            self.close_connection = True
            self.reply(json.dumps({"error": message}), status, "application/json")

        def may_upload(self):
            """Upload slots are scarce, so strangers must not be able to hold them with slow requests."""
            with backend_client(30) as client:
                response = client.get(
                    backend_url + "/api/viewer-session", headers=self.upstream_headers()
                )
            # A backend without accounts has no such route and no sign-in to check.
            if response.status_code == 404:
                return True
            response.raise_for_status()
            return bool(response.json().get("user"))

        def model(self, path):
            with backend_client(30) as client:
                response = client.get(
                    backend_url + path, headers=self.upstream_headers()
                )
            cookies = getattr(self, "session_cookies", [])
            cookies.extend(
                ("Set-Cookie", value)
                for value in response.headers.get_list("set-cookie")
            )
            self.session_cookies = cookies
            if response.status_code == 401:
                self.redirect("/login")
                return None
            response.raise_for_status()
            return response.json()

        def render_login(self, session, setup=False, error="", status=200):
            content = render_template(
                "auth/form.html",
                action="/auth/setup" if setup else "/auth/login",
                csrf=escape(session["csrf_token"], quote=True),
                autocomplete="new-password" if setup else "current-password",
                button="Create administrator" if setup else "Sign in",
                setup_field=SETUP_FIELD if setup and session.get("setup_code_required") else "",
            )
            content += guest_option()
            self.reply(
                render_template(
                    "auth/page.html",
                    title="Create your account" if setup else "Sign in",
                    description="The first account owns your existing library and can add other users."
                    if setup
                    else "Your library, notes, and reading history are private to your account.",
                    error=escape(error),
                    content=content,
                ),
                status,
            )

        def render_account(self, session, message="", status=200):
            user = session["user"]
            csrf = escape(session["csrf_token"], quote=True)
            content = render_template("auth/password.html", csrf=csrf)
            signout = render_template("auth/signout.html", username=escape(user["username"]), csrf=csrf)
            from .stats import render_stats_section

            data = self.model("/api/stats")
            if data is None:
                return
            # The viewer has no direct database access, so panels that need it show neutral values here.
            self.reply(
                render_template(
                    "auth/account-page.html",
                    csrf=csrf,
                    error=escape(message),
                    message="",
                    message_hidden="hidden",
                    content=content,
                    stats=render_stats_section(data),
                    signout=signout,
                    db_size="—",
                    media_size="—",
                    backups_label="Managed by the backend",
                    latest_backup="—",
                    timezone_label="—",
                    articles_count="—",
                    topics_count="—",
                    noted_count="—",
                    ai_badge_class="is-off",
                    ai_badge="Off",
                    ai_detail="Configure AI assist on the backend",
                    ai_panel="",
                    history_panel="",
                    sessions_label="Signed in",
                    logout_others_disabled="disabled",
                ),
                status,
            )

        def page(self, html, session):
            user = session["user"]
            html = html.replace("__TOKEN__", escape(session["csrf_token"], quote=True))
            html = html.replace("__USER_ID__", escape(user["id"], quote=True))
            html = html.replace("<!-- account-link -->", '<a href="/account">Account</a>')
            self.reply(html)

        def unavailable(self):
            message = "The account and article service is unavailable. Please try again shortly."
            if urlsplit(self.path).path.startswith("/api/"):
                self.reply(json.dumps({"error": message}), 502, "application/json")
            else:
                self.reply(
                    render_template(
                        "auth/page.html",
                        title="Sign-in service unavailable",
                        description="You can still read in a temporary guest session.",
                        error=message,
                        content=guest_option(),
                    ),
                    502,
                )

        def do_GET(self):
            try:
                self.get_page()
            except (httpx.HTTPError, ValueError, KeyError):
                self.unavailable()

        def get_page(self):
            path = urlsplit(self.path).path
            from .guest_routes import guest_page

            page = guest_page(path)
            if page is not None:
                body, content_type = page
                self.reply(body, content_type=content_type)
                return
            if path == "/health":
                self.reply(
                    '{"status":"ok","service":"viewer"}',
                    content_type="application/json",
                )
                return
            if path in STATIC_FILES:
                name, content_type = STATIC_FILES[path]
                self.reply((UI_ROOT / name).read_bytes(), content_type=content_type)
                return
            if path == "/brand-icon.png":
                self.reply(
                    (UI_ROOT.parent / "brand-icon.png").read_bytes(),
                    content_type="image/png",
                )
                return
            if (
                path.startswith(("/api/", "/pdf-assets/", "/local-media/"))
                or path in {"/export", "/export-topic"}
            ):
                self.proxy("GET")
                return
            if path not in {
                "/",
                "/login",
                "/setup",
                "/account",
                "/library",
                "/indicators",
                "/topics",
                "/topic",
                "/sources",
                "/stats",
            }:
                self.reply("Not found", 404)
                return
            session = self.model("/api/viewer-session")
            if session is None:
                return
            user = session["user"]
            if path in {"/login", "/setup"}:
                if user:
                    self.redirect("/")
                elif path == "/setup" and not session["setup_required"]:
                    self.redirect("/login")
                else:
                    self.render_login(session, path == "/setup")
                return
            if not user:
                self.redirect("/setup" if session["setup_required"] else "/login")
                return
            if path == "/account":
                self.render_account(session)
                return
            if path == "/" or read_path_id(path):
                self.page(load_template("workspace/index.html"), session)
                return
            params = parse_qs(urlsplit(self.path).query)
            if path == "/library":
                from .library import render_library_rows

                selected = params.get("selected", [""])[0]
                q = params.get("q", [""])[0]
                query_args = {}
                if selected:
                    query_args["selected"] = selected
                if q:
                    query_args["q"] = q
                api_path = "/api/library?" + urlencode(query_args) if query_args else "/api/library"
                data = self.model(api_path)
                if data is None:
                    return
                fts_urls = set(data["fts_urls"]) if "fts_urls" in data and data["fts_urls"] is not None else None
                html = render_library_rows(
                    data["articles"],
                    q,
                    params.get("notes", [""])[0] == "1",
                    selected,
                    session["csrf_token"],
                    params.get("tag", [""])[0],
                    data.get("storage"),
                    params.get("type", [""])[0],
                    params.get("progress", [""])[0] == "1",
                    page=params.get("page", ["1"])[0],
                    fts_urls=fts_urls,
                    unread_only=params.get("unread", [""])[0] == "1",
                    source=params.get("source", [""])[0],
                    topic=params.get("topic", [""])[0],
                    days=params.get("days", [""])[0],
                    origin=params.get("origin", [""])[0],
                    pir=params.get("pir", [""])[0],
                )
            elif path == "/indicators":
                from .indicators import indicator_options, render_indicators_page

                options = indicator_options(params)
                query_args = {k: params[k][0] for k in ("q", "kind", "kev", "days", "sort", "limit") if params.get(k, [""])[0]}
                api_path = "/api/indicators" + ("?" + urlencode(query_args) if query_args else "")
                data = self.model(api_path)
                if data is None:
                    return
                html = render_indicators_page(data, options=options, csrf_token=session["csrf_token"])
            elif path == "/topics":
                from .topics import render_topics

                data = self.model("/api/topics")
                if data is None:
                    return
                html = render_topics(
                    data["topics"],
                    params.get("q", [""])[0],
                    params.get("status", [""])[0],
                    session["csrf_token"],
                )
            elif path == "/topic":
                from .topics import render_topic

                data = self.model("/api/topic?" + urlencode({"id": params.get("id", [""])[0]}))
                if data is None:
                    return
                html = render_topic(data, session["csrf_token"])
            elif path == "/sources":
                from .config import PublisherSource
                from .source_view import render_sources_list

                data = self.model("/api/sources")
                if data is None:
                    return
                html = render_sources_list(
                    [PublisherSource(**source) for source in data["sources"]],
                    session["csrf_token"],
                    health=data.get("health"),
                    excluded=data.get("excluded"),
                    filters=data.get("filters"),
                )
            else:
                self.redirect("/account")
                return
            self.page(html, session)

        def prepare_guest(self):
            from .guest_routes import prepare_guest

            result, status = prepare_guest(
                self.headers, self.rfile, client_address(self.client_address[0], self.headers, proxies)
            )
            self.reply(json.dumps(result), status, "application/json")

        def do_POST(self):
            path = urlsplit(self.path).path
            if path == "/guest/prepare":
                self.prepare_guest()
                return
            if not path.startswith(("/api/", "/auth/")):
                self.reply("Not found", 404)
                return
            upload_acquired = False
            body = None
            try:
                length = int(self.headers.get("Content-Length", "0"))
                limit = post_size_limit(path)
                if not 0 < length <= limit or "Transfer-Encoding" in self.headers:
                    self.json_error("Invalid request size", 413)
                    return
                if path in {"/api/file-upload", "/api/pdf-upload", "/api/transcript-audio"}:
                    if not self.may_upload():
                        self.json_error("Please sign in.", 401)
                        return
                    upload_acquired = upload_slots.acquire(blocking=False)
                    if not upload_acquired:
                        self.json_error("Another upload is in progress. Try again shortly.", 429)
                        return
                body = self.rfile.read(length)
                if len(body) != length:
                    raise ValueError("Incomplete request")
                self.proxy("POST", body)
            except (httpx.HTTPError, ValueError):
                self.unavailable()
            finally:
                body = None
                if upload_acquired:
                    upload_slots.release()

        def proxy(self, method, body=None):
            if not is_safe_proxy_path(self.path):
                self.reply("Invalid path", 400)
                return
            with (
                backend_client(300) as client,
                client.stream(
                    method,
                    backend_url + self.path,
                    headers=self.upstream_headers(),
                    content=body,
                ) as response,
            ):
                if (
                    self.path.startswith("/auth/")
                    and response.headers.get("content-type", "").startswith(
                        "application/json"
                    )
                    and response.status_code in {200, 400}
                ):
                    result = response.read()
                    result = json.loads(result)
                    session = self.model("/api/viewer-session")
                    if session is None:
                        return
                    if result.get("page") == "account" and session["user"]:
                        self.render_account(
                            session,
                            result.get("message", result.get("error", "")),
                            response.status_code,
                        )
                    else:
                        self.render_login(
                            session,
                            result.get("page") == "setup",
                            result.get("error", ""),
                            response.status_code,
                        )
                    return
                self.send_response(response.status_code)
                self.security_headers()
                for name in RESPONSE_HEADERS:
                    for value in response.headers.get_list(name):
                        self.send_header(name, value)
                if "content-length" in response.headers:
                    self.send_header(
                        "Content-Length", response.headers["content-length"]
                    )
                else:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                for chunk in response.iter_raw():
                    self.wfile.write(chunk)

    return BoundedHTTPServer((host, port), ViewerHandler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backend-url",
        default=os.environ.get("INTEL_BACKEND_URL", "http://127.0.0.1:8766"),
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--article",
        action="append",
        default=[],
        help="Start a frontend-only temporary queue; repeat for multiple URLs or files",
    )
    parser.add_argument(
        "--articles", help="JSON list for a frontend-only temporary session"
    )
    args = parser.parse_args()
    key = os.environ.get("INTEL_BACKEND_KEY", "")
    try:
        if args.article or args.articles:
            from .temporary import create_temporary_viewer, load_inputs

            server = create_temporary_viewer(
                load_inputs(args.article, args.articles), args.port, args.host
            )
        else:
            server = create_viewer(args.backend_url, key, args.port, args.host)
    except (ValueError, OSError, httpx.HTTPError) as exc:
        parser.error(str(exc))
    print(
        f"Intel Sourcerer viewer: http://{args.host}:{server.server_port}", flush=True
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
