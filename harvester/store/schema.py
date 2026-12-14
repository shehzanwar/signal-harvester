from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime

from harvester.dates import to_utc_iso
from harvester.store.base import StoreBase

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id             TEXT PRIMARY KEY,
    feed_name      TEXT NOT NULL,
    url            TEXT NOT NULL,
    guid           TEXT,
    title          TEXT NOT NULL,
    published_at   TEXT,
    fetched_at     TEXT NOT NULL,
    extracted_text TEXT,
    summary        TEXT,
    status         TEXT NOT NULL DEFAULT 'fetched',
    retry_count    INTEGER DEFAULT 0,
    cluster_id     TEXT
);

CREATE TABLE IF NOT EXISTS enrichments (
    article_id                   TEXT PRIMARY KEY REFERENCES articles(id),
    summary                      TEXT NOT NULL,
    tier                         TEXT NOT NULL CHECK (tier IN ('T1','T2','T3','NOISE')),
    tier_rationale               TEXT,
    sentiment_label              TEXT NOT NULL CHECK (sentiment_label IN ('positive','negative','neutral','mixed')),
    sentiment_score              REAL NOT NULL CHECK (sentiment_score BETWEEN -1.0 AND 1.0),
    sentiment_rationale          TEXT,
    predicted_reaction_label     TEXT CHECK (predicted_reaction_label IN ('positive','negative','neutral','mixed')),
    predicted_reaction_score     REAL CHECK (predicted_reaction_score BETWEEN -1.0 AND 1.0),
    predicted_reaction_rationale TEXT,
    public_sentiment_label       TEXT CHECK (public_sentiment_label IN ('positive','negative','neutral','mixed')),
    public_sentiment_score       REAL CHECK (public_sentiment_score BETWEEN -1.0 AND 1.0),
    dominant_emotion             TEXT,
    sentiment_confidence         TEXT CHECK (sentiment_confidence IN ('high','medium','low','predicted')),
    perception_gap               REAL,
    composite_sentiment_score    REAL CHECK (composite_sentiment_score BETWEEN -1.0 AND 1.0),
    tags                         TEXT NOT NULL,
    entities                     TEXT NOT NULL DEFAULT '[]',
    niches                       TEXT NOT NULL DEFAULT '[]',
    demoted_from_t1              INTEGER NOT NULL DEFAULT 0,
    model_tier                   TEXT,
    tier_change_reason           TEXT,
    taste_match                  TEXT,
    model                        TEXT NOT NULL,
    prompt_version               TEXT NOT NULL,
    raw_response                 TEXT,
    enriched_at                  TEXT NOT NULL,
    latency_ms                   INTEGER
);

CREATE TABLE IF NOT EXISTS social_signals (
    article_id  TEXT NOT NULL,
    source      TEXT NOT NULL,
    score       INTEGER NOT NULL DEFAULT 0,
    comments    INTEGER NOT NULL DEFAULT 0,
    permalink   TEXT,
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (article_id, source)
);

CREATE TABLE IF NOT EXISTS runs (
    id          TEXT PRIMARY KEY,
    profile     TEXT,
    started_at  TEXT,
    finished_at TEXT,
    fetched     INTEGER,
    new         INTEGER,
    enriched    INTEGER,
    failed      INTEGER,
    notes       TEXT
);

