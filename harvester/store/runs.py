from __future__ import annotations

import json
import logging
from typing import Any

from harvester.store.base import StoreBase

log = logging.getLogger(__name__)


class RunsMixin(StoreBase):
    """Pipeline run history."""

    def record_run(
        self,
        run_id: str,
        profile: str,
        started_at: str,
        finished_at: str,
        counts: dict[str, int],
        prompt_hash: str | None = None,
    ) -> None:
        notes = json.dumps({
            "failed_extract": counts.get("failed_extract", 0),
            "failed_llm": counts.get("failed_llm", 0),
            "noise_prefiltered": counts.get("noise_prefiltered", 0),
            "prompt_hash": prompt_hash,
        })
        with self._conn() as con:
            con.execute(
                """INSERT INTO runs (id, profile, started_at, finished_at, fetched, new, enriched, failed, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, profile, started_at, finished_at,
                    counts["fetched"], counts["new"], counts["enriched"], counts["failed"],
                    notes,
                ),
            )

    def has_briefing_today(self, profile: str) -> bool:
        """True if a run for `profile` finished today (local date) and actually did
        its job: it enriched something, or there was nothing new to enrich. A run
        where new articles were found but none were enriched (e.g. llama-server was
        down) doesn't count, so a later attempt the same day still goes ahead.
        "Today" is the machine's local date, since the daily task runs on local
        time while run timestamps are stored in UTC."""
        with self._conn() as con:
            row = con.execute(
                """SELECT 1 FROM runs
                   WHERE profile = ?
                     AND finished_at IS NOT NULL
                     AND date(finished_at, 'localtime') = date('now', 'localtime')
                     AND (enriched > 0 OR new = 0)
                   LIMIT 1""",
                (profile,),
            ).fetchone()
        return row is not None

    def get_runs(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
