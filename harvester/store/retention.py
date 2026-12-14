from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta

from harvester.saves import saved_from
from harvester.store.base import StoreBase

log = logging.getLogger(__name__)


class RetentionMixin(StoreBase):
    """Retention policy: prune, vacuum, slim old raw text."""

    def saved_article_ids(self) -> set[str]:
        """Stories the owner has saved. The clean-up leaves these alone."""
        with self._conn() as con:
            rows = con.execute(
                "SELECT id, article_id, action, value, created_at FROM feedback"
                " WHERE action IN ('save', 'unsave', 'undo')"
            ).fetchall()
        return saved_from(dict(r) for r in rows)

    def prune(
        self,
        article_days: int,
        health_days: int,
        *,
        t3_days: int | None = None,
        noise_days: int | None = None,
        dry_run: bool = False,
    ) -> dict[str, int]:
        """Delete articles past their tier's retention window, and feed_health older than health_days.

        Tiered retention: T3 and NOISE use their own (shorter) windows when given;
        T2 and untiered articles fall back to article_days. T1 articles are exempt
        from pruning entirely — they represent the most significant events and
        should be kept indefinitely. So are stories the owner has saved, whatever
        their tier or age, until they are unsaved.

        Deletes child rows first (comments, social_signals, enrichments) so FK
        constraints are satisfied — article_comments and social_signals both
        reference articles(id) and this connection runs with
        `PRAGMA foreign_keys=ON`, so leaving either behind would raise
        `FOREIGN KEY constraint failed` on the articles DELETE. The FTS trigger
        fires on enrichments DELETE so articles_fts is cleaned up automatically.

        Returns counts of rows deleted (or that would be deleted when dry_run=True).
        """
        now = datetime.now(UTC)

        def _cutoff(days: int) -> str | None:
            return (now - timedelta(days=days)).isoformat() if days > 0 else None

        # tier -> cutoff. NULL tier (shouldn't normally happen, but defensive)
        # falls back to the article_days/T2 window via the "else" branch below.
        tier_cutoffs: dict[str, str | None] = {
            "T2": _cutoff(article_days),
            "T3": _cutoff(t3_days if t3_days is not None else article_days),
            "NOISE": _cutoff(noise_days if noise_days is not None else article_days),
        }
        cutoff_health = _cutoff(health_days)
        saved = self.saved_article_ids()

        counts: dict[str, int] = {"articles": 0, "enrichments": 0, "social_signals": 0, "comments": 0, "feed_health": 0}

        with self._conn() as con:
            ids: list[str] = []
            for tier, cutoff in tier_cutoffs.items():
                if not cutoff:
                    continue
                ids.extend(
                    r[0] for r in con.execute(
                        "SELECT a.id FROM articles a JOIN enrichments e ON e.article_id = a.id "
                        "WHERE e.tier = ? AND a.fetched_at < ?",
                        (tier, cutoff),
                    ).fetchall()
                )
            # Untiered articles (enrichment missing/failed) — treated like T2.
            if tier_cutoffs["T2"]:
                ids.extend(
                    r[0] for r in con.execute(
                        "SELECT a.id FROM articles a LEFT JOIN enrichments e ON e.article_id = a.id "
                        "WHERE e.article_id IS NULL AND a.fetched_at < ?",
                        (tier_cutoffs["T2"],),
                    ).fetchall()
                )

            ids = [i for i in ids if i not in saved]
            counts["articles"] = len(ids)
            if ids:
                placeholders = ",".join("?" * len(ids))
                if dry_run:
                    counts["enrichments"] = con.execute(
                        f"SELECT COUNT(*) FROM enrichments WHERE article_id IN ({placeholders})", ids
                    ).fetchone()[0]
                    counts["social_signals"] = con.execute(
                        f"SELECT COUNT(*) FROM social_signals WHERE article_id IN ({placeholders})", ids
                    ).fetchone()[0]
                    counts["comments"] = con.execute(
                        f"SELECT COUNT(*) FROM article_comments WHERE article_id IN ({placeholders})", ids
                    ).fetchone()[0]
                else:
                    counts["comments"] = con.execute(
                        f"DELETE FROM article_comments WHERE article_id IN ({placeholders})", ids
                    ).rowcount
                    counts["social_signals"] = con.execute(
                        f"DELETE FROM social_signals WHERE article_id IN ({placeholders})", ids
                    ).rowcount
                    con.execute(f"DELETE FROM embeddings WHERE article_id IN ({placeholders})", ids)
                    counts["enrichments"] = con.execute(
                        f"DELETE FROM enrichments WHERE article_id IN ({placeholders})", ids
                    ).rowcount
                    con.execute(
                        f"DELETE FROM articles WHERE id IN ({placeholders})", ids
                    )

            if cutoff_health:
                counts["feed_health"] = con.execute(
                    "SELECT COUNT(*) FROM feed_health WHERE checked_at < ?", (cutoff_health,)
                ).fetchone()[0]
                if not dry_run:
                    con.execute("DELETE FROM feed_health WHERE checked_at < ?", (cutoff_health,))

        return counts

    def vacuum(self) -> None:
        """Reclaim disk space freed by prune()/slim_old_enrichments(). Must run
        outside any open transaction, so this uses its own bare connection
        rather than the usual _conn() contextmanager."""
        con = sqlite3.connect(str(self._path), timeout=30)
        try:
            con.execute("VACUUM")
            con.execute("ANALYZE")
        finally:
            con.close()

    def slim_old_enrichments(self, days: int) -> int:
        """NULL out extracted_text/raw_response for articles older than `days`.

        These columns are only needed during enrichment (and for debugging
        shortly after); everything the dashboard displays — summary, tier,
        sentiment, tags — lives in other columns and is untouched. Only
        articles that still have raw data are updated, so re-running this is
        a cheap no-op on already-slimmed rows. Saved stories keep their text, which
        the private site shows. Returns the number of articles slimmed.
        """
        if days <= 0:
            return 0
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        saved = self.saved_article_ids()
        with self._conn() as con:
            ids = [
                r[0] for r in con.execute(
                    "SELECT id FROM articles WHERE fetched_at < ? AND extracted_text IS NOT NULL",
                    (cutoff,),
                ).fetchall()
                if r[0] not in saved
            ]
            if not ids:
                return 0
            placeholders = ",".join("?" * len(ids))
            con.execute(f"UPDATE articles SET extracted_text = NULL WHERE id IN ({placeholders})", ids)
            con.execute(f"UPDATE enrichments SET raw_response = NULL WHERE article_id IN ({placeholders})", ids)
        return len(ids)
