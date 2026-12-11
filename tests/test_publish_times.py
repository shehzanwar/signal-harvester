"""Publish times are stored as UTC, including rows saved before ISO dates were parsed."""
from __future__ import annotations

from datetime import UTC, datetime

from harvester.dates import to_utc_iso
from harvester.sources.rss import _parse_date
from harvester.store.db import Database


def test_email_and_iso_dates_become_utc():
    expected = "2026-12-09T17:30:00+00:00"
    assert _parse_date({"published": "Wed, 09 Dec 2026 12:30:00 -0500"}) == expected
    assert _parse_date({"published": "2026-12-09T12:30:00-05:00"}) == expected
    assert _parse_date({"updated": "2026-12-09T17:30:00Z"}) == expected
    assert _parse_date({"published": "2026-12-09T17:30:00"}) == expected  # no zone: UTC
    assert _parse_date({"published": "next Tuesday"}) == "next Tuesday"
    assert _parse_date({}) is None


def test_future_dates_are_capped():
    now = datetime(2026, 12, 10, tzinfo=UTC)
    assert to_utc_iso("2027-01-01T00:00:00Z", latest=now) == now.isoformat()


def test_stored_rows_are_converted_once(tmp_path):
    db = Database(tmp_path / "t.db")
    db.init_schema()
    fetched = "2026-12-09T20:00:00.123456+00:00"
    stored = {
        "verge": "2026-12-09T12:30:00-05:00",
        "dw": "2026-12-09T17:30:00Z",
        "future": "2026-12-10T09:00:00Z",
        "email": "2026-12-09T16:00:00+00:00",
        "junk": "next Tuesday",
        "none": None,
    }
    db.insert_new_articles([
        {"url": f"https://example.com/{k}", "title": k, "guid": k, "published_at": v, "fetched_at": fetched}
        for k, v in stored.items()
    ])

    def times() -> dict[str, str]:
        with db._conn() as con:
            return dict(con.execute("SELECT title, published_at FROM articles").fetchall())

    db.init_schema()
    converted = times()
    assert converted == {
        "verge": "2026-12-09T17:30:00+00:00",
        "dw": "2026-12-09T17:30:00+00:00",
        "future": fetched,
        "email": "2026-12-09T16:00:00+00:00",
        "junk": "next Tuesday",
        "none": None,
    }
    db.init_schema()
    assert times() == converted