-- Conditional-GET validators per feed URL (see harvester/sources/rss.py).
CREATE TABLE IF NOT EXISTS feed_cache (
    url           TEXT PRIMARY KEY,
    etag          TEXT,
    last_modified TEXT,
    article_count INTEGER NOT NULL DEFAULT 0,
    max_articles  INTEGER,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feed_health (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_name     TEXT NOT NULL,
    checked_at    TEXT NOT NULL,
    article_count INTEGER NOT NULL DEFAULT 0,
    error         TEXT
);

-- Feeds whose current outage has been reported (see harvester/stages/fetch.py).
CREATE TABLE IF NOT EXISTS feed_alerts (
    feed_name  TEXT PRIMARY KEY,
    alerted_at TEXT NOT NULL
);

-- When a feed that had no stored stories was first read: entries much older than
-- this are its backlog, not news.
CREATE TABLE IF NOT EXISTS feed_starts (
    feed_name  TEXT PRIMARY KEY,
    started_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS article_comments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id     TEXT NOT NULL REFERENCES articles(id),
    source         TEXT NOT NULL,
    comment_text   TEXT NOT NULL,
    comment_score  INTEGER,
    comment_author TEXT,
    comment_url    TEXT,
    fetched_at     TEXT NOT NULL,
    UNIQUE(article_id, source, comment_text)
);

CREATE TABLE IF NOT EXISTS taste_profile (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    year        INTEGER,
    type        TEXT NOT NULL CHECK (type IN ('movie','show')),
    status      TEXT NOT NULL CHECK (status IN ('watched','watchlist','rated')),
    rating      REAL,
    source      TEXT NOT NULL CHECK (source IN ('letterboxd','trakt')),
    updated_at  TEXT NOT NULL
);

-- Feedback and follow taps from the private site (see harvester/taps.py). The id
-- is made on the phone, so a tap pulled twice is stored once. Never pruned.
CREATE TABLE IF NOT EXISTS feedback (
    id         TEXT PRIMARY KEY,
    article_id TEXT,
    action     TEXT NOT NULL,
    value      TEXT,
    created_at TEXT NOT NULL,
    pulled_at  TEXT NOT NULL
);

-- A copy of each tapped story, taken when the tap is pulled, so weights and
-- golden-set candidates outlive the story. `text` is kept for "Wrong tier" only.
CREATE TABLE IF NOT EXISTS feedback_articles (
    tap_id     TEXT PRIMARY KEY,
    article_id TEXT NOT NULL,
    title      TEXT NOT NULL,
    source     TEXT NOT NULL,
    tags       TEXT NOT NULL,
    tier       TEXT NOT NULL,
    text       TEXT
);

CREATE INDEX IF NOT EXISTS idx_articles_status     ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_fetched_at ON articles(fetched_at);
CREATE INDEX IF NOT EXISTS idx_enrichments_tier    ON enrichments(tier);
CREATE INDEX IF NOT EXISTS idx_enrichments_at      ON enrichments(enriched_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_articles_feed_guid ON articles(feed_name, guid)
    WHERE guid IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_feed_health_feed ON feed_health(feed_name, checked_at);
CREATE INDEX IF NOT EXISTS idx_comments_article ON article_comments(article_id);
CREATE INDEX IF NOT EXISTS idx_taste_profile_title ON taste_profile(title);
"""

# FTS5 virtual table + triggers — created separately from _SCHEMA so they can be
# applied as a migration to existing DBs without touching the main schema script.
_FTS_INIT: list[str] = [
    """CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
        article_id UNINDEXED,
        title,
        enrich_summary,
        tags,
        tokenize='porter ascii'
    )""",
    # INSERT OR REPLACE on enrichments fires DELETE + INSERT, so the delete
    # trigger cleans up the old FTS row before the insert trigger adds the new one.
    """CREATE TRIGGER IF NOT EXISTS fts_enrich_after_insert
    AFTER INSERT ON enrichments BEGIN
        DELETE FROM articles_fts WHERE article_id = NEW.article_id;
        INSERT INTO articles_fts(article_id, title, enrich_summary, tags)
        SELECT NEW.article_id, a.title, NEW.summary, NEW.tags
        FROM articles a WHERE a.id = NEW.article_id;
    END""",
    """CREATE TRIGGER IF NOT EXISTS fts_enrich_after_delete
    AFTER DELETE ON enrichments BEGIN
        DELETE FROM articles_fts WHERE article_id = OLD.article_id;
    END""",
]


class SchemaMixin(StoreBase):
    """Schema creation and migrations."""

    def init_schema(self) -> None:
        with self._conn() as con:
            con.executescript(_SCHEMA)
        # Safe migrations for existing DBs
        for stmt in [
            "ALTER TABLE articles ADD COLUMN retry_count INTEGER DEFAULT 0",
            "ALTER TABLE articles ADD COLUMN cluster_id TEXT",
            "ALTER TABLE enrichments ADD COLUMN predicted_reaction_label TEXT",
            "ALTER TABLE enrichments ADD COLUMN predicted_reaction_score REAL",
            "ALTER TABLE enrichments ADD COLUMN predicted_reaction_rationale TEXT",
            "ALTER TABLE enrichments ADD COLUMN public_sentiment_label TEXT",
            "ALTER TABLE enrichments ADD COLUMN public_sentiment_score REAL",
            "ALTER TABLE enrichments ADD COLUMN dominant_emotion TEXT",
            "ALTER TABLE enrichments ADD COLUMN sentiment_confidence TEXT",
            "ALTER TABLE enrichments ADD COLUMN perception_gap REAL",
            "ALTER TABLE enrichments ADD COLUMN composite_sentiment_score REAL",
            "ALTER TABLE article_comments ADD COLUMN comment_url TEXT",
            "ALTER TABLE enrichments ADD COLUMN entities TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE enrichments ADD COLUMN niches TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE enrichments ADD COLUMN demoted_from_t1 INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE enrichments ADD COLUMN taste_match TEXT",
            "ALTER TABLE enrichments ADD COLUMN model_tier TEXT",
            "ALTER TABLE enrichments ADD COLUMN tier_change_reason TEXT",
        ]:
            try:
                with self._conn() as con:
                    con.execute(stmt)
            except sqlite3.OperationalError:
                pass  # column already exists

        self._backfill_model_tier()
        self._migrate_social_source_check()
        self._migrate_fts()
        self._migrate_publish_times()

    def _backfill_model_tier(self) -> None:
        """Rows from before prompt v17 have no record of the model's own tier: use the
        stored one. Rows that were already cut back stay as they are (reason unknown)."""
        with self._conn() as con:
            con.execute("UPDATE enrichments SET model_tier = tier WHERE model_tier IS NULL")

    def _migrate_publish_times(self) -> None:
        """Convert publish times stored as the feed sent them (ISO 8601 with another
        zone, or Z) to UTC. Converted rows no longer match, so this runs once."""
        with self._conn() as con:
            rows = con.execute(
                "SELECT id, published_at, fetched_at FROM articles WHERE published_at NOT LIKE '%+00:00'"
            ).fetchall()
            updates = []
            for row in rows:
                # A future time is capped at the fetch time, as it would have been then.
                latest = to_utc_iso(row["fetched_at"], latest=datetime.now(UTC))
                fixed = latest and to_utc_iso(row["published_at"], latest=datetime.fromisoformat(latest))
                if fixed:
                    updates.append((fixed, row["id"]))
            if updates:
                con.executemany("UPDATE articles SET published_at=? WHERE id=?", updates)
                log.info("migrated publish times to UTC: %d rows", len(updates))

    def _migrate_social_source_check(self) -> None:
        """Drop the legacy `CHECK (source IN ('hn','reddit'))` on social_signals.

        SQLite can't ALTER a constraint, so rebuild the table when the old CHECK
        is still present. Idempotent: no-op once the constraint is gone.
        """
        with self._conn() as con:
            row = con.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='social_signals'"
            ).fetchone()
            if not row or "CHECK" not in (row[0] or ""):
                return
            log.info("migrating social_signals: dropping source CHECK constraint")
            con.executescript(
                """
                CREATE TABLE social_signals_new (
                    article_id  TEXT NOT NULL,
                    source      TEXT NOT NULL,
                    score       INTEGER NOT NULL DEFAULT 0,
                    comments    INTEGER NOT NULL DEFAULT 0,
                    permalink   TEXT,
                    fetched_at  TEXT NOT NULL,
                    PRIMARY KEY (article_id, source)
                );
                INSERT OR IGNORE INTO social_signals_new
                    SELECT article_id, source, score, comments, permalink, fetched_at
                    FROM social_signals;
                DROP TABLE social_signals;
                ALTER TABLE social_signals_new RENAME TO social_signals;
                """
            )

    def _migrate_fts(self) -> None:
        """Create FTS5 table + triggers and backfill any un-indexed enrichments."""
        for stmt in _FTS_INIT:
            try:
                with self._conn() as con:
                    con.execute(stmt)
            except sqlite3.OperationalError:
                pass  # already exists
        # Backfill rows that existed before the FTS table was created.
        with self._conn() as con:
            con.execute(
                """INSERT INTO articles_fts(article_id, title, enrich_summary, tags)
                   SELECT e.article_id, a.title, e.summary, e.tags
                   FROM enrichments e
                   JOIN articles a ON a.id = e.article_id
                   WHERE e.article_id NOT IN (SELECT article_id FROM articles_fts)"""
            )
