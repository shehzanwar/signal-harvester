from __future__ import annotations

import logging
from typing import Any

from harvester.store.base import StoreBase, _now_utc

log = logging.getLogger(__name__)


class SignalsMixin(StoreBase):
    """Social signals and the Letterboxd/Trakt taste profile."""

    def replace_taste_profile(self, rows: list[dict[str, Any]]) -> None:
        """Full daily refresh (Part 2 of the niches proposal) — the taste
        profile is small (dozens to low hundreds of rows) and always
        re-fetched whole from Letterboxd/Trakt, so a delete-then-insert is
        simpler and safer than trying to diff/upsert against stale rows
        from titles that scrolled off a diary or were removed from a
        watchlist. Caller only invokes this when the fetch actually
        returned rows — an empty fetch (network hiccup) should leave
        yesterday's cached profile in place, not wipe it (see
        stages/enrich.py's refresh call site)."""
        with self._conn() as con:
            con.execute("DELETE FROM taste_profile")
            con.executemany(
                """INSERT INTO taste_profile (title, year, type, status, rating, source, updated_at)
                   VALUES (:title, :year, :type, :status, :rating, :source, :updated_at)""",
                [{**r, "updated_at": _now_utc()} for r in rows],
            )

    def get_taste_profile(self) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute("SELECT title, year, type, status, rating, source FROM taste_profile").fetchall()
        return [dict(r) for r in rows]

    def save_social_signals(self, signals: list[dict[str, Any]]) -> None:
        """Upsert social signals. Each dict: {article_id, source, score, comments, permalink}."""
        with self._conn() as con:
            con.executemany(
                """INSERT OR REPLACE INTO social_signals
                   (article_id, source, score, comments, permalink, fetched_at)
                   VALUES (:article_id, :source, :score, :comments, :permalink, :fetched_at)""",
                [{**s, "fetched_at": _now_utc()} for s in signals],
            )
