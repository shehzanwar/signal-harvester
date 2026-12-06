from __future__ import annotations

import logging
import math
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from typing import Any

from harvester.cluster import attach_cluster_metadata, cluster_articles
from harvester.config import ProfileConfig
from harvester.enrich.client import EnrichmentClient
from harvester.enrich.perception import compute_perception
from harvester.enrich.prompts import PROMPT_VERSION, prompt_template_hash
from harvester.extract import extract_text
from harvester.notify import notify, notify_discord
from harvester.social import (
    SocialFetcher,
    fetch_bluesky_replies,
    fetch_hn_comments,
    fetch_twitter_comments,
    fetch_youtube_comments,
    twscrape_account_status,
)
from harvester.sources.rss import RSSSource
from harvester.store.db import Database
from harvester.store.writers import write_json_article, write_markdown_digest, write_weekly_digest
from harvester.taste import build_taste_profile, match_taste_candidates

log = logging.getLogger(__name__)

# llama-server on Ollama 0.32.0/Windows crashes ~2s after generating a response.
# It respawns in ~1.77s. 5s gives a comfortable margin; the retry loop in
# client.py (35s wait x 2 = 70s total) backstops any remaining mid-respawn hits.
_INTER_ARTICLE_SLEEP = 5

# Title patterns that reliably identify schedule/preview/live-update noise without
# needing an LLM call. Keep this list conservative — false positives kill useful
# articles; false negatives just burn a little LLM time.
_NOISE_TITLE_RE = re.compile(
    r"\b("
    r"predicted?\s+lineup"
    r"|starting\s+lineup"
    r"|tee[\s\-]?time"
    r"|live\s+update"
    r"|live\s+blog"
    r"|live\s+score"
    r"|how\s+to\s+watch"
    r"|watch\s+live"
    r"|kick[\-\s]?off\s+time"
    r"|fantasy\s+(picks?|lineup)"
    r")\b",
    re.IGNORECASE,
)


def _is_title_noise(title: str) -> bool:
    return bool(_NOISE_TITLE_RE.search(title))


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

    def _rank_score(a: dict[str, Any]) -> float:
        corroboration = a.get("cluster_size") or 1
        social = a.get("social_score") or 0
        return corroboration * math.log1p(max(social, 0))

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


def _noise_enrichment_dict(model: str) -> dict[str, Any]:
    return {
        "summary": "Pre-filtered as routine noise by title pattern.",
        "tier": "NOISE",
        "tier_rationale": "Title matched a noise pattern (lineup, tee-time, live-updates, or watch guide).",
        "editorial_tone": {"label": "neutral", "score": 0.0, "rationale": "N/A — noise article."},
        "predicted_reaction": {"label": "neutral", "score": 0.0, "rationale": "N/A — noise article."},
        "tags": ["noise"],
        "_model": f"{model}:pre-filter",
        "_prompt_version": "pre-filter",
        "_raw_response": "",
    }


