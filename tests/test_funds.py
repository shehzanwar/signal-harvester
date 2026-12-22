"""Fund cards: field checks, what counts as filed, and keeping the last good copy.

Nothing here talks to Equibles. The funds and companies are made up.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harvester.funds import fetch, rows
from harvester.keyed import SourceError

NOW = datetime(2027, 1, 13, 14, 0, tzinfo=UTC)
A = fetch.Fund("Alpha Fund", "1000001")
B = fetch.Fund("Beta Fund", "1000002")  # not on the curated list


def position(now: int, before: int, company: str = "Example Corp.", kind: str = "Common",
             value: int = 100) -> dict:
    return {"company": company, "ticker": "EXMP", "positionType": kind, "currentShares": now,
            "previousShares": before, "deltaValue": value}


def reply(report: str = "2026-09-30", previous: str = "2026-06-30", **lists) -> dict:
    out: dict = {"reportDate": report, "previousReportDate": previous}
    for bucket in rows.BUCKETS:
        out[bucket] = lists.get(bucket, [])
        out[f"{bucket}Total"] = lists.get(f"{bucket}Total", len(out[bucket]))
    return out


def test_the_four_lists_are_named_and_options_are_labelled():
    got = rows.activity(reply(
        initiated=[position(10, 0, kind="Put")], increased=[position(30, 20)],
        reduced=[position(5, 20, kind="Call")], exited=[position(0, 7)]))
    assert got["new"][0]["kind"] == "put" and got["cut"][0]["kind"] == "call"
    assert got["added"][0]["change_pct"] == 50.0 and got["sold"][0]["now"] == 0
    assert got["totals"] == {"new": 1, "added": 1, "cut": 1, "sold": 1}


def test_only_the_largest_moves_are_kept_with_the_true_count():
    many = [position(i + 1, 0, company=f"C{i}", value=i) for i in range(40)]
    got = rows.activity(reply(initiated=many, initiatedTotal=900))
    assert len(got["new"]) == 25 and got["new"][0]["company"] == "C39"
    assert got["totals"]["new"] == 900


@pytest.mark.parametrize("change", [
    {"reportDate": "2026-09-29"}, {"reportDate": None}, {"previousReportDate": "2026-09-30"},
    {"initiated": [position(10, 5)]}, {"exited": [position(1, 5)]},
    {"increased": [position(5, 5)]}, {"reduced": [position(0, 5)]},
    {"increased": [position(6, 5, kind="Swap")]}, {"increased": [position(6, 5, company="")]},
    {"increased": "none"},
])
def test_anything_odd_refuses_the_whole_reply(change):
    body = reply()
    body.update(change)
    for bucket in rows.BUCKETS:
        if isinstance(body[bucket], list):
            body[f"{bucket}Total"] = len(body[bucket])
    with pytest.raises(rows.BadReply):
        rows.activity(body)


def test_everything_sold_and_nothing_else_looks_unfinished():
    sold = [position(0, 5, company=f"C{i}") for i in range(8)]
    with pytest.raises(rows.BadReply, match="incomplete"):
        rows.activity(reply(exited=sold))


@pytest.mark.parametrize("today,due", [
    (date(2026, 12, 22), date(2026, 9, 30)), (date(2027, 1, 13), date(2026, 9, 30)),
    (date(2027, 2, 14), date(2026, 9, 30)), (date(2027, 2, 20), date(2026, 12, 31)),
])
def test_the_quarter_that_is_due(today, due):
    assert fetch.due_quarter(today) == due


def source(quarter: str, activity: dict | None = None, *, calls: list | None = None,
           status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if calls is not None:
            calls.append(path)
        if status != 200:
            return httpx.Response(status)
        if path == "/v1/super-investors":
            return httpx.Response(200, json={"data": [{"cik": A.cik, "asOf": quarter}]})
        if path.endswith("/summary"):
            return httpx.Response(200, json={"reportDate": quarter})
        return httpx.Response(200, json=activity or reply(
            report=quarter, initiated=[position(10, 0)]))

    return httpx.Client(transport=httpx.MockTransport(handler))


def collect(tmp_path: Path, client: httpx.Client, *, now: datetime = NOW,
            funds=(A, B)) -> dict:
    return fetch.collect(funds=funds, now=now, client=client, key="SECRET",
                         state_path=tmp_path / "s.json", quota_path=tmp_path / "q.json",
                         api_options={"sleep": lambda s: None})


def test_a_filed_quarter_makes_a_card_with_its_date_and_filing_list(tmp_path):
    calls: list = []
    got = collect(tmp_path, source("2026-09-30", calls=calls))
    card = got["funds"][0]
    assert card["status"] == "filed" and card["as_of"] == "2026-09-30"
    assert card["url"].endswith("CIK=0001000001&type=13F-HR") and card["is_news"] is False
    assert f"/v1/institutions/{B.cik}/summary" in calls
    assert "SECRET" not in (tmp_path / "s.json").read_text(encoding="utf-8") + str(got)


def test_the_next_night_only_asks_which_quarter_each_fund_is_on(tmp_path):
    collect(tmp_path, source("2026-09-30"))
    calls: list = []
    collect(tmp_path, source("2026-09-30", calls=calls), now=NOW + timedelta(days=1))
    assert not [c for c in calls if c.endswith("/activity")]


def test_a_new_quarter_is_news_for_a_week(tmp_path):
    collect(tmp_path, source("2026-09-30"))
    later = datetime(2027, 2, 13, 14, 0, tzinfo=UTC)
    got = collect(tmp_path, source("2026-12-31", reply(
        "2026-12-31", "2026-09-30", initiated=[position(9, 0)])), now=later)
    assert got["funds"][0]["is_news"] is True
    after = collect(tmp_path, source("2026-12-31"), now=later + timedelta(days=8))
    assert after["funds"][0]["is_news"] is False


def test_a_fund_that_has_not_filed_is_said_so_and_shows_no_sales(tmp_path):
    calls: list = []
    got = collect(tmp_path, source("2025-09-30", calls=calls))
    assert [c["status"] for c in got["funds"]] == ["not_filed", "not_filed"]
    assert "sold" not in got["funds"][0]
    assert not [c for c in calls if c.endswith("/activity")]


def test_a_bad_reread_keeps_the_last_good_copy(tmp_path):
    collect(tmp_path, source("2026-09-30"))
    got = collect(tmp_path, source("2026-09-30", {"nonsense": True}), now=NOW + timedelta(days=8))
    assert got["funds"][0]["new"][0]["now"] == 10


def test_a_source_that_is_down_shows_what_was_read_before(tmp_path):
    collect(tmp_path, source("2026-09-30"))
    got = collect(tmp_path, source("2026-09-30", status=500), now=NOW + timedelta(days=1))
    assert got["funds"][0]["status"] == "filed"


def test_with_nothing_ever_read_there_is_nothing_to_write(tmp_path):
    with pytest.raises(SourceError):
        collect(tmp_path, source("2026-09-30", status=429))


def test_without_a_key_nothing_is_asked(tmp_path):
    with pytest.raises(SourceError, match="EQUIBLES_API_KEY"):
        fetch.collect(funds=[A], key="", state_path=tmp_path / "s.json")


def test_a_fund_that_files_again_after_being_seen_late_is_news(tmp_path):
    collect(tmp_path, source("2025-09-30"))  # not filed for the quarter that is due
    got = collect(tmp_path, source("2026-09-30"), now=NOW + timedelta(days=8))
    assert got["funds"][0]["status"] == "filed" and got["funds"][0]["is_news"] is True
