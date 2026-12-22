"""Senate and executive-branch trades: the fetcher, both readers, amendments, switches.

Nothing here talks to either site. Pages and PDFs are made up to the layout of the real
ones, and the officials' names are invented.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest

from harvester import private_site
from harvester.config import ProfileConfig, load_profile
from harvester.disclosures import common, oge, senate, web
from harvester.publish import PublishError, publish_data
from tests.test_house_trades import TOOL, make_pdf, needs_tool

_REPO = Path(__file__).parent.parent
NOW = datetime(2027, 1, 12, 14, 0, tzinfo=UTC)
UID = "0000aaaa-1111-2222-3333-444455556666"


@pytest.fixture
def cfg() -> ProfileConfig:
    conf = load_profile(_REPO / "configs" / "profiles" / "daily-briefing.yaml")
    conf.senate_trades.enabled = True
    conf.oge_trades.enabled = True
    conf.oge_trades.pdftotext = TOOL
    return conf


class Site:
    """Answers by (method, path); remembers what was asked."""

    def __init__(self, pages: dict[tuple[str, str], Any]) -> None:
        self.pages, self.asked = pages, []
        self.cookies = {"csrftoken": "t0k"}

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        path = urlsplit(url).path
        self.asked.append((method, urlsplit(url).hostname, path))
        got = self.pages.get((method, path), (404, b""))
        status, body = got if isinstance(got, tuple) else (200, got)
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        final = url
        if isinstance(body, str):
            body = body.encode()
        return SimpleNamespace(status_code=status, content=body, url=final)


def quick(site: Site) -> web.Web:
    return web.Web(site, sleep=lambda _: None)


# ── the fetcher ───────────────────────────────────────────────────────────────

def test_requests_to_one_site_are_two_seconds_apart() -> None:
    now, waits = [0.0], []

    def sleep(s: float) -> None:
        waits.append(s)
        now[0] += s

    w = web.Web(Site({("GET", "/a"): b"x"}), clock=lambda: now[0], sleep=sleep)
    w.get("https://one.example/a")
    w.get("https://two.example/a")
    assert waits == []
    w.get("https://one.example/a")
    assert waits == [2.0]


@pytest.mark.parametrize("status", [403, 429])
def test_a_refusal_closes_that_site_for_the_run(status: int) -> None:
    site = Site({("GET", "/a"): (status, b""), ("GET", "/b"): b"ok"})
    w = quick(site)
    with pytest.raises(web.Refused):
        w.get("https://one.example/a")
    with pytest.raises(web.Refused):
        w.get("https://one.example/b")
    assert len(site.asked) == 1
    assert w.get("https://two.example/b").text == "ok"


def test_a_page_where_data_was_expected_is_a_refusal() -> None:
    with pytest.raises(web.Refused):
        web.Reply(200, b"<html>Access Denied</html>", "https://x").json()


# ── the Senate ────────────────────────────────────────────────────────────────

HEADINGS = "".join(f"<th>{h}</th>" for h in senate._HEADINGS)


def row(n: int, *, kind: str = "Purchase", asset: str = "Example Corp", ticker: str = "EXMP",
        amount: str = "$1,001 - $15,000", traded: str = "01/04/2027", owner: str = "Joint",
        extra: str = "") -> str:
    ticker_cell = f'<a href="/q">{ticker}</a>' if ticker != "--" else "\n  --\n"
    cells = [str(n), traded, owner, ticker_cell, f"\n {asset}\n {extra}", "Stock", kind, amount, "--"]
    return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"


def page(*rows: str, total: int | None = None) -> str:
    return (f"<h4>({len(rows) if total is None else total} transactions total)</h4>"
            f"<table><thead><tr>{HEADINGS}</tr></thead><tbody>{''.join(rows)}</tbody></table>")


FILED = date(2027, 1, 11)


def test_an_electronic_report_is_read_row_by_row() -> None:
    lines = senate.parse_report(page(
        row(2, extra='<div class="text-muted"><em>Rate/Coupon:</em> 5.0%<br> <em>Matures:</em> 2035</div>',
            ticker="--", kind="Sale (Partial)", owner="Self"),
        row(1)), FILED)
    assert lines is not None
    assert lines[0] == {
        "asset": "Example Corp", "ticker": None, "kind": "ST", "action": "sell", "partial": True,
        "amount": "$1,001 - $15,000", "traded": "2027-01-04", "days": 7, "late": False,
        "owner": "", "note": "Rate/Coupon: 5.0% | Matures: 2035",
    }
    assert lines[1]["ticker"] == "EXMP" and lines[1]["owner"] == "Joint"


@pytest.mark.parametrize("bad", [
    page(row(1), row(2, kind="Gift")),
    page(row(1, amount="about a lot")),
    page(row(1, traded="soon")),
    page(row(1), total=2),
    "<p>nothing here</p>",
])
def test_one_unclear_or_missing_row_means_no_lines_at_all(bad: str) -> None:
    assert senate.parse_report(bad, FILED) is None


def listed(uid: str = UID, *, kind: str = "ptr", title: str = "Periodic Transaction Report for 01/11/2027",
           first: str = "Pat Q", last: str = "Example, Jr.", office: str = "Example, Pat (Senator)",
           filed: str = "01/11/2027") -> list[str]:
    return [first, last, office, f'<a href="/search/view/{kind}/{uid}/" target="_blank">{title}</a>', filed]


def test_the_list_row_says_who_when_and_whether_it_amends() -> None:
    got = senate.entry(listed(title="Periodic Transaction Report for 12/08/2026 (Amendment 2)"))
    assert got is not None
    assert (got["member"], got["role"], got["filed"]) == ("Pat Example", "Senator", "2027-01-11")
    assert got["amended"] and got["seq"] == 2 and got["report_date"] == "12/08/2026"
    assert got["url"] == f"https://efdsearch.senate.gov/search/view/ptr/{UID}/"


def test_a_senator_is_named_and_matched_by_the_name_they_go_by() -> None:
    got = senate.entry(listed(first="Patrick E", last="Example", office="Example, Pat (Senator)"))
    assert got is not None
    assert got["member"] == "Pat Example"
    assert senate.party_state(senate.parse_roster(ROSTER), got["first"], got["last"]) == ("R", "TX")
    junior = senate.entry(listed(last="Example, Jr.", office="Example, A. Pat Jr. (Senator)"))
    paper = senate.entry(listed(first="PAT", last="EXAMPLE", office="Senator", kind="paper"))
    assert junior is not None and junior["member"] == "A. Pat Example"
    assert paper is not None and paper["member"] == "Pat Example"


ROSTER = b"""<contact_information>
<member><last_name>Example</last_name><first_name>Pat</first_name><party>R</party><state>TX</state></member>
<member><last_name>Example</last_name><first_name>Sam</first_name><party>D</party><state>OH</state></member>
<member><last_name>Sample</last_name><first_name>Lee</first_name><party>I</party><state>VT</state></member>
</contact_information>"""


def test_party_and_state_only_when_one_senator_fits() -> None:
    roster = senate.parse_roster(ROSTER)
    assert senate.party_state(roster, "Pat Q", "Example, Jr.") == ("R", "TX")
    assert senate.party_state(roster, "A. Patrick", "Example") == ("R", "TX")
    assert senate.party_state(roster, "Kim", "Sample") == ("", "")
    assert senate.party_state(roster, "Pat", "Nobody") == ("", "")


def senate_site(report: str, rows: list[list[str]] | None = None) -> Site:
    rows = rows or [listed()]
    pages: dict[tuple[str, str], Any] = {
        ("GET", "/search/home/"): '<input name="csrfmiddlewaretoken" value="abc">',
        ("POST", "/search/home/"): "<p>Find Reports</p>",
        ("POST", "/search/report/data/"): {"data": rows, "recordsFiltered": len(rows)},
        ("GET", "/general/contact_information/senators_cfm.xml"): ROSTER,
        ("GET", f"/search/view/ptr/{UID}/"): report,
    }
    site = Site(pages)

    def request(method: str, url: str, **kwargs: Any) -> Any:
        got = Site.request(site, method, url, **kwargs)
        if method == "POST" and url.endswith("/search/home/"):
            got.url = "https://efdsearch.senate.gov/search/"
        return got

    site.request = request  # type: ignore[method-assign]
    return site


def test_a_night_reads_new_reports_once(cfg: ProfileConfig, tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    site = senate_site(page(row(1)), [listed(), listed("ffff0000-0000-0000-0000-000000000000",
                                                       kind="paper", filed="01/08/2027")])
    found = senate.collect(cfg, now=NOW, web=quick(site), state_path=state)
    assert [(f["typed"], f["total"]) for f in found["filings"]] == [(True, 1), (False, 0)]
    assert (found["filings"][0]["party"], found["filings"][0]["state"]) == ("R", "TX")
    # A paper report is linked and never opened.
    assert not [a for a in site.asked if "/paper/" in a[2]]
    site.asked.clear()
    senate.collect(cfg, now=NOW, web=quick(site), state_path=state)
    assert not [a for a in site.asked if "/view/" in a[2]]


def test_a_refused_report_stops_the_night_and_keeps_the_last_reading(cfg: ProfileConfig,
                                                                     tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    senate.collect(cfg, now=NOW, web=quick(senate_site(page(row(1)))), state_path=state)
    other = "eeee0000-0000-0000-0000-000000000000"
    site = senate_site(page(row(1)), [listed(other, filed="01/12/2027"), listed()])
    site.pages[("GET", f"/search/view/ptr/{other}/")] = (429, b"")
    found = senate.collect(cfg, now=NOW, web=quick(site), state_path=state)
    assert [f["typed"] for f in found["filings"]] == [False, True]
    assert site.asked[-1][2] == f"/search/view/ptr/{other}/"  # nothing after the refusal


def test_nothing_accepted_means_nothing_read(cfg: ProfileConfig, tmp_path: Path) -> None:
    site = Site({("GET", "/search/home/"): "<h1>Access Denied</h1>"})
    with pytest.raises(web.Refused):
        senate.collect(cfg, now=NOW, web=quick(site), state_path=tmp_path / "s.json")
    assert len(site.asked) == 1


# ── amendments ────────────────────────────────────────────────────────────────

def filing(uid: str, public: str, lines: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    return {"id": uid, "member": "Pat Example", "public": public, "filed": public, "url": "u",
            "status": "typed", "amended": False, "lines": lines, "report_date": "", **more}


def line(asset: str, traded: str, *, action: str = "buy", days: int = 10) -> dict[str, Any]:
    return {"asset": asset, "traded": traded, "action": action, "amount": "$1", "owner": "",
            "days": days, "late": False}


def test_an_amendment_replaces_the_report_it_restates_and_no_other() -> None:
    day = "01/05/2027"
    buys = filing("b", "2027-01-05", [line("A", "2027-01-02", days=3), line("B", "2027-01-02", days=3)],
                  report_date=day)
    sales = filing("s", "2027-01-05", [line("C", "2027-01-02", action="sell")], report_date=day)
    fixed = filing("x", "2027-03-01", [line("A2", "2027-01-02", days=58), line("B", "2027-01-02", days=58),
                                       line("D", "2027-01-03", days=57)],
                   amended=True, report_date=day)
    got = common.settle([buys, sales, fixed])
    assert [f["id"] for f in got] == ["x", "s"]
    # Carried lines keep the day they first became public; the new one has its own.
    assert [x["days"] for x in got[0]["lines"]] == [3, 3, 57]


def test_an_amendment_without_its_original_claims_no_delay() -> None:
    old = filing("o", "2027-01-05", [line("A", "2026-03-02")], report_date="01/05/2027")
    fixed = filing("x", "2027-01-06", [line("A", "2026-03-02", days=300)], amended=True,
                   report_date="03/10/2026")
    got = common.settle([old, fixed])
    assert [f["id"] for f in got] == ["x", "o"]
    assert got[0]["lines"][0]["days"] is None and got[0]["lines"][0]["late"] is False


def test_long_filings_are_cut_but_still_counted() -> None:
    state = {"filings": {"a": filing("a", "2027-01-05", [line("A", "2027-01-02")] * 250)}}
    shown = common.build(state, NOW, "x")["filings"][0]
    assert (len(shown["lines"]), shown["total"]) == (200, 250)


# ── OGE ───────────────────────────────────────────────────────────────────────

PDF_URL = "https://extapps2.oge.gov/201/Presiden.nsf/PAS+Index/ABC123/$FILE/Pat-Example-278T.pdf"


def listed_278(added: str = "2027-01-06", *, url: str = PDF_URL, tail: str = "",
               amended: str = "") -> dict[str, str]:
    return {"type": f"<a href='{url}'>278 Transaction</a>{tail}", "name": "Example, Pat Q",
            "title": "Secretary", "agency": "Department of Testing", "level": "Level I",
            "docDate": f"{added}T10:00:00", "amended": amended}


def test_only_reports_with_a_public_pdf_are_listed() -> None:
    got = oge.entry(listed_278(), date(2027, 1, 6))
    assert got is not None
    assert (got["member"], got["role"]) == ("Pat Q Example", "Secretary, Department of Testing")
    assert got["url"] == PDF_URL
    request = listed_278(url="https://extapps2.oge.gov/201/Presiden.nsf/201%20Request?OpenForm")
    assert oge.entry(request, date(2027, 1, 6)) is None
    assert oge.entry(listed_278(url="https://elsewhere.example/x.pdf"), date(2027, 1, 6)) is None
    amended = oge.entry(listed_278(amended="2027-01-05T00:00:00"), date(2027, 1, 6))
    assert amended is not None and amended["amended"]


def report_278(rows: int = 2, *, signature: bool = True, numbers: list[str] | None = None,
               kind: str = "Sale") -> bytes:
    items: list[tuple[float, float, str]] = []

    def say(top: float, x: float, text: str) -> None:
        items.append((x, top, text))

    say(40, 40, "Periodic Transaction Report")
    if signature:
        say(60, 40, "[electronically signed on 12/20/2026 by")
        say(70, 40, "Example in Integrity.gov]")
    for x, word in [(30, "#"), (70, "DESCRIPTION"), (300, "TYPE"), (350, "DATE"),
                    (400, "NOTIFICATION"), (490, "AMOUNT")]:
        items.append((x, 100, word))
    say(110, 400, "RECEIVED OVER")
    for i, number in enumerate(numbers or [str(n + 1) for n in range(rows)]):
        top = 130 + 30 * i
        items.append((30, top, number))
        say(top, 70, "Example Widgets (EXW)")
        say(top, 200, "See Endnote")
        items += [(300, top, kind), (350, top, "12/01/2026"), (400, top, "No")]
        if i == 0:
            items += [(490, top, "$15,001"), (527, top, "-"), (490, top + 10, "$50,000")]
    say(400, 30, "Endnotes")
    return make_pdf(items)


@needs_tool
def test_a_typed_278t_is_read_line_by_line() -> None:
    assert TOOL
    found = oge.read_pages(oge.pdf.words(TOOL, report_278()))
    assert found
    signed, rows = found
    lines = oge.lines_from(rows, signed, date(2027, 1, 6))
    assert signed == date(2026, 12, 20) and lines is not None
    assert lines[0] == {
        "asset": "Example Widgets", "ticker": "EXW", "kind": None, "action": "sell",
        "partial": False, "amount": "$15,001 - $50,000", "traded": "2026-12-01", "days": 36,
        "late": False, "owner": "", "note": "",
    }
    assert lines[1]["amount"] == ""  # left empty in the filing, so left empty here


@needs_tool
@pytest.mark.parametrize("bad", [
    {"signature": False},        # a scan with recognised text has no Integrity signature
    {"numbers": ["1", "3"]},     # a row is missing
])
def test_a_278t_that_is_not_whole_and_typed_gives_nothing(bad: dict[str, Any]) -> None:
    assert TOOL
    assert oge.read_pages(oge.pdf.words(TOOL, report_278(**bad))) is None


@needs_tool
def test_an_unknown_transaction_type_gives_nothing() -> None:
    assert TOOL
    found = oge.read_pages(oge.pdf.words(TOOL, report_278(kind="Gift")))
    assert found and oge.lines_from(found[1], found[0], date(2027, 1, 6)) is None


def oge_site(rows: list[dict[str, str]], pdf_bytes: Any) -> Site:
    return Site({
        ("GET", urlsplit(oge.API).path): {"data": rows},
        ("GET", "/201/Presiden.nsf/PAS+Index/ABC123/$FILE/Pat-Example-278T.pdf"): pdf_bytes,
    })


@needs_tool
def test_an_oge_night_reads_within_the_window(cfg: ProfileConfig, tmp_path: Path) -> None:
    site = oge_site([listed_278(), listed_278("2026-01-01")], report_278())
    found = oge.collect(cfg, now=NOW, web=quick(site), state_path=tmp_path / "s.json")
    (got,) = found["filings"]
    assert (got["filed"], got["public"], got["total"]) == ("2026-12-20", "2027-01-06", 2)


@needs_tool
def test_a_warning_page_instead_of_a_pdf_stops_oge(cfg: ProfileConfig, tmp_path: Path) -> None:
    site = oge_site([listed_278()], "<html>Please slow down</html>")
    with_state = tmp_path / "s.json"
    found = oge.collect(cfg, now=NOW, web=quick(site), state_path=with_state)
    assert [f["typed"] for f in found["filings"]] == [False]  # still pending: tried another night
    assert json.loads(with_state.read_text(encoding="utf-8"))["filings"]


# ── the upload and the public demo ────────────────────────────────────────────

def test_nothing_is_read_when_the_switches_are_off(cfg: ProfileConfig, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    cfg.senate_trades.enabled = cfg.oge_trades.enabled = False

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("asked for")

    monkeypatch.setattr(senate, "collect", boom)
    monkeypatch.setattr(oge, "collect", boom)
    private_site._add_disclosures(cfg, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("broken,working,name", [
    (senate, oge, "oge_trades.json"), (oge, senate, "senate_trades.json"),
])
def test_one_source_failing_stops_neither_the_upload_nor_the_other(
        cfg: ProfileConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        broken: Any, working: Any, name: str) -> None:
    def boom(cfg: ProfileConfig) -> Any:
        raise RuntimeError("site changed")

    monkeypatch.setattr(broken, "collect", boom)
    monkeypatch.setattr(working, "collect", lambda cfg: {"filings": [{"typed": True}]})
    private_site._add_disclosures(cfg, tmp_path)  # does not raise
    assert [p.name for p in tmp_path.iterdir()] == [name]


@pytest.mark.parametrize("name", ["senate_trades.json", "oge_trades.json"])
def test_these_trades_never_go_to_the_public_demo(tmp_path: Path, name: str) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / name).write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError, match=name):
        publish_data(tmp_path, push=False)
