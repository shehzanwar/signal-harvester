"""Top traders: totals, settling, names, companies and the owner's pins. All made up."""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from harvester.config import ProfileConfig, load_profile
from harvester.disclosures import common, market, traders
from harvester.publish import PublishError, _check_export
from harvester.store.db import Database

NOW = datetime(2027, 3, 1, 14, tzinfo=UTC)
PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"


def line(asset: str = "Example Co - Common Stock", ticker: str | None = "EXM", *, action: str = "buy",
         amount: str = "$1,001 - $15,000", traded: str = "2027-02-10", kind: str | None = "ST",
         partial: bool = False, owner: str = "") -> dict[str, Any]:
    return {"asset": asset, "ticker": ticker, "kind": kind, "action": action, "partial": partial,
            "amount": amount, "traded": traded, "days": 10, "late": False, "owner": owner, "note": ""}


def house_filing(n: str, last: str, lines: list[dict[str, Any]], *, filed: str = "2027-02-20",
                 where: str = "TX01", member: str = "", status: str = "typed",
                 amended: bool = False) -> dict[str, Any]:
    return {"id": n, "year": 2027, "last": last, "state": where, "filed": filed, "url": f"https://h/{n}",
            "member": member or f"Pat {last}", "status": status, "lines": lines, "amended": amended}


def senate_filing(n: str, last: str, lines: list[dict[str, Any]], *, member: str = "",
                  state: str = "OH", public: str = "2027-02-20") -> dict[str, Any]:
    return {"id": n, "member": member or f"Sam {last}", "last": last, "role": "Senator", "party": "D",
            "state": state, "filed": public, "public": public, "url": f"https://s/{n}",
            "status": "typed", "amended": False, "lines": lines}


def state(*filings: dict[str, Any], horizon: str = "2026-09-01") -> dict[str, Any]:
    return {"filings": {f["id"]: f for f in filings}, "roster": {}, "horizon": horizon}


def config(**top: Any) -> ProfileConfig:
    cfg = load_profile(PROFILE)
    cfg.house_trades.enabled = cfg.senate_trades.enabled = True
    cfg.oge_trades.enabled = False
    for name, value in {"count": 10, "months": 6, "new_days": 14, "new_min": 50_000, **top}.items():
        setattr(cfg.top_traders, name, value)
    return cfg


def built(states: dict[str, Any], **top: Any) -> dict[str, Any]:
    return traders.build(config(**top), states, NOW, {}, None)


def test_the_floor_of_each_range() -> None:
    assert traders.floor_of("$1,001 - $15,000") == 1001
    assert traders.floor_of("Over $50,000,000") == 50_000_001
    assert traders.floor_of("") == 0
    assert traders.months_back(date(2027, 3, 31), 1) == date(2027, 2, 28)
    assert traders.months_back(date(2027, 3, 1), 6) == date(2026, 9, 1)


def test_buys_and_sells_add_up_and_bonds_do_not() -> None:
    got = built({"house": state(house_filing("1", "Alpha", [
        line(amount="$15,001 - $50,000"), line(action="sell", partial=True),
        line(action="exchange", amount="$100,001 - $250,000"), line(amount=""),
        line("US Treasury Bill", None, kind="GS", amount="$1,000,001 - $5,000,000"),
        line("A City Bond", None, kind="CS", amount="$500,001 - $1,000,000"),
    ]))})
    [who] = got["people"]
    assert (who["total"], who["trades"]) == (15_001 + 1001, 3)
    assert [(x["name"], x["why"]) for x in who["uncounted"]] == [
        ("US Treasury Bill", market.DEBT), ("A City Bond", market.DEBT)]
    assert who["largest"]["amount"] == "$15,001 - $50,000"
    assert len(who["companies"][0]["trades"]) == 4  # the exchange is shown, not counted


def test_order_is_by_the_least_it_could_be() -> None:
    many = [line(traded=f"2027-02-{d:02d}") for d in range(1, 11)]
    got = built({"house": state(
        house_filing("1", "Many", many),
        house_filing("2", "Big", [line(amount="$50,001 - $100,000")], where="TX02"),
    )})
    assert [(p["name"], p["total"], p["trades"]) for p in got["people"]] == [
        ("Pat Big", 50_001, 1), ("Pat Many", 10_010, 10)]


def test_an_amended_report_is_not_counted_twice() -> None:
    original = house_filing("1", "Alpha", [line(amount="$15,001 - $50,000")], filed="2027-02-01")
    amendment = house_filing("2", "Alpha", [line(amount="$50,001 - $100,000")], amended=True)
    assert built({"house": state(original, amendment)})["people"][0]["total"] == 50_001
    first = {**senate_filing("3", "Beta", [line()], public="2027-02-01"), "report_date": "02/01/2027"}
    again = {**senate_filing("4", "Beta", [line()]), "amended": True, "report_date": "02/01/2027"}
    assert built({"senate": state(first, again)})["people"][0]["trades"] == 1


