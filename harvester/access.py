"""Which stories are free to read, which a library card opens, and the page
notices that are not part of an article.

Access rules are used by the private export only: nothing about them reaches the
public demo. strip_notices() is also used before enrichment.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from harvester.config import ProfileConfig

# What can follow "- Published" in the BBC's byline: "1 day ago", "28 August 2024",
# or nothing on the line. Anything else is a bullet point of the story.
_BYLINE_WHEN = (
    r"\d{1,2} (?:(?:minute|hour|day)s? ago"
    r"|(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"(?: \d{4})?)"
)
# Lines a page's video player or consent wall leaves in the extracted text, plus
# that byline.
_NOTICE = re.compile(
    r"^(one of your browser extensions seems to be blocking the video player"
    r"|to display this content from .*you must enable"
    r"|please use chrome browser for a more accessible video player"
    r"|(watch|listen to) .{0,200}player above\.?$"
    # Sky Sports' cookie wall, one line each.
    r"|this content is provided by .{0,80}, which may be using cookies"
    r"|to show you this content, we need your permission to use cookies"
    r"|you can use the buttons below to amend your preferences to enable cookies"
    r"|unfortunately we have been unable to verify if you have consented to cookies"
    r"|to view this content you can use the button below to allow cookies"
    r"|- published\s*(?:" + _BYLINE_WHEN + r")?$)",
    re.IGNORECASE,
)
# Less than this is a caption or a video's blurb, not an article worth opening.
_MIN_ARTICLE_CHARS = 400


def strip_notices(text: str) -> str:
    """The text without the lines a video player or consent wall left in it."""
    kept = [line for line in text.splitlines() if not _NOTICE.match(line.strip())]
    return "\n".join(kept).strip()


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


def access_level(article: dict[str, Any], cfg: ProfileConfig) -> str:
    """What a reader can see without paying: free, metered or paywalled."""
    url = article.get("url") or ""
    if any(_matches(url, domain) for domain in cfg.paywalled_domains):
        return "paywalled"
    feed = next((f for f in cfg.feeds if f.name == article.get("feed_name")), None)
    return feed.access if feed else "free"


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
    text = strip_notices(article["extracted_text"])
    return text if len(text) >= _MIN_ARTICLE_CHARS else None
