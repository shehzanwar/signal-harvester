"""Trades on opened stories: matching, the limits and the file. All made up."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from harvester.disclosures import cabinet, story_trades

NOW = datetime(2027, 3, 1, 14, tzinfo=UTC)
TRUMP = "Donald J. Trump"


def day(ago: int) -> str:
    return (NOW.date() - timedelta(days=ago)).isoformat()


def trade(amount: str = "$50,001 - $100,000", *, action: str = "buy", option: bool = False,
          ago: int = 10, note: str = "", days: int | None = 30, partial: bool = False,
          url: str = "") -> dict[str, Any]:
    return {"action": action, "partial": partial, "option": option, "amount": amount,
            "traded": day(ago + 20), "days": days, "public": day(ago), "note": note,
            "url": url or f"https://f/{ago}"}


def company(ticker: str | None, name: str, *trades: dict[str, Any]) -> dict[str, Any]:
    return {"ticker": ticker, "name": name, "total": 0, "trades": list(trades)}


def person(name: str, *companies: dict[str, Any], chamber: str = "house", president: bool = False,
           trades: int = 1) -> dict[str, Any]:
    return {"id": name, "ids": [name], "name": name, "chamber": chamber, "president": president,
            "trades": trades, "companies": list(companies)}


def traders(*people: dict[str, Any], count: int = 10, pins: dict[str, str] | None = None) -> dict[str, Any]:
    return {"people": list(people), "count": count, "pins": pins or {}, "president_min": 1_001_000,
            "exec_as_of": day(1)}


def stories(*found: tuple[str, str, list[str]]) -> list[dict[str, Any]]:
    return [{"id": i, "title": t, "entities": e} for i, t, e in found]


def run(people: dict[str, Any] | None, week: list[dict[str, Any]], insiders: dict[str, Any] | None = None,
        oge: dict[str, Any] | None = None) -> dict[str, Any]:
    return story_trades.build(people, insiders, oge, week, NOW)["stories"]


# ── matching ──────────────────────────────────────────────────────────────────

FALSE_MATCHES = [
    ("News Corporation", "NWSA", "49ers News: a signing before Sunday", ["49ers", "San Francisco"]),
    ("Cummins Inc.", "CMI", "Cummins takes five wickets in Perth", ["Pat Cummins", "Australia"]),
    ("Waters Corporation", "WAT", "Navy ships enter Romanian waters", ["Romania", "Black Sea"]),
    ("Williams Companies, Inc. (The)", "WMB", "Serena Williams returns to court", ["Serena Williams"]),
]


@pytest.mark.parametrize("name, ticker, title, entities", FALSE_MATCHES)
def test_a_name_in_the_headline_alone_is_not_a_match(name, ticker, title, entities) -> None:
    people = traders(person("Pat", company(ticker, name, trade())))
    assert run(people, stories(("a", title, entities))) == {}


def test_a_passing_mention_in_the_names_list_is_not_a_match() -> None:
    people = traders(person("Pat", company("GS", "Goldman Sachs Group Inc", trade())))
    week = stories(("a", "Why houses got dearer", ["Goldman Sachs"]),
                   ("b", "Goldman Sachs raises its forecast", ["Goldman Sachs"]))
    assert list(run(people, week)) == ["b"]


def test_the_company_may_be_called_by_another_of_its_names() -> None:
    people = traders(person("Pat", company("META", "Meta Platforms, Inc. - Class A Common Stock", trade()),
                            company("GOOG", "Alphabet Inc. - Class C", trade()),
                            company("GOOGL", "Alphabet Inc. - Class A", trade())))
    week = stories(("a", "Facebook's new rules", ["Meta Platforms"]),
                   ("b", "Google pays up", ["Alphabet"]))
    found = run(people, week)
    assert found["a"]["companies"] == ["Meta"]
    # Two share classes are one company, not two that fit a name.
    assert found["b"]["companies"] == ["Google"] and found["b"]["lines"][0]["count"] == 2


def test_only_legal_endings_are_dropped() -> None:
    assert story_trades.legal_free("The Walt Disney Company") == "Walt Disney"
    assert story_trades.legal_free("JPMorgan Chase & Co.") == "JPMorgan Chase"
    assert story_trades.legal_free("Eli Lilly and Company") == "Eli Lilly"
    for name in ("Northern Trust", "Banco de Chile", "Williams Companies", "Freedom Holding", "Sysco Holdings"):
        assert story_trades.legal_free(name) == name
    people = traders(person("Pat", company("ZZZ", "Acme Holdings Inc.", trade())))
    week = stories(("a", "Acme reports", ["Acme"]), ("b", "Acme Holdings reports", ["Acme Holdings"]))
    assert list(run(people, week)) == ["b"]


def test_an_everyday_word_needs_its_legal_ending() -> None:
    people = traders(person("Pat", company("TRON", "Tron Inc.", trade())))
    week = stories(("a", "Tron is back in cinemas", ["Tron"]), ("b", "Tron Inc. shares jump", ["Tron Inc"]))
    assert list(run(people, week)) == ["b"]


def test_a_name_that_fits_two_companies_shows_nothing() -> None:
    people = traders(person("Pat", company("AAA", "Acme Corporation", trade()),
                            company("BBB", "Acme Inc.", trade())))
    assert run(people, stories(("a", "Acme reports", ["Acme"]))) == {}


def test_funds_and_lines_without_a_ticker_never_match() -> None:
    people = traders(person("Pat", company("VIG", "Vanguard Dividend Appreciation Index Fund ETF", trade()),
                            company(None, "Acme Partners", trade())))
    week = stories(("a", "Vanguard Dividend Appreciation Index Fund ETF", ["Vanguard Dividend Appreciation Index Fund ETF"]),
                   ("b", "Acme Partners grows", ["Acme Partners"]))
    assert run(people, week) == {}


# ── the limits ────────────────────────────────────────────────────────────────

ACME = stories(("a", "Acme reports", ["Acme"]))


def acme(*trades: dict[str, Any]) -> dict[str, Any]:
    return company("ACM", "Acme Inc.", *trades)


def test_ninety_days_counts_by_the_day_it_became_public() -> None:
    assert run(traders(person("Pat", acme(trade(ago=90)))), ACME)
    assert run(traders(person("Pat", acme(trade(ago=91)))), ACME) == {}


def test_the_amount_is_the_bottoms_of_the_ranges_added_up() -> None:
    small = trade("$15,001 - $50,000")
    assert run(traders(person("Pat", acme(small, small, small))), ACME) == {}
    assert run(traders(person("Pat", acme(small, small, small, small))), ACME)
    assert run(traders(person("Pat", acme(trade("$15,001 - $50,000")))), ACME) == {}


def test_only_the_president_and_the_top_ten_count() -> None:
    others = [person(f"P{i}") for i in range(10)]
    eleventh = person("Late", acme(trade()))
    assert run(traders(*others, eleventh), ACME) == {}
    # Hiding one moves the next person up, as on the Markets page.
    assert run(traders(*others, eleventh, pins={"P0": "hide"}), ACME)
    assert run(traders(person("Pat", acme(trade())), pins={"Pat": "hide"}), ACME) == {}
    official = person("Sec", acme(trade()), chamber="exec")
    assert run(traders(official), ACME) == {}


def president(*trades: dict[str, Any]) -> dict[str, Any]:
    return person(TRUMP, acme(*trades), chamber="exec", president=True)


def oge(*found: tuple[str, str], total: int | None = None, ago: int = 10, **more: Any) -> dict[str, Any]:
    """The President's full list: (action, amount) pairs, one filing."""
    lines = [{"asset": "Acme Inc.", "ticker": "ACM", "kind": "Stock", "action": a, "partial": False,
              "amount": amount, "traded": day(ago + 20 + i), "days": 20, "late": False, "owner": "", "note": "",
              **more} for i, (a, amount) in enumerate(found)]
    return {"filings": [{"id": f"f{ago}", "member": TRUMP, "public": day(ago), "filed": day(ago),
                         "url": f"https://o/{ago}", "total": total or len(lines), "lines": lines}]}