def run_pipeline(cfg: ProfileConfig) -> dict[str, int]:
    """
    Execute a full pipeline run: fetch -> extract -> enrich -> cluster -> social -> write.
    Returns counts dict. Individual article failures are isolated.
    """
    run_id = uuid.uuid4().hex[:8]
    started_at = datetime.now(UTC).isoformat()
    prompt_hash = prompt_template_hash(cfg)
    log.info(
        "run_start run_id=%s profile=%s prompt_version=%s prompt_hash=%s",
        run_id, cfg.profile, PROMPT_VERSION, prompt_hash,
    )

    db = Database.from_config(cfg)
    db.init_schema()

    counts: dict[str, int] = {
        "fetched": 0, "new": 0, "enriched": 0, "failed": 0,
        "failed_extract": 0, "failed_llm": 0, "noise_prefiltered": 0,
    }

    # -- Stage 1: Fetch -------------------------------------------------------
    source = RSSSource(cfg)
    raw_articles, feed_health = source.fetch()
    db.save_feed_health(feed_health)
    counts["fetched"] = len(raw_articles)
    new_articles = db.insert_new_articles(raw_articles)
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

    if not new_articles:
        log.info("no_new_articles -- skipping extraction and enrichment")
        _finalize(db, run_id, cfg, started_at, counts, prompt_hash=prompt_hash)
        return counts

    # -- Stage 2: Extract (parallel I/O) -------------------------------------
    def _do_extract(art: dict[str, Any]) -> tuple[str, Exception | None]:
        try:
            text = extract_text(art["url"], art.get("summary", ""))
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

    # -- Stage 2.5: Taste profile refresh (Letterboxd/Trakt) -----------------
    # Best-effort, once per run (== once per day on the normal schedule).
    # An empty fetch (network hiccup, Letterboxd/Trakt down) intentionally
    # leaves whatever's already cached in the DB alone rather than wiping
    # it — see build_taste_profile's docstring.
    fetched_taste = build_taste_profile(cfg)
    if fetched_taste:
        db.replace_taste_profile(fetched_taste)
        log.info("taste_profile_refreshed rows=%d", len(fetched_taste))
    taste_rows = db.get_taste_profile()
    feed_cat_map = cfg.feed_category_map()

    # -- Stage 3: Enrich -----------------------------------------------------
    # Includes newly extracted articles AND previously failed ones below the retry cap.
    client = EnrichmentClient(cfg)
    to_enrich = db.get_articles_for_enrichment()

    # Fail fast if the backend is unreachable rather than discovering it one
    # article at a time — see health_check()'s docstring for the incident
    # that motivated this. Articles are left untouched (not marked
    # failed_llm) so the retry budget isn't spent on attempts that never
    # actually happened; the next run picks them up normally once the
    # backend is back.
    if to_enrich and not client.health_check():
        log.error(
            "enrich_aborted backend=%s base_url=%s unreachable -- skipping enrichment "
            "for %d article(s) this run; they remain pending for the next run",
            cfg.llm.backend, cfg.llm.base_url, len(to_enrich),
        )
        notify(
            f"[{cfg.profile}] Enrichment backend unreachable",
            f"{cfg.llm.backend} at {cfg.llm.base_url} did not respond -- "
            f"{len(to_enrich)} article(s) skipped this run, pending for the next one.",
            priority="urgent",
            tags="warning,electric_plug",
        )
        to_enrich = []

    log.info("enrich_start count=%d", len(to_enrich))

    def _enrich_one(art: dict[str, Any]) -> str:
        """Returns 'prefiltered' | 'enriched' | 'failed'."""
        title = art.get("title", "")
        if _is_title_noise(title):
            log.debug("noise_prefiltered id=%s title=%r", art["id"], title[:60])
            db.save_enrichment(art["id"], _noise_enrichment_dict(cfg.llm.model))
            return "prefiltered"
        try:
            t0 = time.monotonic()
            # Taste-profile pre-filter (Part 2 of the niches proposal) —
            # only entertainment-category articles pay the extra prompt
            # tokens, and only when the cheap token-overlap match actually
            # finds a plausible candidate. category comes from feed config
            # (known before the LLM call), not the LLM's own classification.
            taste_candidates = (
                match_taste_candidates(title, taste_rows)
                if taste_rows and feed_cat_map.get(art.get("feed_name", ""), "general") == "entertainment"
                else []
            )
            enrichment = client.enrich(art, cfg, taste_candidates=taste_candidates)
            latency_ms = int((time.monotonic() - t0) * 1000)
            db.save_enrichment(art["id"], enrichment, latency_ms=latency_ms)
            log.debug(
                "enriched id=%s tier=%s latency_ms=%d",
                art["id"], enrichment["tier"], latency_ms,
            )
            return "enriched"
        except Exception as exc:
            log.warning("enrich_failed id=%s error=%s", art["id"], exc)
            db.mark_failed(art["id"], "failed_llm")
            return "failed"

    # llamacpp supports concurrent slots (-np N on llama-server must match concurrency).
    # Ollama always runs sequentially — it needs the inter-article sleep to survive
    # the crash/respawn cycle, and parallelism would amplify those crashes.
    concurrency = cfg.llm.concurrency if cfg.llm.backend == "llamacpp" else 1

    if concurrency > 1:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            enrich_futures = {pool.submit(_enrich_one, art): art for art in to_enrich}
            for enrich_future in as_completed(enrich_futures):
                result = enrich_future.result()
                if result == "prefiltered":
                    counts["enriched"] += 1
                    counts["noise_prefiltered"] += 1
                elif result == "enriched":
                    counts["enriched"] += 1
                else:
                    counts["failed"] += 1
                    counts["failed_llm"] += 1
    else:
        for art in to_enrich:
            result = _enrich_one(art)
            if result == "prefiltered":
                counts["enriched"] += 1
                counts["noise_prefiltered"] += 1
            elif result == "enriched":
                counts["enriched"] += 1
            else:
                counts["failed"] += 1
                counts["failed_llm"] += 1
            # The inter-article pause exists only to let Ollama's llama-server crash and
            # respawn between requests. A standalone llama-server doesn't crash, so the
            # llamacpp backend skips the wait entirely (this is most of a run's wall time).
            if cfg.llm.backend == "ollama":
                time.sleep(_INTER_ARTICLE_SLEEP)

    retries, recovered = client.retry_stats()
    if retries:
        log.info(
            "enrich_retry_stats retries=%d recovered=%d success_rate=%.0f%%",
            retries, recovered, recovered / retries * 100,
        )

    # -- Stage 4: Cluster ----------------------------------------------------
    # Cluster over a rolling 48h window of ALL enriched articles (not just this
    # run's batch) so a story breaking yesterday and corroborated today still
    # merges. Sort representative-preferred — highest-trust feed first, then most
    # recent — so the cluster's founding member is the card we surface.
    window_start = (datetime.now(UTC) - timedelta(hours=48)).isoformat()
    window_articles = db.get_enriched_articles(since=window_start)
    if window_articles:
        trust_rank = {"high": 0, "medium": 1, "low": 2}
        feed_trust = {f.name: trust_rank.get(f.trust, 1) for f in cfg.feeds}
        # Stable two-key sort: recency DESC first, then trust ASC (primary).
        window_articles.sort(key=lambda a: a.get("published_at") or "", reverse=True)
        window_articles.sort(key=lambda a: feed_trust.get(a.get("feed_name", ""), 1))

        cluster_articles(window_articles)
        cluster_map = {a["id"]: a["cluster_id"] for a in window_articles if "cluster_id" in a}
        db.update_cluster_ids(cluster_map)
        cluster_count = len(set(cluster_map.values()))
        log.info(
            "cluster_done window=48h articles=%d clusters=%d",
            len(window_articles), cluster_count,
        )

    # -- Stage 5: Social signals (best-effort, parallel) ---------------------
    today_articles = db.get_enriched_articles(today_only=True)
    enriched_today = [a for a in today_articles if a.get("tier") not in ("NOISE",)]
    all_signals: list[dict[str, Any]] = []
    if enriched_today:
        # One fetcher per run: it does the Mastodon batch prefetch + any gated
        # auth (Bluesky/Reddit) once, then reuses them across articles.
        fetcher = SocialFetcher()

        def _fetch_social(art: dict[str, Any]) -> list[dict[str, Any]]:
            signals = fetcher.fetch(art["url"])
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
        _apply_t1_budget(db, enriched_today, cfg.t1_daily_cap)

        # Breaking T1 alert (Discord) — social_score isn't known until this
        # stage, so this can't live in _enrich_one alongside the tier
        # assignment. Scoped to `new_articles` (this run only), not
        # `enriched_today` (today overall) — otherwise the same T1 story
        # would re-alert on every run for the rest of the day.
        new_ids_this_run = {a["id"] for a in new_articles}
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

    # -- Stage 5.5: Comment fetching (best-effort, sequential to respect rate limits) --
    # For each HN signal fetched this run, pull the top 10 comments and store
    # them for use in Phase 3 composite-sentiment scoring. Skip articles that
    # already have comments from a previous run. (Reddit comment fetching was
    # removed — reddit.com blocks unauthenticated API access outright and
    # OAuth app registration is locked down for new/personal projects as of
    # mid-2026. Reddit is instead ingested as regular RSS feeds — see the
    # "Reddit r/..." entries in daily-briefing.yaml's feeds list.)
    if all_signals:
        hn_signals = {s["article_id"]: s for s in all_signals if s["source"] == "hn"}
        comment_count = 0
        for article_id, sig in hn_signals.items():
            if db.has_comments(article_id, "hn"):
                continue
            permalink = sig.get("permalink", "")
            story_id = permalink.split("id=")[-1] if "id=" in permalink else ""
            if not story_id:
                continue
            comments = fetch_hn_comments(story_id)
            if comments:
                comment_count += db.save_comments(article_id, "hn", comments)

        # Bluesky: public API (no auth required, no rate-limit concern) for any
        # article with social engagement. Cap raised 30->60: unlike Twitter/YouTube
        # this has no ban/quota risk, so there's no reason to hold it back.
        art_url_map = {art["id"]: art["url"] for art in enriched_today}
        bsky_candidates = sorted({s["article_id"] for s in all_signals})[:60]
        for article_id in bsky_candidates:
            if db.has_comments(article_id, "bluesky"):
                continue
            url = art_url_map.get(article_id)
            if not url:
                continue
            comments = fetch_bluesky_replies(url)
            if comments:
                comment_count += db.save_comments(article_id, "bluesky", comments)

        if comment_count:
            log.info("comments_done inserted=%d", comment_count)

    # -- Stage 5.5a: Twitter comments (best-effort) --------------------------------
    # twscrape cookie-based search — targets T1/T2 articles by URL then title.
    # Silently skipped if twscrape is not installed or accounts DB is absent.
    # Results written to both article_comments (for LLM) and social_signals (for UI).
    tw_cfg = cfg.social.twitter
    tw_db = tw_cfg.db_path
    if enriched_today and os.path.exists(tw_db):
        tw_art_map = {art["id"]: art for art in enriched_today}
        tw_candidates = [
            art["id"] for art in enriched_today
            if art.get("tier") in ("T1", "T2")
        ][:tw_cfg.max_articles]
        tw_count = 0
        for article_id in tw_candidates:
            if db.has_comments(article_id, "twitter"):
                continue
            tw_art = tw_art_map.get(article_id)
            if not tw_art:
                continue
            comments = fetch_twitter_comments(
                tw_art.get("url", ""),
                tw_art.get("title", ""),
                db_path=tw_db,
            )
            if comments:
                tw_count += db.save_comments(article_id, "twitter", comments)
                # comments are sorted by score descending, so [0] is the best one
                # to represent this signal's "view discussion" link.
                db.save_social_signals([{
                    "article_id": article_id,
                    "source": "twitter",
                    "score": sum(c.get("score", 0) for c in comments),
                    "comments": len(comments),
                    "permalink": comments[0].get("url"),
                }])
        if tw_count:
            log.info("twitter_comments_done inserted=%d", tw_count)

    # Self-heal: articles whose twitter comments were stored before the
    # save_social_signals() write existed (or from an interrupted run) never
    # get fetched again — has_comments() skips them — so their comments are
    # invisible to the UI's source-attribution badges without this.
    tw_backfilled = db.backfill_social_signals_from_comments("twitter")
    if tw_backfilled:
        log.info("twitter_social_backfilled articles=%d", tw_backfilled)

    # YouTube: official API, no social signal required — targets T1/T2 articles
    # directly. Each article costs ~102 quota units; cap at 20/run to stay within
    # 20% of the 10k/day free tier. Gated on YOUTUBE_API_KEY env var.
    if enriched_today and os.environ.get("YOUTUBE_API_KEY"):
        art_map = {art["id"]: art for art in enriched_today}
        yt_candidates = [
            art["id"] for art in enriched_today
            if art.get("tier") in ("T1", "T2")
        ][:20]
        yt_count = 0
        for article_id in yt_candidates:
            if db.has_comments(article_id, "youtube"):
                continue
            yt_art = art_map.get(article_id)
            title = yt_art.get("title", "") if yt_art else ""
            if not title:
                continue
            comments = fetch_youtube_comments(title, preferred_channels=cfg.social.youtube.preferred_channels)
            if comments:
                yt_count += db.save_comments(article_id, "youtube", comments)
                db.save_social_signals([{
                    "article_id": article_id,
                    "source": "youtube",
                    "score": sum(c.get("score", 0) for c in comments),
                    "comments": len(comments),
                    "permalink": comments[0].get("url"),
                }])
        if yt_count:
            log.info("youtube_comments_done inserted=%d", yt_count)

    # Self-heal: same reasoning as the twitter backfill above.
    yt_backfilled = db.backfill_social_signals_from_comments("youtube")
    if yt_backfilled:
        log.info("youtube_social_backfilled articles=%d", yt_backfilled)

    # -- Stage 5.6: Perception gap (LLM comment sentiment + Python blend) ------
    # For v5+ articles without a perception_gap score: if comments exist, call
    # the LLM to assess public sentiment from them; otherwise use the already-
    # computed predicted_reaction score directly. Saves perception_gap to every
    # qualifying article so the frontend can show the press-vs-public delta.
    articles_needing_perception = db.get_articles_needing_perception()
    if articles_needing_perception:
        perception_count = 0
        for art in articles_needing_perception:
            article_id = art["id"]
            editorial_score = art["sentiment_score"] or 0.0
            predicted_score = art["predicted_reaction_score"] or 0.0
            summary = art.get("enrich_summary") or ""
            comments = db.get_comments(article_id)
            comment_count = len(comments)

            public_score: float | None = None
            public_label: str | None = None
            emotion: str | None = None
            if comment_count >= 2:
                assessment = client.assess_comments(summary, comments)
                if assessment:
                    public_score = assessment.score
                    public_label = assessment.label
                    emotion = assessment.dominant_emotion

            blend = compute_perception(editorial_score, predicted_score, public_score, comment_count)
            db.save_perception(article_id, {
                "public_sentiment_label": public_label,
                "public_sentiment_score": public_score,
                "dominant_emotion": emotion,
                "sentiment_confidence": blend["confidence"],
                "perception_gap": blend["perception_gap"],
                "composite_sentiment_score": blend["composite_score"],
            })
            perception_count += 1
            if cfg.llm.backend == "ollama" and comment_count >= 2:
                time.sleep(_INTER_ARTICLE_SLEEP)
        log.info("perception_done articles=%d", perception_count)

    # -- Stage 6: Write ------------------------------------------------------
    enriched_all = db.get_enriched_articles(today_only=True)
    attach_cluster_metadata(enriched_all)
    for art in enriched_all:
        try:
            write_json_article(art, cfg)
        except Exception as exc:
            log.warning("write_json_failed id=%s error=%s", art["id"], exc)

    write_markdown_digest(enriched_all, cfg, run_id=run_id)

    # Obsidian vault — export today's articles if a vault path is configured.
    if cfg.output.obsidian_vault:
        try:
            from harvester.obsidian import export_obsidian
            obs_result = export_obsidian(
                enriched_all,
                vault_path=cfg.output.obsidian_vault,
                profile_title=cfg.dashboard_title,
            )
            log.info(
                "obsidian_done notes=%d indexes=%d",
                obs_result["notes_written"], obs_result["indexes_written"],
            )
        except Exception as exc:
            log.warning("obsidian_export_failed err=%s", exc)

    # Weekly digest — generated automatically on Sunday (ISO weekday 7).
    now = datetime.now(UTC)
    if now.isoweekday() == 7:
        week_start = now - timedelta(days=6)  # the Monday of this Mon-Sun window
        seven_days_ago = (now - timedelta(days=7)).isoformat()
        weekly_articles = db.get_enriched_articles(since=seven_days_ago)
        write_weekly_digest(weekly_articles, cfg, week_start=week_start)

    # -- Stage 7: Prune ---------------------------------------------------------
    r = cfg.retention
    pruned_any = False
    if r.article_days > 0 or r.t3_days > 0 or r.noise_days > 0 or r.health_days > 0:
        pruned = db.prune(r.article_days, r.health_days, t3_days=r.t3_days, noise_days=r.noise_days)
        pruned_any = any(pruned.values())
        if pruned_any:
            log.info(
                "pruned articles=%d enrichments=%d social=%d comments=%d feed_health=%d",
                pruned["articles"], pruned["enrichments"],
                pruned["social_signals"], pruned["comments"], pruned["feed_health"],
            )

    slimmed = db.slim_old_enrichments(r.raw_data_days)
    if slimmed:
        log.info("slimmed_raw_text articles=%d", slimmed)

    # VACUUM reclaims disk space freed by deletes but rewrites the whole file —
    # only worth the I/O when something was actually pruned.
    if pruned_any:
        db.vacuum()

    # LLM-written briefing summary (Task 4.1) — best-effort, must not fail
    # the run. Falls back to the plain counts message in _finalize if this
    # doesn't produce anything (backend unreachable, no qualifying stories,
    # generation error).
    briefing_summary: str | None = None
    if counts["new"] > 0:
        try:
            stories = _select_briefing_stories(enriched_today)
            if stories:
                previous_headlines = _yesterdays_top_headlines(db)
                briefing_summary = client.summarize_briefing(stories, previous_headlines=previous_headlines)
        except Exception as exc:
            log.warning("briefing_summary_failed error=%s", exc)

    _finalize(db, run_id, cfg, started_at, counts, prompt_hash=prompt_hash, briefing_summary=briefing_summary)
    return counts


