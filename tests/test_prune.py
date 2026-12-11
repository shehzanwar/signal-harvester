"""Tests for tiered retention pruning (Database.prune / slim_old_enrichments)."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from harvester.__main__ import main
from harvester.store.db import Database


def _make_db(tmp_path):
    db = Database(tmp_path / "prune.db")
    db.init_schema()
    return db


def _iso(days_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()


def _insert(con, aid, tier, days_ago, with_comment=False, with_social=False):
    ts = _iso(days_ago)
    con.execute(
        """INSERT INTO articles (id, feed_name, url, title, fetched_at, status, extracted_text)
           VALUES (?, 'feed', ?, ?, ?, 'enriched', 'raw article body')""",
        (aid, f"https://example.com/{aid}", f"title {aid}", ts),
    )
    con.execute(
        """INSERT INTO enrichments
           (article_id, summary, tier, sentiment_label, sentiment_score,
            tags, model, prompt_version, enriched_at, raw_response)
           VALUES (?, 's', ?, 'neutral', 0.0, '[]', 'm', 'v1', ?, 'raw llm output')""",
        (aid, tier, ts),
    )
    if with_comment:
        con.execute(
            """INSERT INTO article_comments (article_id, source, comment_text, fetched_at)
               VALUES (?, 'hn', 'a comment', ?)""",
            (aid, ts),
        )
    if with_social:
        con.execute(
            """INSERT INTO social_signals (article_id, source, score, comments, fetched_at)
               VALUES (?, 'hn', 10, 2, ?)""",
            (aid, ts),
        )


def test_t1_never_pruned_regardless_of_age(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "old_t1", "T1", days_ago=9999)
        con.commit()
    db.prune(article_days=1, health_days=1, t3_days=1, noise_days=1)
    with sqlite3.connect(str(db._path)) as con:
        assert con.execute("SELECT COUNT(*) FROM articles WHERE id='old_t1'").fetchone()[0] == 1


def test_tiers_use_independent_windows(tmp_path):
    """A 10-day-old T3 article is pruned (t3_days=5) while a 10-day-old T2
    article survives (article_days=30) — the tiers must not share one cutoff."""
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "t3_old", "T3", days_ago=10)
        _insert(con, "t2_old", "T2", days_ago=10)
        con.commit()
    db.prune(article_days=30, health_days=30, t3_days=5, noise_days=30)
    with sqlite3.connect(str(db._path)) as con:
        remaining = {r[0] for r in con.execute("SELECT id FROM articles").fetchall()}
    assert remaining == {"t2_old"}


def test_prune_deletes_comments_without_fk_violation(tmp_path):
    """Regression test: article_comments references articles(id) and this
    connection runs with PRAGMA foreign_keys=ON. Pruning an article that still
    has comment rows must not raise 'FOREIGN KEY constraint failed'."""
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "commented", "T3", days_ago=30, with_comment=True, with_social=True)
        con.commit()

    counts = db.prune(article_days=90, health_days=30, t3_days=5, noise_days=3)

    assert counts["comments"] == 1
    assert counts["social_signals"] == 1
    assert counts["articles"] == 1
    with sqlite3.connect(str(db._path)) as con:
        assert con.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM article_comments").fetchone()[0] == 0


def test_dry_run_deletes_nothing(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "t3_old", "T3", days_ago=10, with_comment=True)
        con.commit()
    counts = db.prune(article_days=30, health_days=30, t3_days=5, noise_days=30, dry_run=True)
    assert counts["articles"] == 1
    assert counts["comments"] == 1
    with sqlite3.connect(str(db._path)) as con:
        assert con.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 1


def test_slim_old_enrichments_clears_raw_text_only(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "old", "T2", days_ago=10)
        _insert(con, "recent", "T2", days_ago=1)
        con.commit()

    slimmed = db.slim_old_enrichments(days=7)

    assert slimmed == 1
    with sqlite3.connect(str(db._path)) as con:
        old_row = con.execute(
            "SELECT a.extracted_text, e.raw_response, e.summary FROM articles a "
            "JOIN enrichments e ON e.article_id = a.id WHERE a.id = 'old'"
        ).fetchone()
        recent_row = con.execute(
            "SELECT a.extracted_text, e.raw_response FROM articles a "
            "JOIN enrichments e ON e.article_id = a.id WHERE a.id = 'recent'"
        ).fetchone()
    assert old_row[0] is None and old_row[1] is None
    assert old_row[2] == "s"  # summary untouched
    assert recent_row[0] is not None and recent_row[1] is not None


def _prune_cli(tmp_path, monkeypatch, *args):
    profile = tmp_path / "p.yaml"
    profile.write_text(
        "profile: prune\n"
        "feeds: [{name: f, url: 'https://example.com/f.xml'}]\n"
        "watch_topics: [security]\n"
        "sentiment_target: a team\n"
        "tiers: {T1: a, T2: b, T3: c}\n"
        "llm: {backend: llamacpp, base_url: 'http://localhost:1/v1', model: m}\n"
        f"output: {{root: '{tmp_path.as_posix()}'}}\n"
        "retention: {article_days: 90, t3_days: 21, noise_days: 3, health_days: 30}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("sys.argv", ["harvester", "--profile", str(profile), "prune", *args])
    monkeypatch.setattr("harvester.__main__._load_dotenv", lambda: None)
    main()


def _old_rows(tmp_path):
    db = Database(tmp_path / "prune.db")
    db.init_schema()
    with sqlite3.connect(str(db._path)) as con:
        for tier in ("T2", "T3", "NOISE"):
            _insert(con, tier, tier, days_ago=400)
        con.execute("INSERT INTO feed_health (feed_name, checked_at) VALUES ('f', ?)", (_iso(400),))
        con.commit()
    return db


def _count(db, table):
    with sqlite3.connect(str(db._path)) as con:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_prune_article_days_zero_keeps_every_article(tmp_path, monkeypatch):
    db = _old_rows(tmp_path)
    _prune_cli(tmp_path, monkeypatch, "--article-days", "0")
    assert _count(db, "articles") == 3
    assert _count(db, "feed_health") == 0  # health_days still comes from the profile


def test_prune_health_days_zero_keeps_every_health_record(tmp_path, monkeypatch):
    db = _old_rows(tmp_path)
    _prune_cli(tmp_path, monkeypatch, "--health-days", "0")
    assert _count(db, "feed_health") == 1
    assert _count(db, "articles") == 0  # article windows still come from the profile


def _tap(con, tap_id, action, article=None, value=None, minute=0):
    con.execute(
        "INSERT INTO feedback (id, article_id, action, value, created_at, pulled_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (tap_id, article, action, value, f"2026-12-10T00:{minute:02d}:00Z", _iso(0)),
    )


def _state(db):
    with sqlite3.connect(str(db._path)) as con:
        return {
            aid: (text, raw) for aid, text, raw in con.execute(
                "SELECT a.id, a.extracted_text, e.raw_response FROM articles a"
                " JOIN enrichments e ON e.article_id = a.id"
            )
        }


def test_saved_stories_survive_the_clean_up_with_their_text(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        for aid in ("kept", "unsaved", "undone", "restored", "never"):
            _insert(con, aid, "T3", days_ago=40, with_comment=True, with_social=True)
        _tap(con, "1", "save", "kept")
        _tap(con, "2", "save", "unsaved")
        _tap(con, "3", "unsave", "unsaved", minute=1)
        _tap(con, "4", "save", "undone")
        _tap(con, "5", "undo", value="4", minute=1)
        _tap(con, "6", "save", "restored")
        _tap(con, "7", "unsave", "restored", minute=1)
        _tap(con, "8", "undo", value="7", minute=2)
        con.commit()
    assert db.saved_article_ids() == {"kept", "restored"}

    limits = {"article_days": 90, "health_days": 30, "t3_days": 21, "noise_days": 3}
    would = db.prune(**limits, dry_run=True)
    assert (would["articles"], would["comments"], would["social_signals"]) == (3, 3, 3)
    assert db.slim_old_enrichments(7) == 3
    assert db.prune(**limits)["articles"] == 3

    left = _state(db)
    assert set(left) == {"kept", "restored"}
    assert left["kept"] == ("raw article body", "raw llm output")
    with sqlite3.connect(str(db._path)) as con:
        assert con.execute("SELECT COUNT(*) FROM article_comments").fetchone()[0] == 2


def test_an_unsaved_story_is_cleaned_up_as_before(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "was_saved", "T3", days_ago=40)
        _tap(con, "1", "save", "was_saved")
        con.commit()
    assert db.prune(article_days=90, health_days=30, t3_days=21)["articles"] == 0
    with sqlite3.connect(str(db._path)) as con:
        _tap(con, "2", "unsave", "was_saved", minute=1)
        con.commit()
    assert db.slim_old_enrichments(7) == 1
    assert db.prune(article_days=90, health_days=30, t3_days=21)["articles"] == 1
