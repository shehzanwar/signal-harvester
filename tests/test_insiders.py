"""Insider trades: field checks, the keyed client, grouping, corrections and the nightly read.

Nothing here talks to a source. Every person, company and filing is made up.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harvester.insiders import fetch, lines, names, rows
from harvester.keyed import Api, SourceError, Stop, read_state

NOW = datetime(2027, 1, 13, 14, 0, tzinfo=UTC)  # a Wednesday
DAY = "2027-01-12"
LIMITS = lines.Limits(buy=1_000_000, firm_buy=25e6, sale=50e6, firm_sale=500e6,
                      group_min=100_000)


def raw(**change) -> dict:
    """One row as the source sends it."""
    n = change.pop("n", 1)
    row = {
        "ticker": "EXMP", "companyName": "Example Corp.", "insiderName": "Doe Jane",
        "insiderCik": f"{n:010d}", "insiderTitle": "Chief Executive Officer",
        "isDirector": False, "isOfficer": True, "is10PctOwner": False,
        "accessionNumber": f"{n:010d}-27-000001", "securityTitle": "Common Stock",
        "transactionCode": "P", "is10b5Plan": False, "isDerivative": False,
        "sharesAmount": 100_000, "pricePerShare": 20.0, "sharesOwnedAfter": 500_000,
        "directIndirect": "D", "transactionDate": f"{DAY}T00:00:00Z",
        "filedAt": f"{DAY}T00:00:00Z", "valueQuality": None, "jointDuplicateOf": None,
        "documentUrl": f"https://www.sec.gov/Archives/edgar/data/{n}/x/form4.xml",
    }
    row.update(change)
    return row


def trade(**change) -> dict:
    row = raw(**change)
    return rows.trade(row, code=row["transactionCode"],
                      filed_on=date.fromisoformat(row["filedAt"][:10]))


def shown(trades: list[dict], day: str = DAY, limits: lines.Limits = LIMITS) -> list[dict]:
    return lines.day_lines(trades, day, limits)[0]


# --- every field is checked ---

def test_a_good_row_keeps_what_is_needed_and_links_the_filing_index():
    got = trade()
    assert got["who"] == "Doe Jane" and got["shares"] == 100_000 and got["price"] == 20.0
    assert got["url"] == ("https://www.sec.gov/Archives/edgar/data/1/000000000127000001/"
                          "0000000001-27-000001-index.htm")


@pytest.mark.parametrize("field,value", [
    ("ticker", ""), ("ticker", "N/A"), ("insiderName", "  "), ("insiderName", None),
    ("insiderCik", "12"), ("accessionNumber", "abc"), ("sharesAmount", 0),
    ("sharesAmount", "100"), ("sharesAmount", float("nan")), ("pricePerShare", None),
    ("pricePerShare", 5_000_000), ("isDirector", "no"), ("is10b5Plan", True),
    ("isDerivative", True), ("valueQuality", "PriceFarAboveClose"),
    ("securityTitle", "5.95% Preferred Stock"), ("securityTitle", "Senior Notes"),
    ("documentUrl", "https://example.com/x"), ("transactionDate", "2027-01-13"),
    ("filedAt", "2027-01-11"), ("directIndirect", "X"), ("sharesOwnedAfter", "many"),
])
def test_a_bad_field_leaves_the_row_out(field, value):
    with pytest.raises(rows.BadRow):
        rows.trade(raw(**{field: value}), code="P", filed_on=date.fromisoformat(DAY))


def test_a_row_of_the_other_direction_is_refused():
    with pytest.raises(rows.BadRow, match="transactionCode"):
        rows.trade(raw(transactionCode="S"), code="P", filed_on=date.fromisoformat(DAY))


# --- one trade counts once, lots add up ---

def test_related_filers_count_once_and_the_person_is_kept():
    firm = trade(n=1, insiderName="Sample Capital Partners, LP", isOfficer=False,
                 is10PctOwner=True, sharesAmount=2_000_000)
    person = trade(n=2, directIndirect="I", jointDuplicateOf=7, sharesAmount=2_000_000)
    got = shown([firm, person])
    assert len(got) == 1
    assert got[0]["who"] == "Doe Jane" and got[0]["value"] == 40e6
    assert got[0]["also"] == ["Sample Capital Partners, LP"]


def test_two_people_who_each_bought_the_same_amount_directly_are_two_trades():
    a = trade(n=1, sharesOwnedAfter=100_000)
    b = trade(n=2, insiderName="Roe Richard", sharesOwnedAfter=100_000)
    assert len(lines.drop_joint([a, b])) == 2


def test_lots_of_one_purchase_add_up_across_days():
    trades = [trade(sharesAmount=20_000, pricePerShare=20, sharesOwnedAfter=1),
              trade(sharesAmount=20_000, pricePerShare=22, sharesOwnedAfter=2),
              trade(sharesAmount=20_000, pricePerShare=21, sharesOwnedAfter=3,
                    transactionDate="2027-01-11")]
    (got,) = shown(trades)
    assert got["value"] == 1_260_000 and got["shares"] == 60_000 and got["price"] == 21
    assert got["since"] == "2027-01-11" and got["traded"] == DAY


def test_purchases_at_one_price_on_one_day_are_one_line():
    trades = [trade(n=n, insiderName=f"Person {n}", sharesAmount=20_000,
                    sharesOwnedAfter=n) for n in (1, 2, 3)]
    (got,) = shown(trades)
    assert got["people"] == 3 and got["value"] == 1_200_000


# --- a firm is never shown as an executive ---

def test_an_investment_firm_is_labelled_as_one_even_with_a_board_seat():
    firm = trade(insiderName="Sample Holdings LLC", isDirector=True, isOfficer=False,
                 is10PctOwner=True, sharesAmount=2_000_000)
    (got,) = shown([firm])
    assert got["kind"] == "firm" and got["role"] == "Firm with a board seat"


def test_a_holder_over_ten_percent_needs_the_larger_size_and_says_so():
    small = trade(isOfficer=False, is10PctOwner=True, sharesAmount=500_000)  # $10M
    assert shown([small]) == []
    big = trade(isOfficer=False, is10PctOwner=True, sharesAmount=2_000_000)
    assert shown([big])[0]["role"] == "Holder of over 10%"


def test_an_unhelpful_title_becomes_officer():
    assert trade_role(insiderTitle="See Remarks") == "Officer"
    assert trade_role(insiderTitle="President") == "President"


def trade_role(**change) -> str:
    return lines.role(trade(**change))


# --- groups ---

def buyer(n: int, day: str = DAY, price: float = 20.0, **change) -> dict:
    change.setdefault("insiderName", f"Person {n}")
    return trade(n=n, pricePerShare=price, sharesAmount=10_000, sharesOwnedAfter=n,
                 transactionDate=day, filedAt=day, **change)


def test_three_insiders_within_thirty_days_make_a_group():
    trades = [buyer(1, "2026-12-20", 18), buyer(2, "2027-01-05", 19), buyer(3, price=21)]
    (got,) = shown(trades)
    assert got["type"] == "group" and got["people"] == 3 and got["since"] == "2026-12-20"


def test_a_company_programme_is_one_buyer():
    trades = [buyer(1), buyer(2), buyer(3)]  # same price, same day
    assert [x["type"] for x in shown(trades)] == []


def test_old_small_and_outside_buyers_do_not_count():
    old = [buyer(1, "2026-12-01", 18), buyer(2, "2027-01-05", 19), buyer(3, price=21)]
    assert shown(old) == []
    outside = [buyer(1, "2027-01-05", 18), buyer(2, "2027-01-06", 19),
               buyer(3, price=21, insiderName="Sample Fund LP")]
    assert shown(outside) == []


def test_one_person_buying_three_times_is_not_a_group():
    trades = [buyer(1, "2027-01-05", 18), buyer(1, "2027-01-06", 19), buyer(1, price=21)]
    assert shown(trades) == []


def test_at_most_eight_lines_a_day_and_the_total_is_kept():
    trades = [trade(n=n, ticker=f"EX{n}", sharesAmount=100_000 + n, sharesOwnedAfter=n)
              for n in range(1, 12)]
    found, total = lines.day_lines(trades, DAY, LIMITS)
    assert len(found) == 8 and total == 11
    assert found[0]["value"] > found[-1]["value"]


# --- corrections ---

def test_a_later_filing_that_is_a_correction_replaces_the_earlier_rows():
    first = buyer(1, "2027-01-11")
    fixed = trade(n=1, accessionNumber="0000000001-27-000009", sharesAmount=9_000,
                  transactionDate="2027-01-11", filedAt=DAY)
    assert lines.amended_candidates([first, fixed]) == ["0000000001-27-000009"]
    kept = lines.drop_amended([first, fixed], {"0000000001-27-000009"})
    assert [r["shares"] for r in kept] == [9_000]
    assert len(lines.drop_amended([first, fixed], set())) == 2  # a second report, not a fix


def test_the_same_lot_filed_twice_counts_once():
    a = trade()
    b = trade(accessionNumber="0000000001-27-000002")
    assert len(lines.drop_refiled([a, b])) == 1


# --- the keyed client ---

def api(handler, *, state: dict | None = None, cap: int = 5, waits: list | None = None) -> Api:
    return Api(name="Test", base="https://api.example", headers={"X-Api-Key": "SECRET"},
               daily_cap=cap, state={} if state is None else state,
               client=httpx.Client(transport=httpx.MockTransport(handler)),
               now=lambda: NOW, sleep=(waits if waits is not None else []).append)


def test_the_days_cap_stops_requests_and_resets_next_day():
    state: dict = {}
    one = api(lambda r: httpx.Response(200, json=[]), state=state, cap=2)
    one.get("/a")
    one.get("/a")
    with pytest.raises(Stop, match="today's 2 requests"):
        one.get("/a")
    state["usage"]["day"] = "2027-01-12"
    assert one.used == 0


def test_a_short_429_is_waited_out_once():
    replies = [httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200, json=[1])]
    waits: list = []
    assert api(lambda r: replies.pop(0), waits=waits).get("/a") == [1]
    assert 7 in waits


def test_a_long_429_closes_the_source_until_then():
    state: dict = {}
    client = api(lambda r: httpx.Response(429, headers={"retry-after": "7200"}), state=state)
    with pytest.raises(Stop):
        client.get("/a")
    with pytest.raises(Stop, match="closed until"):
        client.get("/a")
    assert client.used == 1


def test_errors_never_carry_the_key():
    def down(request):
        raise httpx.ConnectError("no route", request=request)

    for handler in (down, lambda r: httpx.Response(403), lambda r: httpx.Response(500),
                    lambda r: httpx.Response(200, text="<html>")):
        with pytest.raises(SourceError) as caught:
            api(handler, cap=20).get("/a")
        assert "SECRET" not in str(caught.value)


# --- the nightly read ---

def source(by_day: dict[str, list], *, plans: dict[str, bool] | None = None,
           calls: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, request.url.params
        if calls is not None:
            calls.append(path)
        if path == "/v1/transactions":
            found = [r for r in by_day.get(q["filed_from"], [])
                     if r["transactionCode"] == q["code"]]
            return httpx.Response(200, json=found if q["page"] == "1" else [])
        if path.startswith("/v1/filings/"):
            return httpx.Response(200, json={"amendmentType": "Amendment"})
        ticker = path.split("/")[3]
        return httpx.Response(200, json={"data": [
            {"transactionCode": "Sale", "insiderName": "DOE JANE", "transactionDate": DAY,
             "isRule10b5One": (plans or {}).get(ticker, False)}]})

    return httpx.Client(transport=httpx.MockTransport(handler))


def collect(tmp_path: Path, client: httpx.Client, *, now: datetime = NOW) -> dict:
    return fetch.collect(limits=LIMITS, now=now, client=client, state_path=tmp_path / "s.json",
                         quota_path=tmp_path / "q.json", api_options={"sleep": lambda s: None},
                         keys={"FORM4API_KEY": "SECRET1", "EQUIBLES_API_KEY": "SECRET2"})


def test_a_night_reads_the_window_and_shows_the_newest_day_first(tmp_path):
    got = collect(tmp_path, source({DAY: [raw()]}))
    assert got["as_of"] == DAY and got["source"] == "Form4API"
    assert [x["who"] for x in got["days"][0]["lines"]] == ["Jane Doe"]
    assert len(got["days"]) == fetch.SHOWN_DAYS
    saved = (tmp_path / "s.json").read_text(encoding="utf-8")
    assert "SECRET" not in saved and "SECRET" not in str(got)


def test_a_planned_sale_the_source_missed_is_taken_out(tmp_path):
    sale = raw(transactionCode="S", sharesAmount=3_000_000)  # $60M
    other = raw(transactionCode="S", ticker="OTHR", n=2, sharesAmount=3_000_000,
                sharesOwnedAfter=9, insiderName="Roe Richard")
    got = collect(tmp_path, source({DAY: [sale, other]}, plans={"EXMP": True}))
    found = got["days"][0]["lines"]
    assert [x["ticker"] for x in found] == ["OTHR"]
    assert found[0]["plan_checked"] is False  # Equibles names someone else, so it can't say


def test_only_a_sale_equibles_confirms_may_be_called_unplanned(tmp_path):
    sale = raw(transactionCode="S", sharesAmount=3_000_000)  # $60M
    got = collect(tmp_path, source({DAY: [sale]}))
    assert got["days"][0]["lines"][0]["plan_checked"] is True


def test_a_day_that_fails_keeps_its_last_good_copy(tmp_path):
    collect(tmp_path, source({DAY: [raw()]}))
    broken = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    got = collect(tmp_path, broken, now=NOW + timedelta(hours=1))
    assert [x["who"] for x in got["days"][0]["lines"]] == ["Jane Doe"]


def test_a_reply_full_of_bad_rows_does_not_replace_a_good_day(tmp_path):
    collect(tmp_path, source({DAY: [raw()]}))
    bad = [raw(isDirector=None, n=n) for n in range(1, 8)]
    got = collect(tmp_path, source({DAY: bad}))
    assert [x["who"] for x in got["days"][0]["lines"]] == ["Jane Doe"]


def test_the_first_night_stays_inside_the_cap_and_later_nights_are_cheaper(tmp_path):
    calls: list = []
    collect(tmp_path, source({}, calls=calls))
    assert len(calls) <= fetch.F4_CAP
    calls.clear()
    collect(tmp_path, source({}, calls=calls), now=NOW + timedelta(days=1))
    # Five fresh days both ways, three older purchase days, plus the newly filed day.
    assert len(calls) <= 2 * fetch.REFRESH_DAYS + fetch.ROTATE_DAYS + 2


def test_with_nothing_ever_read_there_is_nothing_to_write(tmp_path):
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(SourceError):
        collect(tmp_path, down)
    assert "usage" in read_state(tmp_path / "s.json")


def test_without_a_key_nothing_is_asked(tmp_path):
    with pytest.raises(SourceError, match="FORM4API_KEY"):
        fetch.collect(keys={}, state_path=tmp_path / "s.json")


def test_a_sale_and_a_purchase_by_one_person_at_one_price_are_both_left_out():
    # Shares moved to their own trust: more on one side than the other, plus a real
    # purchase at another price, which stays.
    moved = [trade(sharesAmount=100_000), trade(transactionCode="S", sharesAmount=4_000_000),
             trade(sharesAmount=200_000, pricePerShare=21.0, sharesOwnedAfter=9)]
    got = shown(moved)
    assert [(x["type"], x["value"]) for x in got] == [("buy", 4_200_000)]


def test_a_transfer_does_not_count_towards_a_group():
    bought = [buyer(1, price=18), buyer(2, price=19), buyer(3, price=21)]
    assert [x["type"] for x in shown(bought)] == ["group"]
    assert shown([*bought, buyer(3, price=21, transactionCode="S")]) == []


def test_another_persons_sale_at_the_same_price_takes_nothing_out():
    got = shown([trade(sharesAmount=100_000),
                 trade(n=2, insiderName="Roe Richard", transactionCode="S",
                       sharesAmount=4_000_000, sharesOwnedAfter=9)])
    assert [x["type"] for x in got] == ["buy", "sale"]


@pytest.mark.parametrize("filed, written", [
    ("DUNLAP MICHAEL S", "Michael S. Dunlap"),
    ("Buckley Peter J.", "Peter J. Buckley"),
    ("Troim Tor Olav", "Tor Olav Troim"),
    ("MCDONALD JOHN A JR", "John A. McDonald Jr."),
    ("Smith, Jane, III", "Jane Smith III"),
    ("VAN DER BERG JAN", "Jan Van Der Berg"),
    ("O'BRIEN SEAN", "Sean O'Brien"),
    ("Smith J Robert", "Smith J. Robert"),  # could read either way: the SEC's order
    ("John A Smith", "John A. Smith"),
    ("Sousa Mauad Bruno", "Sousa Mauad Bruno"),  # two surnames, or so it may be
    ("Hess Michael Bernard", "Michael Bernard Hess"),
])
def test_a_persons_name_is_turned_round_only_when_the_order_is_clear(filed, written):
    assert names.person(filed) == written


def test_an_unrecognised_large_holder_keeps_the_order_unless_it_ends_in_an_initial():
    assert names.person("Abu Dhabi Authority", sure=False) == "Abu Dhabi Authority"
    assert names.person("DOE JANE Q", sure=False) == "Jane Q. Doe"


@pytest.mark.parametrize("filed, written", [
    ("NELNET, INC.", "Nelnet, Inc."),
    ("CRH PUBLIC LTD CO", "CRH Public Ltd Co"),
    ("BANK OF AMERICA CORP", "Bank of America Corp"),
    ("MACY'S, INC.", "Macy's, Inc."),
    ("EXECUTIVE CHAIR & CEO", "Executive Chair & CEO"),
    ("KNOT Offshore Partners LP", "KNOT Offshore Partners LP"),
    ("McDonald's Corp", "McDonald's Corp"),
    ("REPUBLIC BANCORP INC /KY/", "Republic Bancorp Inc"),
    ("CO-INVEST XV-3, L.P.", "Co-Invest XV-3, L.P."),
])
def test_capitals_are_tidied_only_where_there_are_no_small_letters(filed, written):
    assert names.capitals(filed) == written
