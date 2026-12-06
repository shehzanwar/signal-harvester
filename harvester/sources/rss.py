from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
import httpx

from harvester.config import FeedConfig, ProfileConfig

log = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": "signal-harvester/0.1 (+https://github.com/shehzad/signal-harvester)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
}
_TIMEOUT = 30.0

# Conditional GET (ETag / Last-Modified). A cached validator older than this is
# ignored so every feed gets a full re-download at least weekly — a safety net
# against a server whose validators go stale or a bug that would otherwise hide
# new items indefinitely behind a 304.
_MAX_VALIDATOR_AGE = timedelta(days=7)

# Reddit rate-limits RSS (.rss endpoints, not just the JSON API) to ~1 req/min
# regardless of User-Agent. Feeds are otherwise fetched back-to-back with no
# delay, which is fine across distinct domains but would 429 every Reddit
# subreddit feed after the first if several are configured. This throttle
# only fires for reddit.com URLs — other feeds are unaffected.
class _RedditThrottle:
    def __init__(self, interval: float = 62.0) -> None:
        self._interval = interval
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last
            if elapsed < self._interval:
                time.sleep(self._interval - elapsed)
            self._last = time.monotonic()


_reddit_throttle = _RedditThrottle()


@dataclass
class _FeedResult:
    articles: list[dict[str, Any]]
    # What this feed currently serves. On a 304 we didn't download it, so this is the
    # count remembered from the last full fetch — keeps feed-health ("silent") semantics
    # identical to before conditional GET: an unchanged feed is alive, not silent.
    article_count: int
    not_modified: bool = False


class RSSSource:
    def __init__(
        self,
        cfg: ProfileConfig,
        validators: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._feeds = cfg.feeds
        self._default_max = cfg.max_articles_per_feed
        # url -> {etag, last_modified, article_count, max_articles, updated_at}, as
        # stored from earlier runs (see Database.get_feed_validators).
        self._validators = validators or {}
        # Validators learned from full (200) responses this run. The caller persists
        # these only AFTER the fetched articles are safely stored, so a crash between
        # fetch and insert can't leave a feed answering 304 for items we never saved.
        self.new_validators: dict[str, dict[str, Any]] = {}

    def fetch(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return (articles, health_records).

        health_records: one dict per feed with feed_name, checked_at,
        article_count (raw count before DB dedup), and error (None on success).
        """
        articles: list[dict[str, Any]] = []
        health: list[dict[str, Any]] = []
        checked_at = datetime.now(UTC).isoformat()
        not_modified = 0
        for feed_cfg in self._feeds:
            try:
                cap = feed_cfg.max_articles if feed_cfg.max_articles is not None else self._default_max
                result = self._fetch_feed(feed_cfg, cap)
                articles.extend(result.articles)
                if result.not_modified:
                    not_modified += 1
                    log.info("feed_not_modified feed=%s", feed_cfg.name)
                else:
                    log.info("feed_fetched feed=%s count=%d cap=%d", feed_cfg.name, len(result.articles), cap)
                health.append({
                    "feed_name": feed_cfg.name,
                    "checked_at": checked_at,
                    "article_count": result.article_count,
                    "error": None,
                })
            except Exception as exc:
                log.warning("feed_failed feed=%s error=%s", feed_cfg.name, exc)
                health.append({
                    "feed_name": feed_cfg.name,
                    "checked_at": checked_at,
                    "article_count": 0,
                    "error": str(exc)[:500],
                })
        log.info("feeds_conditional_get not_modified=%d downloaded=%d", not_modified, len(self._feeds) - not_modified)
        return articles, health

    def _conditional_headers(self, feed_cfg: FeedConfig, max_articles: int) -> dict[str, str]:
        """If-None-Match / If-Modified-Since for a feed, or {} to force a full fetch."""
        v = self._validators.get(feed_cfg.url)
        if not v or v.get("max_articles") != max_articles:
            return {}  # never fetched, or the per-feed cap changed (cached count would be stale)
        try:
            age = datetime.now(UTC) - datetime.fromisoformat(v["updated_at"])
        except (KeyError, TypeError, ValueError):
            return {}
        if age > _MAX_VALIDATOR_AGE:
            return {}
        headers = {}
        if v.get("etag"):
            headers["If-None-Match"] = v["etag"]
        if v.get("last_modified"):
            headers["If-Modified-Since"] = v["last_modified"]
        return headers

    def _fetch_feed(self, feed_cfg: FeedConfig, max_articles: int) -> _FeedResult:
        is_reddit = "reddit.com" in feed_cfg.url
        if is_reddit:
            _reddit_throttle.wait()
        request_headers = {**_HEADERS, **self._conditional_headers(feed_cfg, max_articles)}
        try:
            resp = httpx.get(
                feed_cfg.url,
                headers=request_headers,
                timeout=_TIMEOUT,
                follow_redirects=True,
            )
            if is_reddit and resp.status_code == 429:
                # Throttle interval (62s) should already prevent this, but retry
                # once with a fixed backoff as a safety net against clock drift
                # or an overlapping external request against the same account.
                log.debug("reddit_rss_429 feed=%s retrying_after=70s", feed_cfg.name)
                time.sleep(70)
                resp = httpx.get(feed_cfg.url, headers=request_headers, timeout=_TIMEOUT, follow_redirects=True)
            if resp.status_code == 304 and feed_cfg.url in self._validators:
                cached = self._validators[feed_cfg.url]
                return _FeedResult([], int(cached.get("article_count") or 0), not_modified=True)
            if resp.status_code == 304:
                raise RuntimeError("unexpected 304 Not Modified (no cached validators were sent)")
            resp.raise_for_status()
            content = resp.content
        except httpx.HTTPError as exc:
            raise RuntimeError(f"HTTP error: {exc}") from exc

        parsed = feedparser.parse(content)
        if parsed.bozo and not parsed.entries:
            raise RuntimeError(f"Feed parse error: {parsed.bozo_exception}")

        fetched_at = datetime.now(UTC).isoformat()
        articles = []
        # feedparser returns entries newest-first; slice to cap before looping
        for entry in parsed.entries[:max_articles]:
            url = _canonical_url(entry)
            if not url:
                continue
            articles.append({
                "feed_name": feed_cfg.name,
                "url": url,
                "guid": entry.get("id") or url,
                "title": (entry.get("title") or "(no title)").strip(),
                "published_at": _parse_date(entry),
                "fetched_at": fetched_at,
                "summary": _feed_summary(entry),
            })
        # Remember this response's validators (None if the server sends neither, which
        # also clears any stale cached ones).
        self.new_validators[feed_cfg.url] = {
            "etag": resp.headers.get("ETag"),
            "last_modified": resp.headers.get("Last-Modified"),
            "article_count": len(articles),
            "max_articles": max_articles,
            "updated_at": fetched_at,
        }
        return _FeedResult(articles, len(articles))


def _canonical_url(entry: Any) -> str | None:
    url = entry.get("link") or entry.get("id") or ""
    return url if url.startswith("http") else None


def _parse_date(entry: Any) -> str | None:
    raw = entry.get("published") or entry.get("updated")
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw).astimezone(UTC)
        now = datetime.now(UTC)
        if dt > now:
            dt = now  # feeds occasionally publish with clock-skewed or future timestamps
        return dt.isoformat()
    except Exception:
        return raw  # return raw string rather than drop the date


def _feed_summary(entry: Any) -> str:
    content = entry.get("content")
    if content:
        return content[0].get("value", "")
    return entry.get("summary", "")
