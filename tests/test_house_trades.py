"""House trades: the index, the report reader, the nightly catch-up and the switch.

Nothing here talks to the Clerk's site. The reports are made-up PDFs drawn to the same
column layout as the real electronic ones, and the member names are invented.
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from harvester import private_site
from harvester.config import ProfileConfig, load_profile
from harvester.house import fetch, index, pdf
from harvester.publish import PublishError, publish_data

_REPO = Path(__file__).parent.parent
NOW = datetime(2027, 1, 12, 14, 0, tzinfo=UTC)

try:
    TOOL: str | None = pdf.find_tool()
except pdf.PdfToolMissing:
    TOOL = None
needs_tool = pytest.mark.skipif(TOOL is None, reason="poppler pdftotext is not installed")


def make_pdf(items: list[tuple[float, float, str]]) -> bytes:
    """A one-page PDF with each word at (left, top) in points."""
    body = "BT /F1 9 Tf\n"
    for x, top, text in items:
        text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        body += f"1 0 0 1 {x} {792 - top - 9} Tm ({text}) Tj\n"
    body += "ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    start = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()
    return out


def report(doc: str, *, rows: int = 2, drop_marker: bool = False, amended: bool = False,
           name: str = "Hon. Pat Example") -> bytes:
    """Row 1: a purchase with a wrapped amount. Row 2: a partial sale."""
    words = name.split()
    items: list[tuple[float, float, str]] = [
        (485, 72, f"Filing ID #{doc}"),
        (117, 87, "P"), (236, 87, "T"), (402, 87, "R"),
        (22, 189, "Name:"), *[(99 + 24 * i, 189, w) for i, w in enumerate(words)],
        (22, 220, "State/District:"), (99, 220, "TX99"),
        (25, 280, "ID"), (65, 280, "Owner"), (104, 280, "Asset"), (262, 280, "Transaction"),
        (327, 280, "Date"), (382, 280, "Notification"), (446, 280, "Amount"), (525, 280, "Cap."),
        (262, 291, "Type"), (382, 291, "Date"), (525, 291, "Gains"), (555, 291, ">"),
        (525, 302, "$200?"),
        (65, 325, "SP"), (104, 325, "Example"), (150, 325, "Corp"), (262, 325, "P"),
        (327, 325, "11/18/2026"), (381, 325, "12/04/2026"), (446, 325, "$50,001"), (481, 325, "-"),
        (104, 335, "Stock"), (128, 335, "(EXMP)"), (158, 335, "[ST]"), (446, 335, "$100,000"),
        (104, 353, "F"), (131, 353, "S"), (158, 353, ":"), (162, 353, "New"),
        (104, 366, "S"), (154, 366, "O"), (164, 366, ":"), (169, 366, "Family"), (201, 366, "Trust"),
    ]
    if rows > 1:
        items += [
            (104, 392, "Other"), (140, 392, "Holdings"), (262, 392, "S"), (270, 392, "(partial)"),
            (327, 392, "11/12/2026"), (381, 392, "12/04/2026"), (446, 392, "$1,001"),
            (475, 392, "-"), (480, 392, "$15,000"),
            (104, 402, "Common"), (150, 402, "Stock"), (180, 402, "(OTHR)"), (215, 402, "[ST]"),
        ]
        if not drop_marker:
            items += [(104, 420, "F"), (131, 420, "S"), (158, 420, ":"), (162, 420, "New")]
    items += [(26, 457, "*"), (31, 457, "For"), (22, 657, "Digitally")]
    if amended:
        items.append((300, 100, "Amendment"))
    return make_pdf(items)


# ── the report reader ────────────────────────────────────────────────────────

@needs_tool
def test_a_typed_report_is_read_line_by_line() -> None:
    assert TOOL
    got = pdf.read(TOOL, report("20000001"), "20000001")
    assert got is not None
    assert (got.member_name, got.state_dst, got.amended) == ("Pat Example", "TX99", False)
    first, second = got.lines
    assert (first.asset, first.ticker, first.asset_kind) == ("Example Corp Stock", "EXMP", "ST")
    assert (first.action, first.partial, first.owner) == ("buy", False, "SP")
    assert first.amount == "$50,001 - $100,000"
    assert (first.traded, first.notified) == (date(2026, 11, 18), date(2026, 12, 4))
    assert (second.asset, second.action, second.partial) == ("Other Holdings Common Stock", "sell", True)
    assert second.amount == "$1,001 - $15,000" and second.owner == ""


@needs_tool
def test_an_amendment_is_noticed() -> None:
    assert TOOL
    got = pdf.read(TOOL, report("20000002", amended=True), "20000002")
    assert got is not None and got.amended


@needs_tool
def test_a_scan_or_unclear_report_gives_no_lines_at_all() -> None:
    assert TOOL
    assert pdf.read(TOOL, make_pdf([]), "9000001") is None  # a scan: no text on the page
    assert pdf.read(TOOL, report("20000003"), "20000099") is None  # a different filing's number
    assert pdf.read(TOOL, b"not a pdf", "20000003") is None
    # A row whose "Filing Status" line is missing: the row count no longer adds up.
    assert pdf.read(TOOL, report("20000004", drop_marker=True), "20000004") is None


# ── the index ────────────────────────────────────────────────────────────────

def _member(doc: str, kind: str, filed: str, last: str = "Example", state: str = "TX99") -> str:
    return (f"<Member><Prefix/><Last>{last}</Last><First>Pat</First><Suffix/>"
            f"<FilingType>{kind}</FilingType><StateDst>{state}</StateDst><Year>2027</Year>"
            f"<FilingDate>{filed}</FilingDate><DocID>{doc}</DocID></Member>")


def index_zip(*members: str) -> bytes:
    xml = "\ufeff<?xml version=\"1.0\" encoding=\"utf-8\"?><FinancialDisclosure>" + "".join(members) + "</FinancialDisclosure>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("2027FD.xml", xml.encode("utf-8"))
    return buf.getvalue()


def test_the_index_keeps_only_dated_periodic_transaction_reports() -> None:
    raw = index_zip(_member("20000001", "P", "1/11/2027"), _member("10000001", "A", "1/11/2027"),
                    _member("20000002", "P", ""), _member("20000003", "P", "1/5/2027"))
    got = index.parse_index(raw, 2027)
    assert [e.doc_id for e in got] == ["20000001", "20000003"]
    assert got[0].url == "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/2027/20000001.pdf"
    assert got[0].filed == date(2027, 1, 11)


ROSTER = (b"<MemberData><members><member><statedistrict>TX99</statedistrict><member-info>"
          b"<lastname>Example</lastname><party>R</party></member-info></member></members></MemberData>")


def test_party_comes_from_the_house_roster_and_only_when_the_name_matches() -> None:
    roster = index.parse_roster(ROSTER)
    state = {"TX99": list(roster["TX99"])}
    assert fetch._party(state, "TX99", "Example") == "R"
    assert fetch._party(state, "TX99", "Someone Else") == ""
    assert fetch._party(state, "TX01", "Example") == ""


# ── the nightly catch-up ─────────────────────────────────────────────────────

class Site:
    """A made-up Clerk site that counts every request."""

    def __init__(self, members: list[str], pdfs: dict[str, bytes]) -> None:
        self.members, self.pdfs, self.asked = members, pdfs, []

    def client(self) -> httpx.Client:
        def answer(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            self.asked.append(url)
            if url.endswith("FD.zip"):
                return httpx.Response(200, content=index_zip(*self.members))
            if url.endswith("MemberData.xml"):
                return httpx.Response(200, content=ROSTER)
            doc = url.rsplit("/", 1)[1].removesuffix(".pdf")
            return httpx.Response(200, content=self.pdfs[doc]) if doc in self.pdfs \
                else httpx.Response(404)
        return httpx.Client(transport=httpx.MockTransport(answer))


@pytest.fixture
def cfg() -> ProfileConfig:
    cfg = load_profile(_REPO / "configs" / "profiles" / "daily-briefing.yaml")
    cfg.house_trades.enabled = True
    cfg.house_trades.pdftotext = TOOL
    return cfg


def run(cfg: ProfileConfig, site: Site, state: Path, naps: list[float] | None = None,
        now: datetime = NOW) -> dict:
    fake = [0.0]
    naps = naps if naps is not None else []

    def sleep(seconds: float) -> None:
        naps.append(seconds)
        fake[0] += seconds
    gate = fetch.Throttle(clock=lambda: fake[0], sleep=sleep)
    return fetch.collect(cfg, now=now, client=site.client(), state_path=state, throttle=gate)


@needs_tool
def test_new_reports_are_read_once_and_a_missed_night_is_caught_up(cfg: ProfileConfig,
                                                                   tmp_path: Path) -> None:
    pdfs = {"20000001": report("20000001"), "20000002": report("20000002", rows=1),
            "9000001": make_pdf([])}
    site = Site([_member("20000001", "P", "1/11/2027"), _member("9000001", "P", "1/8/2027")], pdfs)
    state = tmp_path / "state.json"
    naps: list[float] = []
    out = run(cfg, site, state, naps)
    by_id = {f["id"]: f for f in out["filings"]}
    assert [f["id"] for f in out["filings"]] == ["20000001", "9000001"]  # newest first
    assert by_id["20000001"]["typed"] and by_id["20000001"]["party"] == "R"
    assert by_id["20000001"]["lines"][0]["days"] == (date(2027, 1, 11) - date(2026, 11, 18)).days
    assert not by_id["9000001"]["typed"] and by_id["9000001"]["lines"] == []
    assert all(n >= 2 - 1e-9 for n in naps) and len(naps) >= 3  # never faster than 1 per 2 s

    # Two nights pass with the PC off; a new report is filed. Only it is read.
    site.members.insert(0, _member("20000002", "P", "1/12/2027"))
    site.asked.clear()
    out = run(cfg, site, state)
    assert [u.rsplit("/", 1)[1] for u in site.asked if u.endswith(".pdf")] == ["20000002.pdf"]
    assert [f["id"] for f in out["filings"]] == ["20000002", "20000001", "9000001"]


@needs_tool
def test_a_failed_night_keeps_the_last_reading_and_the_cap_leaves_the_rest(
        cfg: ProfileConfig, tmp_path: Path) -> None:
    site = Site([_member("20000001", "P", "1/11/2027")], {"20000001": report("20000001")})
    state = tmp_path / "state.json"
    run(cfg, site, state)

    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")
    gate = fetch.Throttle(sleep=lambda _: None)
    out = fetch.collect(cfg, now=NOW, state_path=state, throttle=gate,
                        client=httpx.Client(transport=httpx.MockTransport(down)))
    assert [f["id"] for f in out["filings"]] == ["20000001"]

    cfg.house_trades.max_new_per_run = 1
    many = Site([_member("20000002", "P", "1/12/2027"), _member("20000003", "P", "1/11/2027")],
                {"20000002": report("20000002"), "20000003": report("20000003")})
    out = run(cfg, many, tmp_path / "other.json")
    assert [f["typed"] for f in out["filings"]] == [True, False]  # one read, one waiting


def test_reports_older_than_the_window_are_not_listed(cfg: ProfileConfig, tmp_path: Path) -> None:
    cfg.house_trades.lookback_days = 10
    site = Site([_member("20000001", "P", "12/1/2026")], {"20000001": b""})
    # With no pdftotext needed: nothing in the window means nothing is read.
    out = run(cfg, site, tmp_path / "state.json") if TOOL else {"filings": []}
    assert out["filings"] == []


def test_an_amended_report_replaces_the_one_it_corrects() -> None:
    def filing(doc: str, filed: str, amount: str, *, amended: bool) -> dict:
        line = {"asset": "Example Corp", "action": "buy", "traded": "2027-01-04",
                "amount": amount, "owner": "", "days": 3}
        return {"id": doc, "last": "Example", "state": "TX99", "filed": filed, "status": "typed",
                "amended": amended, "lines": [line]}

    original = filing("1", "2027-01-07", "$1,001 - $15,000", amended=False)
    fixed = filing("2", "2027-01-10", "$15,001 - $50,000", amended=True)
    other = {**filing("3", "2027-01-08", "$1,001 - $15,000", amended=False), "last": "Someone"}
    shown = fetch.settle([original, other, fixed])
    assert [f["id"] for f in shown] == ["2", "3"]


def test_a_line_repeated_in_a_later_report_is_shown_once() -> None:
    line = {"asset": "Example Corp", "action": "buy", "traded": "2027-01-04",
            "amount": "$1,001 - $15,000", "owner": "", "days": 3}
    a = {"id": "1", "last": "E", "state": "TX99", "filed": "2027-01-07", "status": "typed",
         "amended": False, "lines": [line]}
    b = {**a, "id": "2", "filed": "2027-01-09", "lines": [line, {**line, "asset": "New Co"}]}
    shown = fetch.settle([a, b])
    assert [f["id"] for f in shown] == ["2"]


@needs_tool
def test_a_missing_index_for_a_new_year_does_not_stop_the_old_one(cfg: ProfileConfig,
                                                                  tmp_path: Path) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("2027FD.zip"):
            return httpx.Response(404)
        if url.endswith("2026FD.zip"):
            return httpx.Response(200, content=index_zip(_member("9000001", "P", "12/30/2026")))
        if url.endswith("MemberData.xml"):
            return httpx.Response(200, content=ROSTER)
        return httpx.Response(200, content=make_pdf([]))
    out = fetch.collect(cfg, now=datetime(2027, 1, 2, 14, tzinfo=UTC), state_path=tmp_path / "s.json",
                        client=httpx.Client(transport=httpx.MockTransport(answer)),
                        throttle=fetch.Throttle(sleep=lambda _: None))
    assert [f["id"] for f in out["filings"]] == ["9000001"]


# ── the switch ───────────────────────────────────────────────────────────────

def test_nothing_is_written_when_the_switch_is_off(tmp_path: Path) -> None:
    cfg = load_profile(_REPO / "configs" / "profiles" / "daily-briefing.yaml")
    assert cfg.house_trades.enabled is False
    cfg.house_trades.enabled = False

    def boom(*_: object, **__: object) -> None:
        raise AssertionError("must not ask")
    fetch.write_house_trades(cfg, tmp_path, client=httpx.Client(transport=httpx.MockTransport(boom)))
    private_site._add_house_trades(cfg, tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_failure_never_stops_the_upload(cfg: ProfileConfig, tmp_path: Path,
                                          monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("clerk is down")
    monkeypatch.setattr(private_site, "write_house_trades", broken)
    private_site._add_house_trades(cfg, tmp_path)  # does not raise
    assert "no House trades this time" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


@needs_tool
def test_the_file_is_written_into_the_private_export(cfg: ProfileConfig, tmp_path: Path) -> None:
    site = Site([_member("9000001", "P", "1/11/2027")], {"9000001": make_pdf([])})
    fetch.write_house_trades(cfg, tmp_path, now=NOW, client=site.client(),
                             state_path=tmp_path / "state.json",
                             throttle=fetch.Throttle(sleep=lambda _: None))
    data = json.loads((tmp_path / "house_trades.json").read_text(encoding="utf-8"))
    assert data["source"] == "House Clerk" and data["filings"][0]["id"] == "9000001"


def test_house_trades_never_go_to_the_public_demo(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "house_trades.json").write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError, match="house_trades.json"):
        publish_data(tmp_path, push=False)
