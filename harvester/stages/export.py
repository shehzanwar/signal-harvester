from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from harvester.cluster import attach_cluster_metadata
from harvester.stages.context import RunContext
from harvester.store.writers import write_json_article, write_markdown_digest, write_weekly_digest

log = logging.getLogger(__name__)


def write_outputs(ctx: RunContext) -> None:
    """Stage 6: write per-article JSON, the daily digest, the Obsidian vault and (Sundays) the weekly digest."""
    cfg, db, run_id = ctx.cfg, ctx.db, ctx.run_id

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
