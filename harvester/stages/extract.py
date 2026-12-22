from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from harvester.browser_fetch import BrowserFetcher
from harvester.extract import extract_text
from harvester.stages.context import RunContext

log = logging.getLogger(__name__)


def extract_texts(ctx: RunContext, new_articles: list[dict[str, Any]]) -> None:
    """Stage 2: download and extract article text in parallel."""
    db, counts = ctx.db, ctx.counts

    feeds = {f.name: f for f in ctx.cfg.feeds}
    browser = BrowserFetcher()

    # -- Stage 2: Extract (parallel I/O) -------------------------------------
    def _do_extract(art: dict[str, Any]) -> tuple[str, Exception | None]:
        try:
            feed = feeds.get(art.get("feed_name", ""))
            text = extract_text(
                art["url"],
                art.get("summary", ""),
                feed.extract if feed else "plain",
                browser,
                feed.extract_skip if feed else (),
            )
            db.update_extracted(art["id"], text)
            return art["id"], None
        except Exception as exc:
            db.mark_failed(art["id"], "failed_extract")
            return art["id"], exc

    with ThreadPoolExecutor(max_workers=8) as pool:
        extract_futures = {pool.submit(_do_extract, art): art for art in new_articles}
        for future in as_completed(extract_futures):
            art_id, exc = future.result()
            if exc is not None:
                log.warning("extract_failed id=%s error=%s", art_id, exc)
                counts["failed_extract"] += 1
                ctx.capture("unavailable", art_id, "failed_extract")
