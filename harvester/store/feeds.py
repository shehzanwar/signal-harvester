from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from harvester.store.base import StoreBase

log = logging.getLogger(__name__)


class FeedsMixin(StoreBase):
    """Per-feed state: conditional-GET validators and fetch health."""

    def get_feed_validators(self) -> dict[str, dict[str, Any]]:
        """Stored conditional-GET validators, keyed by feed URL."""
        with self._conn() as con:
            rows = con.execute(
                "SELECT url, etag, last_modified, article_count, max_articles, updated_at FROM feed_cache"
            ).fetchall()
        return {r["url"]: {k: r[k] for k in r.keys() if k != "url"} for r in rows}

    def save_feed_validators(self, validators: dict[str, dict[str, Any]]) -> None:
        """Upsert validators learned from full (200) feed responses."""
        if not validators:
            return
        with self._conn() as con:
            con.executemany(
                """INSERT INTO feed_cache (url, etag, last_modified, article_count, max_articles, updated_at)
                   VALUES (:url, :etag, :last_modified, :article_count, :max_articles, :updated_at)
                   ON CONFLICT(url) DO UPDATE SET
                       etag = excluded.etag,
                       last_modified = excluded.last_modified,
                       article_count = excluded.article_count,
                       max_articles = excluded.max_articles,
                       updated_at = excluded.updated_at""",
                [{"url": url, **v} for url, v in validators.items()],
            )

    def get_alerted_feeds(self) -> set[str]:
        with self._conn() as con:
            return {r["feed_name"] for r in con.execute("SELECT feed_name FROM feed_alerts")}

    def save_feed_alerts(self, feed_names: list[str], alerted_at: str) -> None:
        with self._conn() as con:
            con.executemany(
                "INSERT OR REPLACE INTO feed_alerts (feed_name, alerted_at) VALUES (?, ?)",
                [(name, alerted_at) for name in feed_names],
            )

    def clear_feed_alerts(self, feed_names: list[str]) -> None:
        with self._conn() as con:
            con.executemany("DELETE FROM feed_alerts WHERE feed_name=?", [(n,) for n in feed_names])

    def get_feed_starts(self) -> dict[str, str]:
        with self._conn() as con:
            return {r["feed_name"]: r["started_at"] for r in con.execute("SELECT * FROM feed_starts")}

    def save_feed_starts(self, feed_names: list[str], started_at: str) -> None:
        with self._conn() as con:
            con.executemany(
                "INSERT OR IGNORE INTO feed_starts (feed_name, started_at) VALUES (?, ?)",
                [(name, started_at) for name in feed_names],
            )

    def get_feeds_with_articles(self) -> set[str]:
        with self._conn() as con:
            return {r["feed_name"] for r in con.execute("SELECT DISTINCT feed_name FROM articles")}

    def save_feed_health(self, records: list[dict[str, Any]]) -> None:
        """Persist one health record per feed from the current pipeline run."""
        with self._conn() as con:
            con.executemany(
                """INSERT INTO feed_health (feed_name, checked_at, article_count, error)
                   VALUES (:feed_name, :checked_at, :article_count, :error)""",
                records,
            )

    def get_feed_health(self, feed_names: list[str], silent_days: float = 3.0) -> list[dict[str, Any]]:
        """Return one summary dict per feed name, including feeds never checked.

        silent_days controls how long a feed can return zero new articles
        before its status flips to "silent" — the dashboard API uses the
        3-day default; the post-fetch staleness warning in stages/fetch.py uses
        2 days (48h) instead, since a daily-run feed silent for 48h is
        actionable sooner than the display threshold implies.
        """
        if not feed_names:
            return []

        # Fetch the last 10 records per feed (sufficient for consecutive-error detection
        # and the silence check on a daily pipeline).
        placeholders = ",".join("?" * len(feed_names))
        with self._conn() as con:
            rows = con.execute(
                f"""SELECT feed_name, checked_at, article_count, error
                    FROM feed_health
                    WHERE feed_name IN ({placeholders})
                    ORDER BY feed_name, checked_at DESC""",
                feed_names,
            ).fetchall()

        feed_records: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            name = r["feed_name"]
            if name not in feed_records:
                feed_records[name] = []
            if len(feed_records[name]) < 10:
                feed_records[name].append(dict(r))

        silent_threshold = (
            datetime.now(UTC) - timedelta(days=silent_days)
        ).isoformat()

        results = []
        for name in feed_names:
            records = feed_records.get(name, [])
            if not records:
                results.append({
                    "feed_name": name,
                    "last_checked": None,
                    "last_article_count": None,
                    "last_error": None,
                    "consecutive_errors": 0,
                    "status": "unknown",
                })
                continue

            latest = records[0]
            consecutive_errors = sum(
                1 for _ in (r for r in records if r["error"])
                if True  # count leading errors
            )
            # count only the unbroken leading run of errors
            consecutive_errors = 0
            for r in records:
                if r["error"]:
                    consecutive_errors += 1
                else:
                    break

            if latest["error"]:
                status = "error"
            elif latest["article_count"] == 0:
                last_seen = next(
                    (r["checked_at"] for r in records if r["article_count"] > 0),
                    None,
                )
                status = "silent" if (last_seen is None or last_seen < silent_threshold) else "ok"
            else:
                status = "ok"

            results.append({
                "feed_name": name,
                "last_checked": latest["checked_at"],
                "last_article_count": latest["article_count"],
                "last_error": latest["error"],
                "consecutive_errors": consecutive_errors,
                "status": status,
            })

        return results
