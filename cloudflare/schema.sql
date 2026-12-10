-- Taps wait here until the PC confirms it saved them.
CREATE TABLE IF NOT EXISTS taps (
    id         TEXT PRIMARY KEY,
    article_id TEXT,
    action     TEXT NOT NULL,
    value      TEXT,
    created_at TEXT NOT NULL
);
