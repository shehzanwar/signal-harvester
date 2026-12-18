from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from harvester.enrich.client import EnrichmentClient, ServerError
from harvester.notify import notify
from harvester.stages.context import RunContext
from harvester.taste import build_taste_profile, match_taste_candidates

log = logging.getLogger(__name__)

# After this many server failures in a row, check that the server is still there.
_SERVER_FAILURE_LIMIT = 5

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

def enrich_articles(ctx: RunContext) -> EnrichmentClient:
    """Stages 2.5-3: refresh the taste profile, then enrich pending articles with the LLM.
    Returns the client, which the briefing stage reuses."""
    cfg, db, counts = ctx.cfg, ctx.db, ctx.counts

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
    if ctx.audit is not None:
        client.audit_source = lambda *args: ctx.capture("evidence", *args)
    to_enrich = db.get_articles_for_enrichment()

    # Fail fast if the backend is unreachable rather than discovering it one
    # article at a time — see health_check()'s docstring for the incident
    # that motivated this. Articles are left untouched (not marked
    # failed_llm) so the retry budget isn't spent on attempts that never
    # actually happened; the next run picks them up normally once the
    # backend is back.
    if to_enrich and not client.health_check():
        ctx.invalidate_capture('enrichment_backend_unavailable')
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

    def _rest() -> None:
        # A short rest after each story the model handled, so the graphics card is not
        # driven back to back. Stories skipped without a model call do not rest.
        if cfg.llm.pause_secs > 0:
            time.sleep(cfg.llm.pause_secs)

    def _enrich_one(art: dict[str, Any]) -> str:
        """Returns 'prefiltered' | 'enriched' | 'failed' | 'server_failed' | 'waiting'."""
        title = art.get("title", "")
        if _is_title_noise(title):
            log.debug("noise_prefiltered id=%s title=%r", art["id"], title[:60])
            db.save_enrichment(art["id"], _noise_enrichment_dict(cfg.llm.model))
            return "prefiltered"
        if client.server_down.is_set():
            return "waiting"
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
            ctx.capture("enrichment_saved", art["id"], art.get("fetched_at"), enrichment.get("tier"))
            log.debug(
                "enriched id=%s tier=%s latency_ms=%d",
                art["id"], enrichment["tier"], latency_ms,
            )
            _rest()
            return "enriched"
        except ServerError as exc:
            log.warning("enrich_server_failed id=%s error=%s", art["id"], exc)
            _rest()
            return "server_failed"
        except Exception as exc:
            log.warning("enrich_failed id=%s error=%s", art["id"], exc)
            db.mark_failed(art["id"], "failed_llm")
            _rest()
            return "failed"

    # Server failures in a row. They are not yet counted against their stories: if the
    # server turns out to be gone, those stories keep their retries and wait.
    unconfirmed: list[str] = []
    waiting = 0

    def _count_server_failures() -> None:
        if client.server_down.is_set():
            return
        for article_id in unconfirmed:
            db.mark_failed(article_id, "failed_llm")
            counts["failed"] += 1
            counts["failed_llm"] += 1
            ctx.capture("unavailable", article_id, "failed_llm")
        unconfirmed.clear()

    def _record(art: dict[str, Any], result: str) -> None:
        nonlocal waiting
        if result == "prefiltered":
            counts["enriched"] += 1
            counts["noise_prefiltered"] += 1
            ctx.capture("unavailable", art["id"], "prefiltered")
        elif result == "waiting":
            waiting += 1
        elif result == "server_failed":
            unconfirmed.append(art["id"])
            if len(unconfirmed) >= _SERVER_FAILURE_LIMIT and client.check_server():
                _count_server_failures()
        else:
            if result == "enriched":
                counts["enriched"] += 1
            else:
                counts["failed"] += 1
                counts["failed_llm"] += 1
                ctx.capture("unavailable", art["id"], "failed_llm")
            _count_server_failures()  # the server replied, so earlier failures were the stories'

    # Concurrent slots: -np N on llama-server must match llm.concurrency.
    concurrency = cfg.llm.concurrency

    if concurrency > 1:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            enrich_futures = {pool.submit(_enrich_one, art): art for art in to_enrich}
            for enrich_future in as_completed(enrich_futures):
                _record(enrich_futures[enrich_future], enrich_future.result())
    else:
        for art in to_enrich:
            _record(art, _enrich_one(art))

    # The list can end before the limit is reached.
    if unconfirmed and client.check_server():
        _count_server_failures()

    if client.server_down.is_set():
        ctx.invalidate_capture('enrichment_backend_unavailable')
        left = waiting + len(unconfirmed)
        log.error("enrich_stopped server_down base_url=%s left=%d", cfg.llm.base_url, left)
        notify(
            f"[{cfg.profile}] AI server stopped responding",
            f"Enrichment stopped: {cfg.llm.backend} at {cfg.llm.base_url} no longer replies. "
            f"{left} article(s) left waiting for the next run.",
            priority="urgent",
            tags="warning,electric_plug",
        )

    retries, recovered = client.retry_stats()
    if retries:
        log.info(
            "enrich_retry_stats retries=%d recovered=%d success_rate=%.0f%%",
            retries, recovered, recovered / retries * 100,
        )
    return client