def _finalize(
    db: Database,
    run_id: str,
    cfg: ProfileConfig,
    started_at: str,
    counts: dict[str, int],
    prompt_hash: str | None = None,
    briefing_summary: str | None = None,
) -> None:
    finished_at = datetime.now(UTC).isoformat()
    db.record_run(run_id, cfg.profile, started_at, finished_at, counts, prompt_hash=prompt_hash)
    failure_rate = counts["failed"] / max(counts["new"], 1) * 100
    log.info(
        "run_complete run_id=%s fetched=%d new=%d enriched=%d failed=%d (%.0f%%)",
        run_id, counts["fetched"], counts["new"],
        counts["enriched"], counts["failed"], failure_rate,
    )

    # Morning briefing digest (Discord) — only when there's something to
    # report; a silent no-new-articles run doesn't need a push. Prefers the
    # LLM-written narrative summary (mixes T1/T2/T3 — see
    # _select_briefing_stories); falls back to the plain counts message if
    # the summary wasn't generated (backend unreachable, generation error).
    if counts["new"] > 0:
        if briefing_summary:
            notify_discord(
                f"☀️ [{cfg.profile}] Morning Briefing",
                briefing_summary,
                url="https://shehzanwar.github.io/signal-harvester/",
            )
        else:
            t1_today = len([
                a for a in db.get_enriched_articles(today_only=True)
                if a.get("tier") == "T1"
            ])
            notify_discord(
                f"☀️ [{cfg.profile}] Briefing: {counts['new']} new articles",
                f"{t1_today} critical · {counts['enriched']} enriched · "
                f"{counts['failed']} failed",
                url="https://shehzanwar.github.io/signal-harvester/",
            )

    # >=5 failures keeps this from firing on tiny batches where one failure
    # is mathematically "100%"; >20% catches a genuinely bad run without
    # paging on every incidental failed_extract/failed_llm.
    if counts["failed"] >= 5 and failure_rate > 20:
        notify(
            f"[{cfg.profile}] Run {run_id}: {counts['failed']} failed ({failure_rate:.0f}%)",
            f"fetched={counts['fetched']} new={counts['new']} enriched={counts['enriched']} "
            f"failed={counts['failed']} (extract={counts['failed_extract']} llm={counts['failed_llm']})",
            priority="high",
            tags="warning",
        )
    print(
        f"\n[{cfg.profile}] Run {run_id} -- "
        f"fetched={counts['fetched']} new={counts['new']} "
        f"enriched={counts['enriched']} failed={counts['failed']} "
        f"(extract={counts['failed_extract']} llm={counts['failed_llm']} "
        f"prefiltered={counts['noise_prefiltered']})"
    )
    _check_social_health(db, cfg)


