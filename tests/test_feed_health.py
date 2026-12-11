"""Tests for get_feed_health()'s silent_days threshold — the knob pipeline.py
uses to warn on 48h feed staleness independently of the dashboard API's
3-day display default."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from harvester.stages import fetch
from harvester.store.db import Database


def _make_db(tmp_path):
    db = Database(tmp_path / "health.db")
    db.init_schema()
    return db


def _iso(hours_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()


def test_feed_silent_at_60h_flagged_with_48h_threshold(tmp_path):
    """A feed that last returned articles 60h ago (well past 48h, short of 72h)
    must be flagged by the pipeline's 48h warning."""
    db = _make_db(tmp_path)
    db.save_feed_health([{"feed_name": "DeadFeed", "checked_at": _iso(60), "article_count": 8, "error": None}])
    db.save_feed_health([{"feed_name": "DeadFeed", "checked_at": _iso(1), "article_count": 0, "error": None}])

    results = db.get_feed_health(["DeadFeed"], silent_days=2.0)

    assert results[0]["status"] == "silent"


def test_feed_silent_at_60h_not_flagged_with_default_3day_threshold(tmp_path):
    """The same 60h-since-last-article feed should NOT yet be flagged by the
    dashboard API's more lenient 3-day default — different consumers,
    different urgency thresholds."""
    db = _make_db(tmp_path)
    db.save_feed_health([{"feed_name": "DeadFeed", "checked_at": _iso(60), "article_count": 8, "error": None}])
    db.save_feed_health([{"feed_name": "DeadFeed", "checked_at": _iso(1), "article_count": 0, "error": None}])

    results = db.get_feed_health(["DeadFeed"])  # default silent_days=3.0

    assert results[0]["status"] == "ok"


def test_feed_with_articles_never_silent_regardless_of_threshold(tmp_path):
    db = _make_db(tmp_path)
    db.save_feed_health([
        {"feed_name": "HealthyFeed", "checked_at": _iso(1), "article_count": 12, "error": None},
    ])

    results = db.get_feed_health(["HealthyFeed"], silent_days=2.0)

    assert results[0]["status"] == "ok"


def test_feed_error_status_independent_of_silent_days(tmp_path):
    db = _make_db(tmp_path)
    db.save_feed_health([
        {"feed_name": "BrokenFeed", "checked_at": _iso(1), "article_count": 0, "error": "404 Not Found"},
    ])

    results = db.get_feed_health(["BrokenFeed"], silent_days=2.0)

    assert results[0]["status"] == "error"
    assert results[0]["consecutive_errors"] == 1


def _runs(db, outcomes, delivered, sent):
    """Store one health record per outcome ('fail' or 'ok') and run the alert after each."""
    for outcome in outcomes:
        failed = outcome == "fail"
        with db._conn() as con:  # each run an hour after the one before
            stored = con.execute("SELECT COUNT(*) FROM feed_health").fetchone()[0]
        db.save_feed_health([{"feed_name": "DeadFeed", "checked_at": _iso(100 - stored),
                              "article_count": 0 if failed else 3,
                              "error": "HTTP 404" if failed else None}])
        before = len(sent)
        fetch._alert_dead_feeds(db, "p", db.get_feed_health(["DeadFeed"]))
        yield len(sent) - before


def _fake_notify(monkeypatch, delivered, sent):
    def notify(title, message, **_):
        sent.append((title, message))
        return delivered[0]

    monkeypatch.setattr(fetch, "notify", notify)


def test_dead_feed_is_reported_once_at_the_third_failed_run(tmp_path, monkeypatch):
    sent, delivered = [], [True]
    _fake_notify(monkeypatch, delivered, sent)
    db = _make_db(tmp_path)

    assert list(_runs(db, ["fail"] * 6, delivered, sent)) == [0, 0, 1, 0, 0, 0]
    assert sent == [("[p] 1 feed(s) failing", "DeadFeed: HTTP 404")]


def test_dead_feed_alert_is_retried_until_delivered(tmp_path, monkeypatch):
    sent, delivered = [], [False]
    _fake_notify(monkeypatch, delivered, sent)
    db = _make_db(tmp_path)

    assert list(_runs(db, ["fail"] * 4, delivered, sent)) == [0, 0, 1, 1]
    delivered[0] = True
    assert list(_runs(db, ["fail"] * 2, delivered, sent)) == [1, 0]


def test_a_recovered_feed_is_reported_again_on_its_next_outage(tmp_path, monkeypatch):
    sent, delivered = [], [True]
    _fake_notify(monkeypatch, delivered, sent)
    db = _make_db(tmp_path)

    assert list(_runs(db, ["fail"] * 3, delivered, sent)) == [0, 0, 1]
    assert list(_runs(db, ["ok", "fail", "fail", "fail"], delivered, sent)) == [0, 0, 0, 1]


def test_without_a_topic_nothing_is_sent_or_marked(tmp_path, monkeypatch):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.setattr("harvester.notify.httpx.post", lambda *a, **k: pytest.fail("posted"))
    db = _make_db(tmp_path)

    list(_runs(db, ["fail"] * 4, [True], []))

    assert db.get_alerted_feeds() == set()


def _entry(feed, days_old=None, published=None):
    url = f"https://example.org/{feed}/{days_old}/{published}"
    if days_old is not None:
        published = _iso(days_old * 24)
    return {"feed_name": feed, "url": url, "title": url, "published_at": published}


def test_a_new_feeds_backlog_is_skipped_and_stays_skipped(tmp_path):
    db = _make_db(tmp_path)
    db.insert_new_articles([_entry("Old", 30)])
    served = [_entry("New", 1), _entry("New", 12), _entry("New", published="soon"),
              _entry("New"), _entry("Old", 12)]

    first = fetch._drop_backlog(db, served)
    assert first == [served[0], served[2], served[3], served[4]]
    db.insert_new_articles(first)
    # The next run: "New" now has stored stories, and still lists the old one.
    assert fetch._drop_backlog(db, served) == first


def test_the_new_tables_are_added_to_an_existing_database(tmp_path):
    db = _make_db(tmp_path)
    with db._conn() as con:
        con.execute("DROP TABLE feed_alerts")
        con.execute("DROP TABLE feed_starts")
    db.init_schema()
    assert db.get_alerted_feeds() == set() and db.get_feed_starts() == {}
