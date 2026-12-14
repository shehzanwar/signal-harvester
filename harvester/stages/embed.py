from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta

from harvester.embed import EmbeddingServer, embed_articles, recipe_model
from harvester.stages.context import RunContext

log = logging.getLogger(__name__)


def embed_new(ctx: RunContext) -> dict[str, float | int] | None:
    """Stage 3b: vectors for the enriched articles of the last 48h that have none yet.

    Runs between enrichment and grouping. It is an extra: if the embedding server
    cannot start, or anything else goes wrong, the run carries on without vectors."""
    cfg = ctx.cfg.embeddings
    if not cfg.enabled:
        return None
    t0 = time.monotonic()
    try:
        since = (datetime.now(UTC) - timedelta(hours=48)).isoformat()
        todo = ctx.db.get_articles_to_embed(recipe_model(cfg.recipe), since=since)
        if not todo:
            log.info("embed_skip nothing_new")
            return {"embedded": 0, "failed": 0, "secs": 0.0, "per_article_ms": 0.0}
        with EmbeddingServer(cfg) as server:
            if not server.ok:
                log.warning("embed_unavailable articles=%d -- continuing without vectors", len(todo))
                return None
            result = embed_articles(ctx.db, todo, cfg, server.client, budget_secs=cfg.budget_secs)
        log.info("embed_stage_done total_secs=%.1f", time.monotonic() - t0)
        return result
    except Exception as exc:  # never block the daily run
        log.warning("embed_stage_failed error=%s -- continuing without vectors", exc)
        return None
