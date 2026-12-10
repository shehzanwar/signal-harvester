"""Which stories are free to read, and which a library card opens.

Used by the private reader only: nothing here is exported to the public demo.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from harvester.config import ProfileConfig


def _matches(url: str, domain: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    domain = domain.lower()
    return host == domain or host.endswith("." + domain)


def library_link(url: str, cfg: ProfileConfig) -> dict[str, str] | None:
    """The library's access page for the outlet behind `url`, if it covers it."""
    for library in cfg.libraries.values():
        for domain, access_url in library.links.items():
            if _matches(url, domain):
                return {"name": library.name, "url": access_url}
    return None


def is_free(article: dict[str, Any], cfg: ProfileConfig) -> bool:
    """True when the story's text may be shown in the reader view.

    The link's domain is checked as well as the feed's flag, because aggregator
    feeds (Hacker News, Reddit) link out to paywalled outlets.
    """
    url = article.get("url") or ""
    feed = next((f for f in cfg.feeds if f.name == article.get("feed_name")), None)
    if feed is None or feed.access != "free":
        return False
    if any(_matches(url, domain) for domain in cfg.paywalled_domains):
        return False
    return library_link(url, cfg) is None
