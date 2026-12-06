from __future__ import annotations

import logging

from harvester.stages.context import RunContext

log = logging.getLogger(__name__)


def prune_old_data(ctx: RunContext) -> None:
    """Stage 7: apply the retention policy, slim old raw text, and vacuum if anything was deleted."""
    cfg, db = ctx.cfg, ctx.db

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
