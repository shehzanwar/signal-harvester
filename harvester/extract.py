from __future__ import annotations

import logging
import re
from collections.abc import Sequence

import trafilatura

from harvester.browser_fetch import BrowserFetcher

log = logging.getLogger(__name__)

_MIN_EXTRACTED_CHARS = 200


def extract_text(
    url: str,
    fallback: str = "",
    method: str = "plain",
    browser: BrowserFetcher | None = None,
    skip_parts: Sequence[str] = (),
) -> str:
    """
    Extract main article text from URL via trafilatura.
    With method "browser_like", a Chrome-like fetch is tried when the plain fetch gave no
    full text (teaser, 401, 403), unless the link holds one of skip_parts.
    Falls back to the feed-level summary if extraction yields too little content.
    Records summary_source in a leading tag so callers know which path fired.
    """
    try:
        text = _from_html(url, trafilatura.fetch_url(url))
        if text:
            return text
    except Exception as exc:
        log.warning("extract_error url=%s error=%s", url, exc)

    if method == "browser_like" and browser is not None and not _skipped(url, skip_parts):
        try:
            text = _from_html(url, browser.fetch(url))
            if text:
                return text
        except Exception as exc:
            log.warning("extract_browser_error url=%s error=%s", url, exc)

    cleaned = _strip_html(fallback)
    if cleaned:
        log.debug("extract_fallback url=%s", url)
        return f"[feed summary]\n{cleaned}"
    return ""


def _skipped(url: str, skip_parts: Sequence[str]) -> bool:
    return any(part and part in url for part in skip_parts)


def _from_html(url: str, downloaded: str | bytes | None) -> str:
    """Full article text from fetched HTML, or "" when the page gave too little."""
    if not downloaded:
        return ""
    # Decode bytes with declared charset; fall back to utf-8 with replacement
    # to prevent mojibake (e.g. £ → �) from ASCII-misdetected pages.
    if isinstance(downloaded, bytes):
        downloaded = downloaded.decode("utf-8", errors="replace")
    text = trafilatura.extract(
        downloaded,
        include_comments=False,
        include_tables=False,
        favor_recall=True,
    )
    if text and len(text.strip()) >= _MIN_EXTRACTED_CHARS:
        return text.strip()
    log.debug("trafilatura_short url=%s len=%d", url, len(text or ""))
    return ""


def _strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", clean).strip()
