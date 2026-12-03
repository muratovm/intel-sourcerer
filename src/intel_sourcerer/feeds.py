"""Fetch and normalize RSS/Atom feeds; fetching never persists reading state."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from calendar import timegm
from email.utils import parsedate_to_datetime
from math import ceil
from urllib.parse import urljoin, urlsplit, urlunsplit

import feedparser
import httpx

from .net_safety import MAX_RESPONSE_BYTES, public_only, read_bounded_bytes_async


@dataclass(frozen=True)
class FeedSource:
    name: str
    url: str


CHALLENGE_HEADERS = ("x-vercel-mitigated", "cf-mitigated", "x-amzn-waf-action")
# Longest Retry-After worth holding a request open for. Anything longer waits for a later run.
MAX_RETRY_WAIT = 15
BOT_CHECK_PAUSE = 6 * 3600
RATE_LIMIT_PAUSE = 3600
MAX_PAUSE = 24 * 3600


def error_text(exc: BaseException) -> str:
    """One readable line for a failed fetch or parse, short enough for the sources report."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{exc.response.status_code} {exc.response.reason_phrase} from {exc.response.url.host}"
    if isinstance(exc, (httpx.HTTPError, ValueError)):
        return str(exc) or type(exc).__name__
    # Anything else is a bug or a page shape nobody planned for, so name the exception too.
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


@dataclass(frozen=True)
class Refusal:
    """A site saying not to ask right now, with how long to leave it alone."""
    message: str
    pause_seconds: int
    retry_wait: int | None = None


@dataclass(frozen=True)
class FeedCache:
    """Persist these validators only after successfully storing returned articles."""
    etag: str | None = None
    last_modified: str | None = None


@dataclass(frozen=True)
class Article:
    source: str
    title: str
    url: str
    external_id: str
    published_at: datetime | None
    updated_at: datetime | None
    author: str | None
    summary_html: str
    # The full post when the feed carries one (content:encoded), used when the page itself is blocked.
    content_html: str = ""


@dataclass
class FeedResult:
    source: FeedSource
    articles: list[Article] = field(default_factory=list)
    cache: FeedCache = field(default_factory=FeedCache)
    checked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    not_modified: bool = False
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    refusal: Refusal | None = None


class Refused(Exception):
    def __init__(self, refusal: Refusal):
        super().__init__(refusal.message)
        self.refusal = refusal


