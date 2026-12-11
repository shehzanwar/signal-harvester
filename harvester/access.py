"""Which stories are free to read, and which a library card opens.

Used by the private export only: nothing here reaches the public demo.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from harvester.config import ProfileConfig

# Lines a page's video player or consent wall leaves in the extracted text.
_NOTICE = re.compile(
    r"^(one of your browser extensions seems to be blocking the video player"
    r"|to display this content from .*you must enable"
    r"|please use chrome browser for a more accessible video player"
    r"|(watch|listen to) .{0,200}player above\.?$"
    r"|- published)",
    re.IGNORECASE,
)
# Less than this is a caption or a video's blurb, not an article worth opening.
_MIN_ARTICLE_CHARS = 400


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


def reader_text(article: dict[str, Any], cfg: ProfileConfig) -> str | None:
    """The text to show in the reader view, or None to offer no reader view."""
    if not article.get("extracted_text") or not is_free(article, cfg):
        return None
    kept = [
        line for line in article["extracted_text"].splitlines()
        if not _NOTICE.match(line.strip())
    ]
    text = "\n".join(kept).strip()
    return text if len(text) >= _MIN_ARTICLE_CHARS else None