BIG, SMALL, MID = "$5,000,001 - $25,000,000", "$1,001 - $15,000", "$100,001 - $250,000"


def test_the_president_needs_more_to_count() -> None:
    listed = president(trade("$500,001 - $1,000,000"))
    assert run(traders(listed), ACME, oge=oge(("buy", BIG))) == {}


def test_the_presidents_line_describes_all_his_trades_not_just_the_listed_lots() -> None:
    full = oge(("buy", BIG), ("buy", SMALL), ("sell", MID))
    later = oge(("buy", SMALL), ago=3)
    full["filings"] += later["filings"]
    old = oge(("sell", BIG), ago=91)
    full["filings"] += old["filings"]
    line = run(traders(president(trade(BIG))), ACME, oge=full)["a"]["lines"][0]
    assert (line["count"], line["side"], line["options"], line["amount"]) == (4, "both", "none", "")
    assert line["reported"] == [day(10), day(3)] and line["url"] == "https://o/3"
    assert line["largest"] == {"action": "buy", "option": False, "amount": BIG}


def test_the_presidents_options_note_and_unposted_lines() -> None:
    full = oge(("buy", BIG), ("buy", SMALL), kind="Stock Option", note=cabinet.TWO_READS)
    full["filings"] += oge(("sell", BIG), ago=5, days=None)["filings"]
    line = run(traders(president(trade(BIG))), ACME, oge=full)["a"]["lines"][0]
    assert (line["count"], line["side"], line["options"]) == (2, "buy", "all")
    assert line["note"] == cabinet.TWO_READS and line["largest"]["option"]


