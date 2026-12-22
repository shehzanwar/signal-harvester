"""Senators' periodic transaction reports, from the Senate's own disclosure site.

The site asks each visitor to tick that they understand what the reports may not be used
for (no unlawful or commercial use, credit ratings or fundraising); we accept that the
way a browser does. Its list of reports comes as data. An electronic report is a web page
with a table of trades. A paper report is pictures of pages, shown only as a link.
"""
from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from harvester.config import ProfileConfig
from harvester.disclosures import common
from harvester.disclosures.web import FetchError, Refused, Web, browser_session

log = logging.getLogger(__name__)

BASE = "https://efdsearch.senate.gov"
ROSTER_URL = "https://www.senate.gov/general/contact_information/senators_cfm.xml"
STATE = Path(__file__).parent.parent.parent / "output" / "senate_trades" / "state.json"
_ROSTER_EVERY = timedelta(days=7)
_PTR = "[11]"  # the site's code for periodic transaction reports
_PAGE = 100
_AMOUNT = re.compile(r"^(\$[\d,]+ - \$[\d,]+|Over \$[\d,]+)$")
_TOKEN = re.compile(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"')
_LINK = re.compile(r'href="(/search/view/(ptr|paper)/([0-9a-f\-]+)/)"[^>]*>(.*?)</a>', re.S)
_REPORT_DATE = re.compile(r"for (\d{2}/\d{2}/\d{4})")
_AMENDMENT = re.compile(r"\(Amendment(?:\s+(\d+))?\)", re.I)
_ACTIONS = {"Purchase": ("buy", False), "Sale": ("sell", False), "Sale (Full)": ("sell", False),
            "Sale (Partial)": ("sell", True), "Exchange": ("exchange", False)}
_HEADINGS = ["#", "Transaction Date", "Owner", "Ticker", "Asset Name", "Asset Type", "Type",
             "Amount", "Comment"]


def _date(text: str) -> date | None:
    try:
        return datetime.strptime(text.strip(), "%m/%d/%Y").date()
    except ValueError:
        return None


# ── the site ──────────────────────────────────────────────────────────────────

def accept_notice(web: Web) -> None:
    home = f"{BASE}/search/home/"
    found = _TOKEN.search(web.get(home).text)
    if not found:
        web.close(home)
        raise Refused("the Senate's front page had no notice to accept")
    after = web.post(home, data={"prohibition_agreement": "1",
                                 "csrfmiddlewaretoken": found.group(1)},
                     headers={"Referer": home})
    if "agreement_form" in after.text or "/search/home" in after.url:
        web.close(home)
        raise Refused("the Senate's notice was not accepted")


def listing(web: Web, since: date) -> list[dict[str, Any]]:
    """Every periodic transaction report submitted since the day given."""
    out: list[dict[str, Any]] = []
    start = 0
    while True:
        token = web.cookie("csrftoken")
        got = web.post(
            f"{BASE}/search/report/data/",
            data={"draw": "1", "start": str(start), "length": str(_PAGE), "report_types": _PTR,
                  "filer_types": "[]", "submitted_start_date": f"{since:%m/%d/%Y} 00:00:00",
                  "submitted_end_date": "", "candidate_state": "", "senator_state": "",
                  "office_id": "", "first_name": "", "last_name": "", "order[0][column]": "4",
                  "order[0][dir]": "desc", "csrfmiddlewaretoken": token},
            headers={"Referer": f"{BASE}/search/", "X-CSRFToken": token,
                     "X-Requested-With": "XMLHttpRequest"},
        ).json()
        rows = got.get("data")
        if rows is None:
            web.close(BASE)
            raise Refused("the Senate's list came back without its rows")
        out += [rec for rec in map(entry, rows) if rec]
        start += len(rows)
        if not rows or start >= int(got.get("recordsFiltered") or 0):
            return out


def entry(row: list[str]) -> dict[str, Any] | None:
    """One row of the list: first name, last name, office, link and date."""
    first, last, office, link, filed_text = row[:5]
    found, filed = _LINK.search(link), _date(filed_text)
    if not found or not filed:
        return None
    path, kind, uid, title = found.groups()
    report_date = _REPORT_DATE.search(title)
    amendment = _AMENDMENT.search(title)
    role = re.search(r"\(([^()]*)\)\s*$", office)
    first, last = _proper(first), _proper(last)
    # The office column has the name a senator goes by ("Cruz, Ted (Senator)"), where
    # the name columns have the legal one ("Rafael E"). Paper reports have neither.
    goes_by = re.match(r"[^,(]+(?:,\s*(?:Jr|Sr)\.?)?,\s*([^(]+?)\s*\(", office)
    given = _bare(goes_by.group(1).strip()) if goes_by else first
    return {
        "id": uid, "kind": kind, "first": f"{first} {given}", "last": last,
        "role": role.group(1) if role else _proper(office),
        "member": f"{_bare(given)} {_bare(last)}", "filed": filed.isoformat(),
        "public": filed.isoformat(), "url": f"{BASE}{path}",
        "amended": bool(amendment) or "(amend" in title.lower(),
        "seq": int(amendment.group(1) or 1) if amendment else 0,
        "report_date": report_date.group(1) if report_date else "",
    }


def _proper(name: str) -> str:
    name = " ".join(name.split())
    return name.title() if name.isupper() else name


def _bare(last: str) -> str:
    return re.sub(r",?\s+(?:Jr\.?|Sr\.?|II|III|IV)$", "", last.strip(" ,")).strip(" ,")


# ── one report ────────────────────────────────────────────────────────────────

class _Table(HTMLParser):
    """The cells of the report's table. A cell's extra <div> text is kept apart."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.head: list[str] = []
        self.rows: list[list[tuple[str, str]]] = []
        self._cell: list[list[str]] | None = None
        self._depth = 0  # inside <div>, within a cell

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self._cell = [[], []]
        elif tag == "div" and self._cell:
            self._depth += 1
        elif tag == "br" and self._cell:
            self._cell[1 if self._depth else 0].append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self._depth:
            self._depth -= 1
        elif tag in ("td", "th") and self._cell:
            main, extra = (" ".join("".join(part).split()).strip(" |") for part in self._cell)
            if tag == "th":
                self.head.append(main)
            elif self.rows:
                self.rows[-1].append((main, extra))
            self._cell, self._depth = None, 0

    def handle_data(self, data: str) -> None:
        if self._cell:
            self._cell[1 if self._depth else 0].append(data)


def parse_report(page: str, filed: date) -> list[dict[str, Any]] | None:
    """The report's lines; None unless every row is clear and none is missing."""
    table = _Table()
    table.feed(page)
    rows = [r for r in table.rows if r]
    total = re.search(r"\((\d+)\s+transactions?\s+total\)", page)
    if table.head[:len(_HEADINGS)] != _HEADINGS or not rows:
        return None
    if total and int(total.group(1)) != len(rows):
        return None
    lines = []
    for row in rows:
        if len(row) != len(_HEADINGS):
            return None
        _, traded_text, owner, ticker, asset, asset_type, kind, amount, comment = (c[0] for c in row)
        traded = _date(traded_text)
        if not traded or kind not in _ACTIONS or not _AMOUNT.match(amount) or not asset:
            return None
        action, partial = _ACTIONS[kind]
        details = [row[4][1], "" if comment == "--" else comment]
        lines.append(common.trade_line(
            asset=asset, ticker=None if ticker in ("", "--") else ticker,
            kind="ST" if asset_type == "Stock" else (asset_type or None),
            action=action, partial=partial, amount=amount, traded=traded, filed=filed,
            public=filed, owner="" if owner in ("Self", "--") else owner,
            note=" | ".join(d for d in details if d),
        ))
    return lines


def read_report(web: Web, rec: dict[str, Any]) -> dict[str, Any]:
    if rec["kind"] != "ptr":
        return {"status": "link"}  # pictures of paper: nothing is read from them
    page = web.get(rec["url"], headers={"Referer": f"{BASE}/search/"})
    if "/search/view/" not in page.url or "agreement_form" in page.text:
        web.close(BASE)
        raise Refused("a report page led back to the notice")
    lines = parse_report(page.text, date.fromisoformat(rec["filed"]))
    return {"status": "link"} if lines is None else {"status": "typed", "lines": lines}


# ── party and state ───────────────────────────────────────────────────────────

def parse_roster(raw: bytes) -> list[list[str]]:
    """[last name, first name, party, state] for the sitting senators."""
    out = []
    for m in ET.fromstring(raw).iter("member"):
        got = [(m.findtext(t) or "").strip() for t in ("last_name", "first_name", "party", "state")]
        if got[0] and got[3]:
            out.append(got)
    return out


def party_state(roster: list[list[str]], first: str, last: str) -> tuple[str, str]:
    """Party and state only when exactly one sitting senator fits the name."""
    mine = [t.rstrip(".").lower() for t in first.split() if len(t.rstrip(".")) > 1]
    fits = []
    for r_last, r_first, party, state in roster:
        theirs = r_first.split()[0].rstrip(".").lower() if r_first else ""
        if _bare(r_last).lower() != _bare(last).lower() or not theirs:
            continue
        if any(t.startswith(theirs) or theirs.startswith(t) for t in mine):
            fits.append((party if party in ("R", "D", "I") else "", state))
    return fits[0] if len(fits) == 1 else ("", "")


def _refresh_roster(state: dict[str, Any], web: Web, now: datetime) -> None:
    try:
        stamp = datetime.fromisoformat(state.get("roster_at") or "1970-01-01T00:00:00+00:00")
    except ValueError:
        stamp = datetime.fromtimestamp(0, UTC)
    if state.get("roster") and now - stamp < _ROSTER_EVERY:
        return
    try:
        state["roster"] = parse_roster(web.get(ROSTER_URL).content)
        state["roster_at"] = now.isoformat()
    except (FetchError, ET.ParseError) as exc:
        log.warning("senate_trades: no member list this time: %s", exc)


# ── the nightly read ──────────────────────────────────────────────────────────

def update(cfg: ProfileConfig, state: dict[str, Any], *, now: datetime, web: Web,
           clock: Callable[[], float] = time.monotonic) -> int:
    conf = cfg.senate_trades
    horizon = now.date() - timedelta(days=conf.lookback_days)
    accept_notice(web)
    common.keep_window(state, listing(web, horizon), horizon)
    return common.catch_up(state, lambda rec: read_report(web, rec), max_new=conf.max_new_per_run,
                           max_seconds=conf.max_seconds, label="senate_trades", clock=clock)


def collect(cfg: ProfileConfig, *, now: datetime | None = None, web: Web | None = None,
            state_path: Path = STATE) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    state = common.read_state(state_path)
    try:
        web = web or Web(browser_session())
        try:
            read = update(cfg, state, now=now, web=web)
            log.info("senate_trades: read %d new report(s)", read)
        except FetchError as exc:
            # The last good reading is still shown; the next night tries again.
            log.warning("senate_trades: could not update, showing the last reading: %s", exc)
            if not state["filings"]:
                raise
        _refresh_roster(state, web, now)
        for f in state["filings"].values():
            party, where = party_state(state.get("roster") or [], f["first"], f["last"])
            if where:  # a senator who has left the list keeps what was known
                f["party"], f["state"] = party, where
    finally:
        common.write_state(state_path, state)
    return common.build(state, now, "Senate eFD")
