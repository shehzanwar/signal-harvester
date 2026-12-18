from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from harvester.notify import notify
from harvester.sources.rss import RSSSource
from harvester.stages.context import RunContext
from harvester.store.db import Database

log = logging.getLogger(__name__)

# A feed that has failed this many runs in a row is reported: one message per outage.
_DEAD_AFTER_RUNS = 3
# On a new feed's first read, entries older than this are left out.
_BACKLOG_AGE = timedelta(days=3)


def _alert_dead_feeds(db: Database, profile: str, health: list[dict[str, Any]]) -> None:
    alerted = db.get_alerted_feeds()
    # A successful read ends the outage, so the next one is reported again.
    db.clear_feed_alerts(
        [f["feed_name"] for f in health if f["last_checked"] and not f["consecutive_errors"]]
    )
    dead = [
        f for f in health
        if f["consecutive_errors"] >= _DEAD_AFTER_RUNS and f["feed_name"] not in alerted
    ]
    if not dead:
        return
    delivered = notify(
        f"[{profile}] {len(dead)} feed(s) failing",
        "\n".join(f"{f['feed_name']}: {(f['last_error'] or '')[:150]}" for f in dead),
        tags="warning",
    )
    # Not delivered (ntfy down, or no topic set): try again on the next run.
    if delivered:
        db.save_feed_alerts([f["feed_name"] for f in dead], datetime.now(UTC).isoformat())


def _published_before(published_at: str | None, cutoff: datetime) -> bool:
    """False when there is no usable date: such an entry is kept."""
    try:
        when = datetime.fromisoformat(published_at or "")
    except ValueError:
        return False
    return (when if when.tzinfo else when.replace(tzinfo=UTC)) < cutoff


def _drop_backlog(db: Database, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Leave out what a newly added feed had published long before it was added.

    The first read of a feed with no stored stories is remembered, and the cutoff
    stays tied to it: otherwise the next run, with the feed no longer empty, would
    take in the old entries after all.
    """
    starts = db.get_feed_starts()
    new_feeds = {a["feed_name"] for a in articles} - db.get_feeds_with_articles() - set(starts)
    if new_feeds:
        now = datetime.now(UTC).isoformat()
        db.save_feed_starts(sorted(new_feeds), now)
        starts.update(dict.fromkeys(new_feeds, now))
    cutoffs = {name: datetime.fromisoformat(at) - _BACKLOG_AGE for name, at in starts.items()}
    kept = [
        a for a in articles
        if a["feed_name"] not in cutoffs
        or not _published_before(a.get("published_at"), cutoffs[a["feed_name"]])
    ]
    if len(kept) < len(articles):
        log.info("feed_backlog_skipped count=%d", len(articles) - len(kept))
    return kept


def fetch_articles(ctx: RunContext) -> list[dict[str, Any]]:
    """Stage 1: fetch feeds, store new articles, warn about stale feeds. Returns the new articles."""
    cfg, db, counts = ctx.cfg, ctx.db, ctx.counts

    # -- Stage 1: Fetch -------------------------------------------------------
    source = RSSSource(cfg, validators=db.get_feed_validators())
    raw_articles, feed_health = source.fetch()
    ctx.capture("feed_health", cfg.feeds, feed_health)
    db.save_feed_health(feed_health)
    counts["fetched"] = len(raw_articles)
    new_articles = db.insert_new_articles(_drop_backlog(db, raw_articles))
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
    _alert_dead_feeds(db, cfg.profile, health)
    stale = [f for f in health if f["status"] in ("silent", "error")]
    for f in stale:
        log.warning(
            "feed_stale feed=%s status=%s last_checked=%s consecutive_errors=%d last_error=%s",
            f["feed_name"], f["status"], f["last_checked"],
            f["consecutive_errors"], (f["last_error"] or "")[:200],
        )
    return new_articles