def test_the_president_is_left_out_when_the_full_list_cannot_be_read() -> None:
    listed = traders(president(trade(BIG)))
    assert run(listed, ACME) == {}
    assert run(listed, ACME, oge=oge(("buy", BIG), total=9)) == {}
    assert run(listed, ACME, oge={"filings": []}) == {}


def test_the_largest_of_two_alike_is_the_newest() -> None:
    a, b = trade(action="buy", ago=40), trade(action="sell", ago=5)
    line = run(traders(person("Pat", acme(a, b))), ACME)["a"]["lines"][0]
    assert line["largest"]["action"] == "sell"


def test_a_trade_whose_posting_day_is_unknown_is_left_out() -> None:
    listed = traders(president(trade(BIG, days=None)))
    assert run(listed, ACME, oge=oge(("buy", BIG))) == {}


# ── the lines ─────────────────────────────────────────────────────────────────

def test_one_trade_keeps_its_amount_dates_filing_and_note() -> None:
    found = run(traders(person("Pat", acme(trade(note="Cash from a merger", action="sell")))), ACME)
    assert found["a"] == {"companies": ["Acme"], "more": 0, "lines": [{
        "kind": "trader", "company": "Acme", "who": "Pat", "president": False, "count": 1, "side": "sell",
        "options": "none", "amount": "$50,001 - $100,000", "partial": False, "traded": [day(30), day(30)],
        "reported": [day(10), day(10)], "url": "https://f/10", "note": "Cash from a merger",
        "exec": False, "largest": None}]}


def test_buys_and_sales_and_options_are_said_and_never_netted() -> None:
    trades = [trade(action="buy", ago=40), trade(action="sell", option=True, ago=5),
              trade(action="exchange", ago=1)]
    line = run(traders(person("Pat", acme(*trades))), ACME)["a"]["lines"][0]
    assert (line["count"], line["side"], line["options"], line["amount"]) == (2, "both", "some", "")
    assert line["url"] == "https://f/5" and line["reported"] == [day(40), day(5)]
    line = run(traders(person("Pat", acme(trade(option=True), trade(option=True)))), ACME)["a"]["lines"][0]
    assert line["options"] == "all" and line["side"] == "buy"


