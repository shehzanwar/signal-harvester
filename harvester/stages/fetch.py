from __future__ import annotations

import logging
from typing import Any

from harvester.sources.rss import RSSSource
from harvester.stages.context import RunContext

log = logging.getLogger(__name__)


def fetch_articles(ctx: RunContext) -> list[dict[str, Any]]:
    """Stage 1: fetch feeds, store new articles, warn about stale feeds. Returns the new articles."""
    cfg, db, counts = ctx.cfg, ctx.db, ctx.counts

    # -- Stage 1: Fetch -------------------------------------------------------
    source = RSSSource(cfg, validators=db.get_feed_validators())
    raw_articles, feed_health = source.fetch()
    db.save_feed_health(feed_health)
    counts["fetched"] = len(raw_articles)
    new_articles = db.insert_new_articles(raw_articles)
    # Only after the articles are stored: see RSSSource.new_validators.
    db.save_feed_validators(source.new_validators)
    counts["new"] = len(new_articles)
    log.info("fetch_done fetched=%d new=%d", counts["fetched"], counts["new"])

    # Feed health had storage + an API endpoint but nothing ever consumed it to
    # actually flag a dying feed — a feed silently returning zero articles for
    # weeks was invisible short of someone opening the dashboard's health tab.
    # 48h (not the API's 3-day display default) so this fires while it's still
    # a same-week fix, not a "when did this even break" investigation.
    stale = [
        f for f in db.get_feed_health([fc.name for fc in cfg.feeds], silent_days=2.0)
        if f["status"] in ("silent", "error")
    ]
    for f in stale:
        log.warning(
            "feed_stale feed=%s status=%s last_checked=%s consecutive_errors=%d last_error=%s",
            f["feed_name"], f["status"], f["last_checked"],
            f["consecutive_errors"], (f["last_error"] or "")[:200],
        )
    return new_articles