def retry_after_seconds(value: str | None, now: datetime | None = None) -> int | None:
    """Retry-After is either a number of seconds or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, ceil((when - (now or datetime.now(timezone.utc))).total_seconds()))


def refusal_from(response: httpx.Response) -> Refusal | None:
    """Tell a site's refusal apart from an ordinary failure. A challenge won't clear by retrying."""
    if any(response.headers.get(header, "").lower() == "challenge" for header in CHALLENGE_HEADERS):
        return Refusal("blocked by the site's bot check", BOT_CHECK_PAUSE)
    wait = retry_after_seconds(response.headers.get("retry-after"))
    # A 503 without Retry-After is just an outage, which the next run can try again.
    if response.status_code == 429 or (response.status_code == 503 and wait is not None):
        pause = min(MAX_PAUSE, max(wait or RATE_LIMIT_PAUSE, 60))
        return Refusal("rate limited by the site", pause, wait if wait is not None and wait <= MAX_RETRY_WAIT else None)
    return None


async def polite_get(client: httpx.AsyncClient, url: str, *, max_bytes: int = MAX_RESPONSE_BYTES) -> httpx.Response:
    """GET once, and once more only if the site named a short wait, streaming with a byte limit."""
    for attempt in range(2):
        wait = None
        async with client.stream("GET", url) as response:
            refused = refusal_from(response)
            if refused and refused.retry_wait is not None and attempt == 0:
                wait = refused.retry_wait
            elif refused:
                raise Refused(refused)
            else:
                response.raise_for_status()
                body = await read_bounded_bytes_async(
                    response, max_bytes, f"Article exceeds {max_bytes} bytes."
                )
                headers = response.headers.copy()
                for header in ("content-encoding", "content-length", "transfer-encoding"):
                    headers.pop(header, None)
                return httpx.Response(
                    response.status_code,
                    headers=headers,
                    content=body,
                    request=response.request,
                    history=response.history,
                )
        await asyncio.sleep(wait)
    raise AssertionError("Unreachable")


TRACKING_PARAMS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "ref_src", "ref_url", "igshid"})


def _web_url(value: str, base: str) -> str | None:
    from urllib.parse import parse_qsl, urlencode

    url = urlsplit(urljoin(base, value))
    if url.scheme not in {"http", "https"} or not url.hostname:
        return None
    query = url.query
    if query:
        cleaned = [
            (k, v)
            for k, v in parse_qsl(query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
        ]
        query = urlencode(cleaned, doseq=True)
    return urlunsplit((url.scheme, url.netloc, url.path, query, ""))


def _date(value, raw: str | None = None) -> datetime | None:
    if value is not None:
        try:
            return datetime.fromtimestamp(timegm(value), timezone.utc)
        except (ValueError, OverflowError, TypeError):
            pass
    if raw:
        cleaned = " ".join(str(raw).split())
        for fmt in (
            "%b %d, %Y %H:%M:%S%z",
            "%B %d, %Y %H:%M:%S%z",
            "%b %d, %Y %H:%M:%S",
            "%B %d, %Y %H:%M:%S",
            "%b %d, %Y",
            "%B %d, %Y",
        ):
            try:
                parsed = datetime.strptime(cleaned, fmt)
                return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        try:
            parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
            return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def parse_feed(data: bytes, source: FeedSource, *, base_url: str | None = None) -> tuple[list[Article], list[str]]:
    """Parse feed bytes without network access. HTML remains untrusted source data."""
    parsed = feedparser.parse(data)
    if not parsed.version:
        raise ValueError("Response is not a recognized RSS or Atom feed")
    warnings = []
    if parsed.get("bozo"):
        warnings.append(f"Feed parsing warning: {parsed.get('bozo_exception')}")
    articles, seen = [], set()
    for entry in parsed.entries:
        link = entry.get("link", "")
        url = _web_url(link, base_url or source.url) if link else None
        if not url:
            warnings.append("Skipped entry without a valid HTTP article link")
            continue
        if url in seen:
            continue
        seen.add(url)
        articles.append(Article(
            source=source.name,
            title=entry.get("title", "").strip() or "Untitled",
            url=url,
            external_id=entry.get("id") or url,
            published_at=_date(entry.get("published_parsed"), entry["published"] if "published" in entry else None),
            updated_at=_date(
                entry["updated_parsed"] if "updated_parsed" in entry else None,
                entry["updated"] if "updated" in entry else None,
            ),
            author=entry.get("author"),
            summary_html=entry.get("summary", ""),
            content_html=next((c.get("value", "") for c in entry.get("content") or [] if "html" in c.get("type", "")), ""),
        ))
    return articles, warnings


async def fetch_feed(
    client: httpx.AsyncClient,
    source: FeedSource,
    cache: FeedCache | None = None,
    *,
    max_bytes: int = 5_000_000,
) -> FeedResult:
    """Return a per-source result, including recoverable HTTP/parse failures.

    The caller owns the shared client and retry scheduling. Failed checks retain
    previous validators. A 304 means unchanged, not an empty replacement feed.
    """
    previous = cache or FeedCache()
    result = FeedResult(source=source, cache=previous)
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    headers = {"User-Agent": "IntelSourcerer/0.1", "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml"}
    if previous.etag:
        headers["If-None-Match"] = previous.etag
    if previous.last_modified:
        headers["If-Modified-Since"] = previous.last_modified
    try:
        for attempt in range(2):
            wait = None
            async with client.stream("GET", source.url, headers=headers, follow_redirects=True, timeout=20) as response:
                if response.status_code == 304:
                    result.not_modified = True
                    result.cache = FeedCache(response.headers.get("etag", previous.etag), response.headers.get("last-modified", previous.last_modified))
                    return result
                refused = refusal_from(response)
                if refused and refused.retry_wait is not None and attempt == 0:
                    wait = refused.retry_wait
                elif refused:
                    result.refusal = refused
                    result.error = refused.message
                    return result
                else:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > max_bytes:
                            raise ValueError(f"Feed exceeds {max_bytes} bytes")
                        body.extend(chunk)
                    result.articles, result.warnings = await asyncio.to_thread(parse_feed, bytes(body), source, base_url=str(response.url))
                    result.cache = FeedCache(response.headers.get("etag"), response.headers.get("last-modified"))
                    return result
            await asyncio.sleep(wait)
    # A feed that fails in any way is this source's problem, never the whole run's.
    except Exception as exc:
        result.error = error_text(exc)
    return result


async def fetch_feeds(
    sources: list[FeedSource] | tuple[FeedSource, ...],
    caches: dict[str, FeedCache] | None = None,
    *,
    concurrency: int = 4,
    client: httpx.AsyncClient | None = None,
) -> list[FeedResult]:
    """Check feeds concurrently with a shared connection pool and bounded load."""
    if concurrency < 1:
        raise ValueError("concurrency must be positive")
    gate = asyncio.Semaphore(concurrency)

    async def collect(shared):
        async def one(source):
            async with gate:
                return await fetch_feed(shared, source, (caches or {}).get(source.url))
        return await asyncio.gather(*(one(source) for source in sources))

    if client is not None:
        return await collect(client)
    async with public_only(httpx.AsyncClient(trust_env=False)) as shared:
        return await collect(shared)
