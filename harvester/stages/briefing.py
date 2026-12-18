from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from harvester.enrich.client import EnrichmentClient
from harvester.stages.context import RunContext
from harvester.store.db import Database

log = logging.getLogger(__name__)


def _select_briefing_stories(enriched_today: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pick a capped, mixed-tier set of today's stories for the LLM-written
    Discord briefing (Task 4.1) — all of T1 (capped), plus top-social T2 and
    T3 so the summary reflects real breadth, not just the critical tier."""
    t1 = [a for a in enriched_today if a.get("tier") == "T1"]
    t2 = sorted(
        (a for a in enriched_today if a.get("tier") == "T2"),
        key=lambda a: a.get("social_score") or 0, reverse=True,
    )
    t3 = sorted(
        (a for a in enriched_today if a.get("tier") == "T3"),
        key=lambda a: a.get("social_score") or 0, reverse=True,
    )
    return t1[:10] + t2[:5] + t3[:3]


def _yesterdays_top_headlines(db: Database, limit: int = 5) -> list[str]:
    """Yesterday's top story titles, for the briefing's continuity
    instruction ("frame it as ongoing, not new"). No dedicated storage —
    T1/T2 titles are already persisted with `fetched_at`, so this just
    queries the date range directly rather than caching yesterday's
    briefing text anywhere new. `get_enriched_articles` only takes a
    lower bound, so the upper bound (before today) is applied here."""
    now = datetime.now(UTC)
    today_start = now.strftime("%Y-%m-%d")
    yesterday_start = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    window = db.get_enriched_articles(since=yesterday_start)
    yesterday = [a for a in window if (a.get("fetched_at") or "") < today_start]
    top = sorted(
        (a for a in yesterday if a.get("tier") in ("T1", "T2")),
        key=lambda a: (a.get("tier") != "T1", -(a.get("social_score") or 0)),
    )
    return [a["title"] for a in top[:limit] if a.get("title")]


def build_briefing_summary(
    ctx: RunContext, client: EnrichmentClient, enriched_today: list[dict[str, Any]]
) -> str | None:
    """The LLM-written morning briefing text, or None if it couldn't be produced."""
    db, counts = ctx.db, ctx.counts

    # LLM-written briefing summary (Task 4.1) — best-effort, must not fail
    # the run. Falls back to the plain counts message in finalize_run if this
    # doesn't produce anything (backend unreachable, no qualifying stories,
    # generation error).
    briefing_summary: str | None = None
    story_ids = []
    previous_headlines = []
    audit_status = "skipped_no_new"
    if counts["new"] > 0:
        audit_status = "skipped_no_stories"
        try:
            stories = _select_briefing_stories(enriched_today)
            if stories:
                previous_headlines = _yesterdays_top_headlines(db)
                if ctx.audit is not None:
                    story_ids = [story.get("id") for story in stories]
                briefing_summary = client.summarize_briefing(stories, previous_headlines=previous_headlines)
                audit_status = "generated" if briefing_summary else "empty_response"
        except Exception as exc:
            audit_status = "failed"
            log.warning("briefing_summary_failed error=%s", exc)
    ctx.capture("briefing", story_ids, audit_status, previous_headlines)
    return briefing_summary