def test_one_person_across_spellings_and_two_people_kept_apart() -> None:
    got = built({"house": state(
        house_filing("1", "Alpha", [line()], member="Charles J. Alpha"),
        house_filing("2", "Alpha Jr.", [line(traded="2027-02-11")], member="Chuck Alpha"),
        house_filing("3", "Alpha", [line()], where="CA02", member="Charles Alpha"),
    )})
    assert sorted(p["trades"] for p in got["people"]) == [1, 2]


def test_a_representative_who_became_a_senator_is_one_person() -> None:
    got = built({
        "house": state(house_filing("1", "Gamma", [line()], where="OH03", member="Sam Gamma")),
        "senate": state(senate_filing("2", "Gamma", [line(traded="2027-02-12")])),
    })
    [who] = got["people"]
    assert who["trades"] == 2
    assert who["ids"] == ["house:OH03:gamma", "senate:OH:gamma"]
    assert len(who["reports"]) == 2


def test_companies_group_by_ticker_or_name_and_options_stay_labelled() -> None:
    got = built({"house": state(house_filing("1", "Alpha", [
        line(), line("Example Co", None), line("Example Co - Class A Common Stock", "exm"),
        line(kind="OP", amount="$100,001 - $250,000"), line("Private Partners LLC", None, kind="OT"),
    ]))}, new_min=1000)
    who = got["people"][0]
    assert [(c["ticker"], len(c["trades"])) for c in who["companies"]] == [("EXM", 4)]
    assert [(x["name"], x["why"]) for x in who["uncounted"]] == [("Private Partners LLC", market.UNPLACED)]
    assert [n["option"] for n in who["new"]].count(True) == 1


def test_new_lines_add_up_one_reports_lots_and_need_the_minimum() -> None:
    lots = [line(amount="$15,001 - $50,000", traded=f"2027-02-{d:02d}", owner="SP") for d in (1, 2, 3, 4)]
    got = built({"house": state(
        house_filing("1", "Alpha", [*lots, line("Small Co", "SML")]),
        house_filing("2", "Beta", [line(amount="$100,001 - $250,000")], filed="2027-01-02", where="TX02"),
        house_filing("3", "Gamma", [], where="TX03", status="link"),
    )})
    by_name = {p["name"]: p["new"] for p in got["people"]}
    assert [(n["ticker"], n["total"], n["lots"], n["owner"]) for n in by_name["Pat Alpha"]] == [
        ("EXM", 60_004, 4, "SP")]
    assert by_name["Pat Beta"] == []  # filed too long ago to be new
    assert by_name["Pat Gamma"] == [{"public": "2027-02-20", "url": "https://h/3", "report": True}]


def test_several_members_in_the_same_company() -> None:
    filings = [house_filing(str(n), f"M{'abcd'[n]}", [line(), line("Total Market ETF", "TMF"),
                                                      line(kind="OP", ticker="OPT", asset="Opt Co")],
                            where=f"TX0{n}") for n in range(3)]
    filings.append(house_filing("9", "Old", [line(action="sell", traded="2026-12-01")], where="TX09"))
    got = built({"house": state(*filings)}, together_members=3)
    assert [(c["ticker"], c["action"], c["members"]) for c in got["together"]] == [("EXM", "buy", 3)]


def test_totals_start_where_both_houses_have_been_read() -> None:
    waiting = house_filing("2", "Beta", [], filed="2027-01-10", where="TX02", status="pending")
    read = house_filing("1", "Alpha", [line()])
    older = house_filing("3", "Gamma", [line()], filed="2027-01-05", where="TX03")
    got = built({"house": state(read, waiting, older), "senate": state(senate_filing("4", "Delta", [line()]))})
    assert (got["from"], got["since"], got["complete"]) == ("2027-01-11", "2026-09-01", False)
    assert sorted(p["name"] for p in got["people"]) == ["Pat Alpha", "Sam Delta"]
    full = built({"house": state(read)})
    assert (full["from"], full["complete"]) == ("2026-09-01", True)
    short = built({"house": state(read, horizon="2027-01-01")})
    assert (short["from"], short["complete"]) == ("2027-01-01", False)


def test_the_executive_branch_has_no_total_and_no_place_in_the_order() -> None:
    cabinet = {**senate_filing("1", "Official", [line(amount="$5,000,001 - $25,000,000")]),
               "role": "Secretary", "state": ""}
    got = built({"exec": state(cabinet), "house": state(house_filing("2", "Alpha", [line()]))})
    assert [(p["chamber"], p["total"]) for p in got["people"]] == [("house", 1001), ("exec", None)]


