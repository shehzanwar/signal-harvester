-- Taps wait here until the PC confirms it saved them.
CREATE TABLE IF NOT EXISTS taps (
    id         TEXT PRIMARY KEY,
    article_id TEXT,
    action     TEXT NOT NULL,
    value      TEXT,
    created_at TEXT NOT NULL
);

-- Live scores: the last answer per source, and when a source was last asked.
-- The scores function also creates this itself.
CREATE TABLE IF NOT EXISTS score_cache (
    key  TEXT PRIMARY KEY,
    at   INTEGER NOT NULL,
    body TEXT
);