def _check_social_health(db: Database, cfg: ProfileConfig) -> None:
    """Twitter/YouTube comment fetching swallow all errors internally at
    DEBUG level (best-effort by design — see social.py) so an expired
    twscrape cookie or a revoked/quota-exhausted YouTube key produces zero
    visible failures. This is the only place that notices. Only checks
    sources this profile actually has configured, so profiles that never
    set up Twitter/YouTube don't get false alarms."""
    STALE_DAYS = 4
    staleness = db.get_comment_source_staleness_days()

    tw_db = cfg.social.twitter.db_path
    if os.path.exists(tw_db):
        tw_status = twscrape_account_status(tw_db)
        if tw_status != "ok":
            notify(
                f"[{cfg.profile}] Twitter comments broken (status={tw_status})",
                "twscrape has no usable logged-in account — cookies likely expired "
                "(happens every 2-4 weeks). Re-extract auth_token+ct0 from browser "
                "and re-run `twscrape add_accounts` + `login_accounts` to restore.",
                priority="default",
                tags="warning,twitter",
            )

    if os.environ.get("YOUTUBE_API_KEY"):
        yt_age = staleness["youtube"]
        if yt_age is None or yt_age > STALE_DAYS:
            age_str = f"{yt_age:.1f}d ago" if yt_age is not None else "never"
            notify(
                f"[{cfg.profile}] No new YouTube comments ({age_str})",
                f"Last successful fetch: {age_str} (threshold {STALE_DAYS}d). "
                "Check YOUTUBE_API_KEY quota/validity.",
                priority="default",
                tags="warning,youtube",
            )


