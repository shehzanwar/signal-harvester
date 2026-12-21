from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from harvester.audit_capture import AuditCapture
from harvester.config import ProfileConfig
from harvester.enrich.client import EnrichmentClient
from harvester.enrich.prompts import PROMPT_VERSION
from harvester.stages.briefing import build_briefing_summary
from harvester.stages.cluster import cluster_recent
from harvester.stages.context import RunContext
from harvester.stages.embed import embed_new
from harvester.stages.enrich import enrich_articles
from harvester.stages.export import write_outputs
from harvester.stages.extract import extract_texts
from harvester.stages.fetch import fetch_articles
from harvester.stages.finalize import finalize_run
from harvester.stages.prune import prune_old_data
from harvester.stages.social import fetch_social
from harvester.store.db import Database
from harvester.taste import match_taste_candidates

log = logging.getLogger(__name__)


def run_pipeline(cfg: ProfileConfig, *, audit: AuditCapture | None = None) -> dict[str, int]:
    """
    Execute a full pipeline run: fetch -> extract -> enrich -> embed -> cluster -> social -> write.
    Returns counts dict. Individual article failures are isolated.

    Each stage lives in harvester/stages/; this function only wires them together.
    """
    try:
        ctx = RunContext.start(cfg)
        ctx.audit = audit
        ctx.capture('start', ctx, PROMPT_VERSION)

        new_articles = fetch_articles(ctx)
        if not new_articles:
            log.info("no_new_articles -- skipping extraction and enrichment")
            ctx.capture('empty')
            finalize_run(ctx)
            return ctx.counts

        extract_texts(ctx, new_articles)
        client = enrich_articles(ctx)
        embed_new(ctx)
        cluster_recent(ctx)
        enriched_today = fetch_social(ctx, new_articles)
        write_outputs(ctx)
        prune_old_data(ctx)
        briefing_summary = build_briefing_summary(ctx, client, enriched_today)
        finalize_run(ctx, briefing_summary)
        return ctx.counts
    except Exception:
        if audit is not None:
            audit.invalidate("capture_invalid")
        raise


def backfill(
    cfg: ProfileConfig,
    from_date: str | None = None,
    to_date: str | None = None,
    status: str | None = None,
    stale: bool = False,
    prompt_version: str | None = None,
) -> None:
    """Re-enrich existing articles filtered by date range, status, or prompt
    version. `stale=True` targets everything not on the current PROMPT_VERSION.

    Only stories whose article text is still stored are redone, and an existing
    result stays in place until the new one has been saved."""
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

    # Without the stored text the model would only see the feed's teaser.
    matched = len(articles)
    articles = [a for a in articles if a.get("extracted_text")]
    if len(articles) < matched:
        print(
            f"Skipping {matched - len(articles):,} of {matched:,} article(s): their text is no longer "
            f"stored (removed {cfg.retention.raw_data_days} days after fetching, or never extracted). "
            f"Their existing summaries are unchanged."
        )
    if not articles:
        return

    client = EnrichmentClient(cfg)
    success = fail = 0
    taste_rows = db.get_taste_profile()
    feed_cat_map = cfg.feed_category_map()

    def _backfill_one(art: dict[str, Any]) -> bool:
        """Returns True on success, False on failure."""
        if not art["has_enrichment"]:
            db.reset_enrichment(art["id"])  # nothing to lose: start it over with fresh retries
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
            if not art["has_enrichment"]:
                db.mark_failed(art["id"], "failed_llm")
            return False

    concurrency = cfg.llm.concurrency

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

    print(f"Backfill complete: {success} enriched, {fail} failed (of {len(articles)} total)")


def embed_backfill(cfg: ProfileConfig, days: int = 30, limit: int | None = None) -> None:
    """Embed enriched articles of the last `days` days that have no vector yet. Safe to
    stop and rerun: finished batches are stored, existing rows are skipped."""
    from datetime import UTC, datetime, timedelta

    from harvester.embed import EmbeddingServer, embed_articles, recipe_model

    emb = cfg.embeddings
    db = Database.from_config(cfg)
    db.init_schema()
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    todo = db.get_articles_to_embed(recipe_model(emb.recipe), since=since, limit=limit)
    print(f"{len(todo):,} article(s) from the last {days} days need a vector ({recipe_model(emb.recipe)}).")
    if not todo:
        return
    with EmbeddingServer(emb) as server:
        if not server.ok:
            print("The embedding server did not start (see logs/embed-server.log). Nothing stored.")
            return
        r = embed_articles(db, todo, emb, server.client)
    print(f"Embedded {r['embedded']:,}, failed {r['failed']:,}, in {r['secs']:.0f}s "
          f"({r['per_article_ms']:.0f} ms each).")
