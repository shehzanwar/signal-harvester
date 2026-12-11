from __future__ import annotations

import logging
from typing import Any

from harvester.notify import notify
from harvester.sources.rss import RSSSource
from harvester.stages.context import RunContext

log = logging.getLogger(__name__)

# A feed that has failed this many runs in a row is reported. Only the run that
# reaches the number reports it, so one broken feed sends one message, not one a day.
_DEAD_AFTER_RUNS = 3


def _alert_dead_feeds(profile: str, health: list[dict[str, Any]]) -> None:
    dead = [f for f in health if f["consecutive_errors"] == _DEAD_AFTER_RUNS]
    if not dead:
        return
    notify(
        f"[{profile}] {len(dead)} feed(s) failing",
        "\n".join(f"{f['feed_name']}: {(f['last_error'] or '')[:150]}" for f in dead),
        tags="warning",
    )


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
    health = db.get_feed_health([fc.name for fc in cfg.feeds], silent_days=2.0)
    _alert_dead_feeds(cfg.profile, health)
    stale = [f for f in health if f["status"] in ("silent", "error")]
    for f in stale:
        log.warning(
            "feed_stale feed=%s status=%s last_checked=%s consecutive_errors=%d last_error=%s",
            f["feed_name"], f["status"], f["last_checked"],
            f["consecutive_errors"], (f["last_error"] or "")[:200],
        )
    return new_articles