def test_pins_are_read_from_the_taps_and_the_file_stays_private(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = config()
    monkeypatch.setattr(cfg.output, "root", str(tmp_path / "out"))
    db = Database.from_config(cfg)
    db.init_schema()
    taps = [("a", "show_trader", "house:TX01:alpha"), ("b", "hide_trader", "house:TX02:beta"),
            ("c", "hide_trader", "house:TX01:alpha"), ("d", "undo", "c"),
            ("e", "show_trader", "exec:x"), ("f", "reset_trader", "exec:x")]
    with db._conn() as con:
        con.executemany(
            "INSERT INTO feedback (id, article_id, action, value, created_at, pulled_at) VALUES (?,?,?,?,?,?)",
            [(i, None, a, v, f"2027-02-0{n}", "2027-02-28T13:00:00Z")
             for n, (i, a, v) in enumerate(taps, 1)])
    house_state = tmp_path / "house.json"
    common.write_state(house_state, state(house_filing("1", "Alpha", [line()])))
    data = tmp_path / "data"
    data.mkdir()
    paths = {"house": house_state, "senate": tmp_path / "none", "exec": tmp_path / "none"}
    traders.write(cfg, data, now=NOW, paths=paths)
    found = json.loads((data / "traders.json").read_text(encoding="utf-8"))
    assert found["pins"] == {"house:TX01:alpha": "show", "house:TX02:beta": "hide"}
    assert found["pulled_at"] == "2027-02-28T13:00:00Z"
    assert found["sources"] == ["house"]
    with pytest.raises(PublishError, match="traders.json"):
        _check_export(data)


def test_nothing_is_written_when_no_source_is_on(tmp_path: Path) -> None:
    cfg = config()
    cfg.house_trades.enabled = cfg.senate_trades.enabled = False
    assert traders.write(cfg, tmp_path) is None
    assert not (tmp_path / "traders.json").exists()


def test_names_are_tidied_and_a_compound_surname_still_finds_its_party() -> None:
    assert traders.tidy_name("Neal Patrick MD, Facs Dunn") == "Neal Patrick Dunn"
    assert traders.tidy_name("Scott Scott Franklin") == "Scott Franklin"
    assert traders.tidy_name("Jerry Moran,") == "Jerry Moran"
    held = state(house_filing("1", "Delaney", [line()], where="MD06"))
    held["roster"] = {"MD06": ["McClain Delaney", "D"]}
    assert built({"house": held})["people"][0]["party"] == "D"


def test_an_amendment_of_old_trades_does_not_count_as_recent() -> None:
    restated = house_filing("1", "Alpha", [line(traded="2024-05-01", amount="$500,001 - $1,000,000"), line()],
                            amended=True)
    scan = house_filing("2", "Alpha", [], status="link")
    [who] = built({"house": state(restated, scan)}, new_min=1000)["people"]
    assert (who["total"], who["trades"], who["unread"]) == (1001, 1, 1)
    assert [n["total"] for n in who["new"] if not n.get("report")] == [1001]


@pytest.mark.parametrize(("kind", "ticker", "asset", "why"), [
    ("ST", "EXM", "Example Co", ""),
    ("Stock", None, "Example Co", ""),
    ("OP", "EXM", "Example Co", ""),
    (None, "EXM", "Example Fund Instl", ""),
    ("OT", None, "RSP ETF", ""),
    ("EF", None, "iShares National Muni Bond ETF", ""),
    ("GS", None, "A Treasury Bill", market.DEBT),
    ("AB", None, "Some Loans LLC", market.BACKED),
    ("ST", None, "Example Structured Note Strategy S&P 500 Linked Note", market.DEBT),
    (None, None, "HARRIS CNTY TX REV B/E 5.00 % Due Dec 1, 2030", market.DEBT),
    ("Non-Public Stock", None, "Example Hotel Corporation", market.PRIVATE),
    ("HN", None, "Example Ventures Fund II, LP", market.PRIVATE),
    ("OT", None, "1 Example Street", market.UNPLACED),
    ("Other", None, "Example Partners LLC", market.UNPLACED),
])
def test_only_what_is_bought_on_a_market_counts(kind: str | None, ticker: str | None, asset: str,
                                                 why: str) -> None:
    assert market.why_not({"kind": kind, "ticker": ticker, "asset": asset}) == why


def test_the_president_is_listed_by_his_larger_trades_only() -> None:
    boss = {**senate_filing("1", "Boss", [
        line(amount="$1,000,001 - $5,000,000"), line(amount="$15,001 - $50,000"),
        line("One Trade Co", "ONE", amount="$1,000,001 - $5,000,000"),
        line("Small Co", "SML"), line("Small City Bond", None, kind="CS"), line("Some Partners", None, kind=None),
    ], member="Pat Boss"), "role": traders.PRESIDENT, "state": "", "party": "R"}
    got = built({"exec": state(boss)}, president_min=1_001_000, president_new_lines=2)
    [who] = got["people"]
    assert who["president"] and (who["trades"], who["total"]) == (4, 2_000_002 + 15_001 + 1001)
    assert [(c["ticker"], len(c["trades"])) for c in who["companies"]] == [("EXM", 2)]
    assert who["smaller"] == 3  # the bond is one of them; the unplaced line stays in sight
    assert [(x["name"], x["why"]) for x in who["uncounted"]] == [("Some Partners", market.UNPLACED)]
    assert [(n["ticker"], n["total"], n["first"]) for n in who["new"]] == [("EXM", 1_015_002, "2027-02-10")]
    assert got["president_new_lines"] == 2
    undated = built({"exec": state({**boss, "undated": True})}, president_min=1_001_000)
    assert undated["people"][0]["new"] == []