def backfill(
    cfg: ProfileConfig,
    from_date: str | None = None,
    to_date: str | None = None,
    status: str | None = None,
    stale: bool = False,
    prompt_version: str | None = None,
) -> None:
    """Re-enrich existing articles filtered by date range, status, or prompt
    version. `stale=True` targets everything not on the current PROMPT_VERSION."""
    db = Database.from_config(cfg)
    db.init_schema()
    exclude = PROMPT_VERSION if stale else None
    articles = db.get_articles_for_backfill(
        from_date=from_date,
        to_date=to_date,
        status=status,
        prompt_version=prompt_version,
        exclude_prompt_version=exclude,
    )
    log.info("backfill_start count=%d", len(articles))
    if not articles:
        print("No articles match the backfill criteria.")
        return

    client = EnrichmentClient(cfg)
    success = fail = 0
    taste_rows = db.get_taste_profile()
    feed_cat_map = cfg.feed_category_map()

    def _backfill_one(art: dict[str, Any]) -> bool:
        """Returns True on success, False on failure."""
        db.reset_enrichment(art["id"])
        try:
            t0 = time.monotonic()
            taste_candidates = (
                match_taste_candidates(art.get("title", ""), taste_rows)
                if taste_rows and feed_cat_map.get(art.get("feed_name", ""), "general") == "entertainment"
                else []
            )
            enrichment = client.enrich(art, cfg, taste_candidates=taste_candidates)
            latency_ms = int((time.monotonic() - t0) * 1000)
            db.save_enrichment(art["id"], enrichment, latency_ms=latency_ms)
            return True
        except Exception as exc:
            log.warning("backfill_failed id=%s error=%s", art["id"], exc)
            db.mark_failed(art["id"], "failed_llm")
            return False

    concurrency = cfg.llm.concurrency if cfg.llm.backend == "llamacpp" else 1

    if concurrency > 1:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = {pool.submit(_backfill_one, art): art for art in articles}
            for future in as_completed(futures):
                if future.result():
                    success += 1
                else:
                    fail += 1
    else:
        for art in articles:
            if _backfill_one(art):
                success += 1
            else:
                fail += 1
            if cfg.llm.backend == "ollama":
                time.sleep(_INTER_ARTICLE_SLEEP)

    print(f"Backfill complete: {success} enriched, {fail} failed (of {len(articles)} total)")
