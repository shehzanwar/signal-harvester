from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from harvester.cluster import cluster_articles
from harvester.stages.context import RunContext

log = logging.getLogger(__name__)


def cluster_recent(ctx: RunContext) -> None:
    """Stage 4: cluster the rolling 48h window of enriched articles."""
    cfg, db = ctx.cfg, ctx.db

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