def insider(ticker: str = "ACM", who: str = "Jane Doe", value: float = 2e6, *, kind: str = "buy",
            filed: str = "", **more: Any) -> dict[str, Any]:
    return {"type": kind, "ticker": ticker, "company": "Acme Inc.", "value": value, "who": who,
            "role": "CEO", "traded": filed or day(3), "filed": filed or day(2), "url": f"https://i/{who}", **more}


def filed(*lines: dict[str, Any]) -> dict[str, Any]:
    return {"as_of": day(2), "days": [{"date": day(2), "lines": list(lines)}]}


def test_three_lines_largest_first_and_the_rest_counted() -> None:
    lines = [insider(who=f"I{i}", value=i * 1e6) for i in range(1, 6)]
    found = run(None, ACME, filed(*lines))["a"]
    assert [x["line"]["who"] for x in found["lines"]] == ["I5", "I4", "I3"] and found["more"] == 2


def test_an_insiders_lines_are_one_and_the_advance_plan_wording_needs_all_of_them() -> None:
    a = insider(kind="sale", filed=day(9), plan_checked=True)
    b = insider(kind="sale", filed=day(2), plan_checked=True)
    line = run(None, ACME, filed(a, b))["a"]["lines"][0]
    assert line["kind"] == "insiders" and line["side"] == "sell" and line["plan_checked"]
    assert line["largest"] == {"action": "sell", "value": 2e6}
    assert line["reported"] == [day(9), day(2)]
    b["plan_checked"] = False
    assert not run(None, ACME, filed(a, b))["a"]["lines"][0]["plan_checked"]


def test_the_newest_group_line_is_kept_and_its_buyers_not_repeated() -> None:
    old = insider(kind="group", filed=day(9), names=["Jane Doe (CEO)"], since=day(12))
    new = insider(kind="group", filed=day(2), names=["Jane Doe (CEO)", "B (CFO)"], since=day(12))
    mine = insider(filed=day(9))
    found = run(None, ACME, filed(old, new, mine))["a"]
    assert [x["line"]["filed"] for x in found["lines"]] == [day(2)]


def test_the_heading_names_only_companies_with_a_line() -> None:
    lines = {t: [{"company": t, "size": size}] for t, size in (("A", 4), ("B", 3), ("C", 2), ("D", 1))}
    found = story_trades.block("ABCD", lines)
    assert found["companies"] == ["A", "B", "C"] and found["more"] == 1


# ── the file ──────────────────────────────────────────────────────────────────

def _export(data: Path, *, people: dict[str, Any] | None = None, insiders: dict[str, Any] | None = None) -> None:
    (data / "detail").mkdir(parents=True)
    card = {"id": "a", "title": "Acme reports", "fetched_at": f"{day(1)}T10:00:00+00:00"}
    (data / "index-7d.json").write_text(json.dumps({"items": [card]}), encoding="utf-8")
    (data / "detail" / f"{day(1)}.json").write_text(json.dumps({"a": {"entities": ["Acme"]}}), encoding="utf-8")
    for name, found in (("traders.json", people), ("insiders.json", insiders)):
        if found:
            (data / name).write_text(json.dumps(found), encoding="utf-8")


def test_the_file_is_written_from_whichever_inputs_are_there(tmp_path: Path) -> None:
    for name, inputs in (("t", {"people": traders(person("Pat", acme(trade())))}),
                         ("i", {"insiders": filed(insider())})):
        _export(tmp_path / name, **inputs)
        story_trades.write(tmp_path / name, now=NOW)
        written = json.loads((tmp_path / name / "story_trades.json").read_text(encoding="utf-8"))
        assert list(written["stories"]) == ["a"]


def test_missing_inputs_leave_no_file(tmp_path: Path) -> None:
    _export(tmp_path / "none")
    assert story_trades.write(tmp_path / "none", now=NOW) is None
    assert not (tmp_path / "none" / "story_trades.json").exists()

    data = tmp_path / "noweek"
    _export(data, insiders=filed(insider()))
    (data / "story_trades.json").write_text("stale", encoding="utf-8")
    (data / "index-7d.json").unlink()
    with pytest.raises(FileNotFoundError):
        story_trades.write(data, now=NOW)
    assert not (data / "story_trades.json").exists()
