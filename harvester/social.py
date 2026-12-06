"""Pluggable social-signal providers.

Every provider returns the same shape: {source, score, comments, permalink}.
All are keyless and run on every pipeline run:
  - HN via Algolia search API
  - Lemmy via public search
  - Mastodon trending-links batch overlay

Reddit is NOT a provider here. reddit.com blocks unauthenticated .json
requests with a 403 anti-bot response regardless of User-Agent, and OAuth app
registration for new/personal projects has been locked down since mid-2026.
Reddit content is ingested as regular RSS feeds instead (subreddit .rss
endpoints — see the "Reddit r/..." entries in configs/profiles/daily-briefing.yaml),
which carry no score data. harvester/sources/rss.py has a reddit-specific
throttle for the ~1 req/min rate limit on those feed endpoints.

Twitter/X, YouTube, Bluesky and comment-text fetching were removed in v2: they
needed credentials or cookies that expire, and nothing downstream reads comment
text any more.

All failures are swallowed at DEBUG — social signals are optional enrichment.
Create one SocialFetcher per pipeline run (it does the Mastodon batch prefetch
once) and call .fetch(url) per article.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

log = logging.getLogger(__name__)

_UA = "signal-harvester/0.1 (local intelligence pipeline)"
_TIMEOUT = 15.0

_HN_SEARCH = "https://hn.algolia.com/api/v1/search"
_LEMMY_SEARCH = "https://lemmy.world/api/v3/search"
_MASTODON_TRENDS = "https://mastodon.social/api/v1/trends/links"

# Sources the pipeline still writes. Older rows from removed sources (twitter,
# youtube, bluesky) may linger in social_signals until pruned; readers filter on this.
ACTIVE_SOURCES = ("hn", "lemmy", "mastodon")


class _Throttle:
    """Minimum interval between calls, shared across threads."""

    def __init__(self, interval: float) -> None:
        self._interval = interval
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last
            if elapsed < self._interval:
                time.sleep(self._interval - elapsed)
            self._last = time.monotonic()


_lemmy_throttle = _Throttle(1.1)


def _norm_url(u: str) -> str:
    """Canonicalize a URL for cross-source matching (drop query/fragment/trailing slash)."""
    try:
        p = urlsplit(u.strip())
        return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), "", "")).lower()
    except Exception:
        return u.strip().lower()


# ── HN (no auth) ─────────────────────────────────────────────────────────────
def fetch_hn(url: str) -> dict[str, Any] | None:
    try:
        resp = httpx.get(
            _HN_SEARCH,
            params={"query": url, "restrictSearchableAttributes": "url"},
            headers={"User-Agent": _UA},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        hits = resp.json().get("hits", [])
        if not hits:
            return None
        score = sum(h.get("points", 0) or 0 for h in hits)
        comments = sum(h.get("num_comments", 0) or 0 for h in hits)
        best = max(hits, key=lambda h: h.get("points") or 0)
        return {
            "score": score,
            "comments": comments,
            "permalink": f"https://news.ycombinator.com/item?id={best.get('objectID', '')}",
        }
    except Exception as exc:
        log.debug("hn_fetch_failed url=%s err=%s", url[:60], exc)
        return None


# ── Lemmy (no auth) ──────────────────────────────────────────────────────────
def fetch_lemmy(url: str) -> dict[str, Any] | None:
    _lemmy_throttle.wait()
    try:
        resp = httpx.get(
            _LEMMY_SEARCH,
            params={"q": url, "type_": "Url", "limit": 10},
            headers={"User-Agent": _UA},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        posts = resp.json().get("posts", [])
        if not posts:
            return None
        score = sum(p.get("counts", {}).get("score", 0) or 0 for p in posts)
        comments = sum(p.get("counts", {}).get("comments", 0) or 0 for p in posts)
        best = max(posts, key=lambda p: p.get("counts", {}).get("score", 0) or 0)
        permalink = best.get("post", {}).get("ap_id") or "https://lemmy.world"
        return {"score": score, "comments": comments, "permalink": permalink}
    except Exception as exc:
        log.debug("lemmy_fetch_failed url=%s err=%s", url[:60], exc)
        return None


# ── Mastodon trending (batch, no auth) ───────────────────────────────────────
def fetch_mastodon_trending() -> dict[str, dict[str, Any]]:
    """One call per run: map normalized URL -> aggregated trending signal."""
    out: dict[str, dict[str, Any]] = {}
    try:
        resp = httpx.get(_MASTODON_TRENDS, headers={"User-Agent": _UA}, timeout=_TIMEOUT)
        resp.raise_for_status()
        for link in resp.json():
            url = link.get("url")
            if not url:
                continue
            hist = link.get("history", []) or []
            uses = sum(int(h.get("uses", 0) or 0) for h in hist)
            accounts = sum(int(h.get("accounts", 0) or 0) for h in hist)
            if uses == 0 and accounts == 0:
                continue
            out[_norm_url(url)] = {
                "score": uses,
                "comments": accounts,
                "permalink": "https://mastodon.social/explore",
            }
    except Exception as exc:
        log.debug("mastodon_trends_failed err=%s", exc)
    return out


class SocialFetcher:
    """Aggregates all providers. Construct once per run."""

    def __init__(self) -> None:
        self._mastodon = fetch_mastodon_trending()
        log.info("social_providers enabled=%s mastodon_links=%d", list(ACTIVE_SOURCES), len(self._mastodon))

    def fetch(self, url: str) -> list[dict[str, Any]]:
        signals: list[dict[str, Any]] = []
        hn = fetch_hn(url)
        if hn:
            signals.append({"source": "hn", **hn})
        lemmy = fetch_lemmy(url)
        if lemmy:
            signals.append({"source": "lemmy", **lemmy})
        mast = self._mastodon.get(_norm_url(url))
        if mast:
            signals.append({"source": "mastodon", **mast})
        return signals
