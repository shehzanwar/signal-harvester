"""Conditional GET (ETag / Last-Modified) for RSS feeds."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from harvester.config import FeedConfig, ProfileConfig
from harvester.sources import rss as rss_module
from harvester.sources.rss import RSSSource
from harvester.store.db import Database

URL = "https://example.com/feed.xml"
XML = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>t</title>
<item><title>One</title><link>https://example.com/1</link></item>
<item><title>Two</title><link>https://example.com/2</link></item>
</channel></rss>"""


def _cfg(max_articles: int | None = None) -> ProfileConfig:
    return ProfileConfig(
        profile="test",
        feeds=[FeedConfig(name="f", url=URL, max_articles=max_articles)],
        watch_topics=["x"],
        sentiment_target="x",
        tiers={"T1": "x", "T2": "x", "T3": "x"},
    )


class _Resp:
    def __init__(self, status_code=200, content=XML, headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=None, response=self)  # type: ignore[arg-type]


def _validators(**overrides):
    v = {
        "etag": '"abc"',
        "last_modified": "Sun, 06 Dec 2026 10:00:00 GMT",
        "article_count": 2,
        "max_articles": 20,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    v.update(overrides)
    return {URL: v}


def _capture(monkeypatch, response):
    sent = {}

    def fake_get(url, headers=None, **kw):
        sent["headers"] = headers
        return response

    monkeypatch.setattr(rss_module.httpx, "get", fake_get)
    return sent


def test_first_fetch_is_unconditional_and_records_validators(monkeypatch):
    sent = _capture(monkeypatch, _Resp(headers={"ETag": '"v1"', "Last-Modified": "Sun, 06 Dec 2026 09:00:00 GMT"}))
    source = RSSSource(_cfg())
    articles, health = source.fetch()

    assert "If-None-Match" not in sent["headers"] and "If-Modified-Since" not in sent["headers"]
    assert len(articles) == 2
    assert source.new_validators[URL]["etag"] == '"v1"'
    assert source.new_validators[URL]["last_modified"] == "Sun, 06 Dec 2026 09:00:00 GMT"
    assert source.new_validators[URL]["article_count"] == 2
    assert health[0]["error"] is None


def test_second_fetch_sends_validators_and_304_returns_nothing(monkeypatch, caplog):
    sent = _capture(monkeypatch, _Resp(status_code=304, content=b""))
    source = RSSSource(_cfg(), validators=_validators())
    with caplog.at_level("INFO", logger="harvester.sources.rss"):
        articles, health = source.fetch()

    assert sent["headers"]["If-None-Match"] == '"abc"'
    assert sent["headers"]["If-Modified-Since"] == "Sun, 06 Dec 2026 10:00:00 GMT"
    assert articles == []
    assert source.new_validators == {}  # nothing new to persist
    assert any("feed_not_modified" in r.message for r in caplog.records)
    assert any("not_modified=1" in r.message for r in caplog.records)
    # Health keeps reporting what the feed serves, not 0 — an unchanged feed is alive, not "silent".
    assert health[0]["article_count"] == 2
    assert health[0]["error"] is None


def test_200_after_conditional_request_refreshes_validators(monkeypatch):
    _capture(monkeypatch, _Resp(headers={"ETag": '"new"'}))
    source = RSSSource(_cfg(), validators=_validators())
    articles, _ = source.fetch()

    assert len(articles) == 2
    assert source.new_validators[URL]["etag"] == '"new"'
    assert source.new_validators[URL]["last_modified"] is None


def test_validators_older_than_a_week_are_ignored(monkeypatch):
    old = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    sent = _capture(monkeypatch, _Resp())
    RSSSource(_cfg(), validators=_validators(updated_at=old)).fetch()
    assert "If-None-Match" not in sent["headers"]


def test_validators_ignored_when_feed_cap_changed(monkeypatch):
    sent = _capture(monkeypatch, _Resp())
    RSSSource(_cfg(max_articles=5), validators=_validators(max_articles=20)).fetch()
    assert "If-None-Match" not in sent["headers"]


def test_unprompted_304_without_cached_validators_is_an_error(monkeypatch):
    _capture(monkeypatch, _Resp(status_code=304, content=b""))
    _, health = RSSSource(_cfg()).fetch()
    assert health[0]["error"] is not None


def test_validators_round_trip_and_upsert(tmp_path):
    db = Database(tmp_path / "t.db")
    db.init_schema()
    assert db.get_feed_validators() == {}

    first = {URL: {"etag": '"a"', "last_modified": None, "article_count": 3, "max_articles": 20,
                   "updated_at": "2026-12-06T10:00:00+00:00"}}
    db.save_feed_validators(first)
    assert db.get_feed_validators() == first

    second = {URL: {**first[URL], "etag": '"b"', "article_count": 4}}
    db.save_feed_validators(second)
    stored = db.get_feed_validators()
    assert list(stored) == [URL]
    assert stored[URL]["etag"] == '"b"' and stored[URL]["article_count"] == 4
    db.save_feed_validators({})  # no-op, must not raise
