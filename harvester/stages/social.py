from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from harvester.cluster import attach_cluster_metadata
from harvester.notify import notify_discord
from harvester.social import SocialFetcher
from harvester.stages.context import RunContext
from harvester.store.db import Database

log = logging.getLogger(__name__)


def _rank_score(article: dict[str, Any]) -> float:
    corroboration = article.get("cluster_size") or 1
    social = article.get("social_score") or 0
    return corroboration * math.log1p(max(social, 0))


def _apply_t1_budget(db: Database, enriched_today: list[dict[str, Any]], cap: int) -> int:
    """Deterministic backstop for T1 inflation (Part 3, Move 1 of the
    niches/T2-T3 proposal): the enrichment prompt's own "T1 is rare"
    framing (see prompts/enrichment.md rule 2) is a soft target the model
    can still miss on a genuinely busy news day — a policy-level cap here
    is auditable and tunable independent of prompt behavior. Ranks today's
    T1s by corroboration (cluster_size) x log(social_score), keeps the top
    `cap`, and demotes the rest to T2 in both the DB and the in-memory
    `enriched_today` list (so downstream same-run consumers — the
    briefing selector, the Discord fallback count — see the post-cap
    state, not what the LLM originally assigned).

    Returns the number of articles demoted.
    """
    t1_today = [a for a in enriched_today if a.get("tier") == "T1"]
    if len(t1_today) <= cap:
        return 0

    attach_cluster_metadata(t1_today)

    t1_today.sort(key=_rank_score, reverse=True)
    demoted = t1_today[cap:]
    demoted_ids = [a["id"] for a in demoted]

    db.demote_from_t1(demoted_ids, new_tier="T2")
    for a in demoted:
        a["tier"] = "T2"

    log.info("t1_budget_applied cap=%d total=%d demoted=%d", cap, len(t1_today), len(demoted))
    if len(demoted) > len(t1_today) * 0.5:
        log.warning(
            "t1_budget_high_demotion_rate cap=%d total=%d demoted=%d (%.0f%%) — "
            "consider tightening the enrichment prompt's T1 criteria rather than the cap",
            cap, len(t1_today), len(demoted), len(demoted) / len(t1_today) * 100,
        )
    return len(demoted)


def fetch_social(ctx: RunContext, new_articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stage 5: fetch social signals, enforce the T1 budget, send breaking alerts.
    Returns today's non-noise enriched articles (with fresh social scores merged in)."""
    cfg, db = ctx.cfg, ctx.db

    # -- Stage 5: Social signals (best-effort, parallel) ---------------------
    cutoff = None
    if ctx.audit is None:
        today_articles = db.get_enriched_articles(today_only=True)
    else:
        cutoff = datetime.now(UTC).date().isoformat()
        today_articles = db.get_enriched_articles(since=cutoff)
    enriched_today = [a for a in today_articles if a.get("tier") not in ("NOISE",)]
    all_signals: list[dict[str, Any]] = []
    if enriched_today:
        # One fetcher per run: it does the Mastodon batch prefetch once, then
        # reuses it across articles.
        fetcher = SocialFetcher()

        def _fetch_social(art: dict[str, Any]) -> list[dict[str, Any]]:
            # Lemmy allows about one search a second: spend them on the top two tiers.
            signals = fetcher.fetch(art["url"], lemmy=art.get("tier") in ("T1", "T2"))
            return [{"article_id": art["id"], **s} for s in signals]

        # Reddit throttle (1 req/s) means we can't use too many workers for social
        with ThreadPoolExecutor(max_workers=3) as pool:
            for signals in pool.map(_fetch_social, enriched_today[:50]):  # cap to avoid overload
                all_signals.extend(signals)
        if all_signals:
            db.save_social_signals(all_signals)
            log.info("social_done signals=%d", len(all_signals))

        # social_by_article aggregates THIS run's freshly-fetched signals only;
        # enriched_today's own social_score (from the get_enriched_articles
        # query above) predates them, so merge before anything below ranks on
        # social — both the T1 budget and the breaking-alert check need
        # today's real total, not last run's.
        social_by_article: dict[str, int] = {}
        for s in all_signals:
            social_by_article[s["article_id"]] = social_by_article.get(s["article_id"], 0) + (s.get("score") or 0)
        for art in enriched_today:
            fresh = social_by_article.get(art["id"])
            if fresh:
                art["social_score"] = (art.get("social_score") or 0) + fresh

        # T1 budget (Part 3, Move 1 of the niches/T2-T3 proposal) — enforced
        # here, not in _enrich_one, for the same reason the breaking-alert
        # check below is: corroboration/social data isn't known until now.
        new_ids_this_run = {a["id"] for a in new_articles}
        ctx.capture(
            "before_cap", enriched_today, cutoff, cfg.t1_daily_cap,
            new_ids_this_run, social_by_article, _rank_score,
        )
        _apply_t1_budget(db, enriched_today, cfg.t1_daily_cap)
        ctx.capture("after_cap", enriched_today)

        # Breaking T1 alert (Discord) — social_score isn't known until this
        # stage, so this can't live in _enrich_one alongside the tier
        # assignment. Scoped to `new_articles` (this run only), not
        # `enriched_today` (today overall) — otherwise the same T1 story
        # would re-alert on every run for the rest of the day.
        for art in enriched_today:
            if art["id"] not in new_ids_this_run or art.get("tier") != "T1":
                continue
            score = social_by_article.get(art["id"], 0)
            if score > 500:
                notify_discord(
                    f"🔴 Breaking: {art.get('title', '')[:120]}",
                    f"{art.get('feed_name', '')} · {score} social points",
                    url=art.get("url"),
                    level="critical",
                )
    else:
        ctx.capture("before_cap", [], cutoff, cfg.t1_daily_cap, set(), {}, _rank_score)
        ctx.capture("after_cap", [])
    return enriched_today
