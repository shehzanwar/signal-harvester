from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from harvester import reception as r

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>X</title>
<item><title>  First &amp; <b>best</b>
 headline </title><link>https://ex.com/a?utm_source=x&amp;id=1#frag</link>
<pubDate>Fri, 11 Dec 2026 10:00:00 GMT</pubDate><description>BODY TEXT NOT KEPT</description></item>
<item><title>Second</title><link>https://ex.com/b</link><pubDate>Fri, 11 Dec 2030 10:00:00 GMT</pubDate></item>
<item><title>No link</title></item>
<item><title>Bad scheme</title><link>javascript:alert(1)</link></item>
<item><title>Dup</title><link>https://ex.com/b</link></item>
</channel></rss>"""


def outlet(i: str = "ex") -> r.Outlet:
    return r.Outlet(i, i.upper(), "https://ex.com/feed", "centre", "US", False, "why")


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_keeps_headline_link_time_only():
    items, malformed = r.parse_feed(RSS, NOW)
    assert not malformed
    assert [i["url"] for i in items] == ["https://ex.com/a?id=1", "https://ex.com/b"]
    assert items[0]["title"] == "First & best headline"
    assert items[0]["published_at"] == "2026-12-11T10:00:00Z"
    assert items[1]["published_at"] is None  # a future date is dropped, not trusted
    assert set(items[0]) == {"title", "url", "published_at"}  # no article text


def test_parse_garbage_is_malformed():
    items, malformed = r.parse_feed(b"<html><body>nope</body></html>", NOW)
    assert items == [] and malformed


def test_collect_logs_every_attempt_and_stores_headlines(tmp_path):
    db = tmp_path / "rc.db"

    def handler(req: httpx.Request) -> httpx.Response:
        host = req.url.host
        if host == "ok.test":
            return httpx.Response(200, content=RSS, headers={"etag": "abc"})
        if host == "blocked.test":
            return httpx.Response(403)
        if host == "gone.test":
            return httpx.Response(500)
        if host == "slow.test":
            raise httpx.ReadTimeout("slow")
        if host == "html.test":
            return httpx.Response(200, content=b"<html>hi</html>")
        return httpx.Response(200, content=b'<?xml version="1.0"?><rss version="2.0"><channel/></rss>')

    outlets = [
        r.Outlet(n, n, f"https://{n}.test/f", "left", "US", False, "x")
        for n in ("ok", "blocked", "gone", "slow", "html", "empty")
    ]
    res = r.collect(outlets, db, now=NOW, client=client(handler), pause=0)
    assert {x["outlet"]: x["status"] for x in res} == {
        "ok": "ok", "blocked": "blocked", "gone": "http_error",
        "slow": "timeout", "html": "parse_error", "empty": "empty",
    }
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM readings").fetchone()[0] == 6
    assert con.execute("SELECT COUNT(*) FROM headlines").fetchone()[0] == 2
    assert con.execute("SELECT etag FROM feed_state WHERE outlet_id='ok'").fetchone()[0] == "abc"


def test_second_reading_counts_only_new_and_uses_validators(tmp_path):
    db = tmp_path / "rc.db"
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(dict(req.headers))
        if "if-none-match" in req.headers:
            return httpx.Response(304)
        return httpx.Response(200, content=RSS, headers={"etag": "v1"})

    c = client(handler)
    first = r.collect([outlet()], db, now=NOW, client=c, pause=0)[0]
    assert first["new"] == 2
    second = r.collect([outlet()], db, now=NOW + timedelta(hours=1), client=c, pause=0)[0]
    assert second["status"] == "not_modified"
    assert r.status_report(db, [outlet()], hours=10**4)[0]["ok"] == 2


def test_unchanged_feed_without_validators_does_not_duplicate(tmp_path):
    db = tmp_path / "rc.db"
    c = client(lambda req: httpx.Response(200, content=RSS))
    r.collect([outlet()], db, now=NOW, client=c, pause=0)
    again = r.collect([outlet()], db, now=NOW + timedelta(hours=1), client=c, pause=0)[0]
    assert again["new"] == 0
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM headlines").fetchone()[0] == 2
    first_seen, last_seen = con.execute("SELECT first_seen, last_seen FROM headlines LIMIT 1").fetchone()
    assert first_seen < last_seen


def test_retention_keeps_14_days(tmp_path):
    db = tmp_path / "rc.db"
    con = r.connect(db)
    for days, url in ((15, "old"), (13, "recent")):
        t = r._iso(NOW - timedelta(days=days))
        con.execute("INSERT INTO headlines VALUES ('ex', ?, 't', NULL, ?, ?)", (url, t, t))
        con.execute("INSERT INTO readings(outlet_id, read_at, status) VALUES ('ex', ?, 'ok')", (t,))
    con.commit()
    assert r.prune(con, NOW) == {"headlines": 1, "readings": 1}
    assert [x[0] for x in con.execute("SELECT url FROM headlines")] == ["recent"]
    assert con.execute("SELECT COUNT(*) FROM readings").fetchone()[0] == 1


def test_collect_prunes_each_run(tmp_path):
    db = tmp_path / "rc.db"
    con = r.connect(db)
    t = r._iso(NOW - timedelta(days=20))
    con.execute("INSERT INTO headlines VALUES ('ex', 'old', 't', NULL, ?, ?)", (t, t))
    con.commit()
    con.close()
    r.collect([outlet()], db, now=NOW, client=client(lambda q: httpx.Response(200, content=RSS)), pause=0)
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM headlines WHERE url='old'").fetchone()[0] == 0


def test_one_outlet_failing_does_not_stop_others(tmp_path):
    def handler(req):
        if req.url.host == "bad.test":
            raise httpx.ConnectError("boom")
        return httpx.Response(200, content=RSS)

    outs = [r.Outlet("bad", "b", "https://bad.test/f", "left", "US", False, "x"), outlet("good")]
    res = r.collect(outs, tmp_path / "rc.db", now=NOW, client=client(handler), pause=0)
    assert [x["status"] for x in res] == ["network_error", "ok"]


@pytest.mark.parametrize("hhmm,quiet", [("05:29", False), ("05:30", True), ("06:00", True),
                                        ("06:59", True), ("07:00", False), ("12:00", False)])
def test_quiet_hours(hhmm, quiet):
    h, m = map(int, hhmm.split(":"))
    assert r.in_quiet_hours(datetime(2026, 12, 11, h, m)) is quiet


def test_collect_cli_skips_in_quiet_hours(tmp_path, monkeypatch):
    monkeypatch.setattr(r, "in_quiet_hours", lambda now=None: True)
    monkeypatch.setattr(r, "collect", lambda *a, **k: pytest.fail("must not collect"))
    assert r.main(["--db", str(tmp_path / "x.db"), "collect"]) == 0
    assert not (tmp_path / "x.db").exists()


def test_outlet_file_is_valid_and_balanced():
    on = r.load_outlets()
    allo = r.load_outlets(include_disabled=True)
    assert len({o.id for o in allo}) == len(allo)
    assert all(o.feed.startswith("https://") and o.reason for o in allo)
    left = sum(o.side == "left" for o in on)
    right = sum(o.side == "right" for o in on)
    assert abs(left - right) <= 2
    assert len(on) >= 20


def test_separate_from_briefing_db():
    assert r.DEFAULT_DB.name == "reception.db"
    assert "daily-briefing" not in str(r.DEFAULT_DB)


def test_publish_time_from_updated_and_bad_dates():
    feed = (b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>x</title>'
            b'<entry><title>A</title><link href="https://ex.com/a"/><updated>2026-12-11T09:30:00Z</updated></entry>'
            b'<entry><title>B</title><link href="https://ex.com/b"/><updated>0001-01-01T00:00:00Z</updated></entry>'
            b'</feed>')
    items, _ = r.parse_feed(feed, NOW)
    assert items[0]["published_at"] == "2026-12-11T09:30:00Z"
    assert items[1]["title"] == "B"  # an unusable date never drops the headline
