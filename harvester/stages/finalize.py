from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime

from harvester.notify import notify, notify_discord
from harvester.stages.context import RunContext

log = logging.getLogger(__name__)


def tier_distribution(tiers: Iterable[str]) -> str:
    """"T1 2 (1%) | T2 20 (10%) | ..." for a list of tiers. The prompt no longer states
    quotas, so this is how the share of each tier is watched (run log, eval report)."""
    tiers = list(tiers)
    total = len(tiers)
    if not total:
        return "no stories"
    return " | ".join(
        f"{t} {tiers.count(t)} ({tiers.count(t) / total * 100:.0f}%)" for t in ("T1", "T2", "T3", "NOISE")
    )


def finalize_run(ctx: RunContext, briefing_summary: str | None = None) -> None:
    """Record the run, send the morning briefing / failure notifications, and print the summary line."""
    db, run_id, cfg = ctx.db, ctx.run_id, ctx.cfg
    started_at, counts, prompt_hash = ctx.started_at, ctx.counts, ctx.prompt_hash
    finished_at = datetime.now(UTC).isoformat()
    db.record_run(run_id, cfg.profile, started_at, finished_at, counts, prompt_hash=prompt_hash)
    failure_rate = counts["failed"] / max(counts["new"], 1) * 100
    log.info(
        "run_complete run_id=%s fetched=%d new=%d enriched=%d failed=%d (%.0f%%)",
        run_id, counts["fetched"], counts["new"],
        counts["enriched"], counts["failed"], failure_rate,
    )
    today = db.get_enriched_articles(today_only=True)
    log.info("tier_distribution today model=[%s] final=[%s]",
             tier_distribution(a.get("model_tier") or a["tier"] for a in today),
             tier_distribution(a["tier"] for a in today))

    # Morning briefing digest (Discord) — only when there's something to
    # report; a silent no-new-articles run doesn't need a push. Prefers the
    # LLM-written narrative summary (mixes T1/T2/T3 — see
    # stages/briefing.py); falls back to the plain counts message if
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
