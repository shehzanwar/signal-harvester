"""The executive branch's transaction reports (OGE Form 278-T), from the Office of
Government Ethics.

OGE's search page lists filings from a data address, newest added first. Only reports it
publishes as a PDF are used: the rest must be asked for with a form that wants the
asker's details. Reports filed through Integrity.gov are typed PDFs with a numbered
table, read by where each word sits. Anything else, such as a scan, is only linked, even
when scanning software has laid a guess at its text over it.
"""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from harvester.config import ProfileConfig
from harvester.disclosures import common
from harvester.disclosures.web import FetchError, Refused, Web, browser_session
from harvester.house import pdf

log = logging.getLogger(__name__)

API = "https://extapps2.oge.gov/201/Presiden.nsf/API.xsp/v3/rest"
_HOST = "extapps2.oge.gov"
_HEADERS = {"Origin": "https://www.oge.gov", "Referer": "https://www.oge.gov/"}
STATE = Path(__file__).parent.parent.parent / "output" / "oge_trades" / "state.json"
_COLUMNS = ("docDate", "title", "type", "name", "agency", "level")
_PAGE = 100
_MAX_PAGES = 8
_HREF = re.compile(r"href=['\"]([^'\"]+)['\"]")
_DATE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
_AMOUNT = re.compile(r"^(\$[\d,]+ - \$[\d,]+|Over \$[\d,]+)$")
_TICKER = re.compile(r"\s*\(([A-Z]{1,5}(?:\.[A-Z])?)\)$")
# All capitals in brackets that are not ticker symbols.
_NOT_TICKERS = {"LLC", "LP", "LLP", "INC", "IRA", "HSA", "ETF", "REIT", "USA", "US", "ADR", "TIPS",
                "PLC", "TBD"}
_SIGNED = re.compile(r"\[electronically signed on (\d{2}/\d{2}/\d{4}) by\s[^\]]*? in\s+Integrity\.gov\]")
_FOOTER = re.compile(r"- Page \d+$")
_ACTIONS = {"Purchase": "buy", "Sale": "sell", "Exchange": "exchange"}


# ── the list ──────────────────────────────────────────────────────────────────

def _query(start: int) -> dict[str, str]:
    params = {"draw": "1", "start": str(start), "length": str(_PAGE), "search[value]": "",
              "order[0][column]": "0", "order[0][dir]": "desc"}
    for i, name in enumerate(_COLUMNS):
        params[f"columns[{i}][data]"] = name
        params[f"columns[{i}][searchable]"] = "true"
        params[f"columns[{i}][orderable]"] = "true"
        params[f"columns[{i}][search][value]"] = "278 Transaction" if name == "type" else ""
    return params


def listing(web: Web, since: date) -> list[dict[str, Any]]:
    """Transaction reports with a public PDF, added since the day given."""
    out: list[dict[str, Any]] = []
    for page in range(_MAX_PAGES):
        got = web.get(API, params=_query(page * _PAGE), headers=_HEADERS).json()
        rows = got.get("data")
        if rows is None:
            web.close(API)
            raise Refused("OGE's list came back without its rows")
        older = False
        for row in rows:
            added = _added(row)
            if added is None:
                continue
            if added < since:
                older = True
                continue
            rec = entry(row, added)
            if rec:
                out.append(rec)
        if older or len(rows) < _PAGE:
            break
    return out


def _added(row: dict[str, str]) -> date | None:
    try:
        return date.fromisoformat(str(row.get("docDate", ""))[:10])
    except ValueError:
        return None


def entry(row: dict[str, str], added: date) -> dict[str, Any] | None:
    """A listed report, or None when it has to be requested rather than opened."""
    kind = row.get("type", "")
    found = _HREF.search(kind)
    if "278 Transaction" not in re.sub(r"<[^>]+>", "", kind) or not found:
        return None
    url = found.group(1)
    parts = urlsplit(url)
    if parts.hostname != _HOST or not unquote(parts.path).lower().endswith(".pdf"):
        return None
    uid = parts.path.split("/$FILE/")[0].rsplit("/", 1)[-1]
    name = " ".join(row.get("name", "").split())
    last, _, first = name.partition(",")
    role = ", ".join(x for x in (row.get("title", "").strip(), _agency(row.get("agency", ""))) if x)
    return {
        "id": f"{uid}-{unquote(parts.path.rsplit('/', 1)[-1])}", "member": f"{first} {last}".strip(),
        "role": role, "public": added.isoformat(), "filed": added.isoformat(),
        "url": quote(url, safe=":/$%()+,.-_~"),
        "amended": bool(row.get("amended")) or "amended" in kind.lower(), "report_date": "",
    }


def _agency(name: str) -> str:
    # "President, President" and the like say nothing more the second time.
    name = name.strip().replace(" of The ", " of the ")
    return "" if name.lower() in ("president", "vice president") else name


# ── one report ────────────────────────────────────────────────────────────────

def _rows_of(page: list[tuple[float, float, str]]) -> list[list[tuple[float, str]]]:
    """Words gathered into lines by height, each left to right."""
    out: list[list[tuple[float, str]]] = []
    last = 0.0
    for left, top, text in sorted(page, key=lambda w: (w[1], w[0])):
        if out and abs(top - last) <= 2.5:
            out[-1].append((left, text))
        else:
            out.append([(left, text)])
            last = top
    return [sorted(line) for line in out]


def read_pages(pages: list[list[tuple[float, float, str]]]) -> tuple[date, list[dict[str, Any]]] | None:
    """(day the filer signed, rows) from a typed Integrity report, else None."""
    if not pages:
        return None
    text = "\n".join(" ".join(t for _, t in line) for p in pages for line in _rows_of(p))
    signed = _SIGNED.search(text)
    if "Periodic Transaction Report" not in text or not signed:
        return None
    rows: list[dict[str, Any]] = []
    cols: dict[str, float] = {}
    inside = False
    for page in pages:
        for line in _rows_of(page):
            words = [t for _, t in line]
            joined = " ".join(words)
            if {"DESCRIPTION", "TYPE", "DATE", "AMOUNT"} <= set(words):
                x = {t: left for left, t in line}
                cols = {"desc": x["DESCRIPTION"], "type": x["TYPE"], "date": x["DATE"],
                        "notice": x.get("NOTIFICATION", x["DATE"] + 80), "amount": x["AMOUNT"]}
                inside = True
                continue
            if words[0] in ("Endnotes", "Summary"):
                inside = False
            if not inside or _FOOTER.search(joined) or joined.startswith("Data Revised"):
                continue
            if set(words) <= {"RECEIVED", "OVER", "30", "DAYS", "AGO"}:
                continue  # the rest of the column heading
            number = line[0][1] if line[0][0] < cols["desc"] - 8 else ""
            if number:
                if number != str(len(rows) + 1):
                    return None  # a gap or a stray: a row may have been missed
                rows.append({"desc": [], "type": [], "date": [], "amount": []})
                line = line[1:]
            if not rows:
                return None
            row = rows[-1]
            for left, word in line:
                if left >= cols["amount"] - 4:
                    row["amount"].append(word)
                elif left >= cols["notice"] - 4:
                    continue
                elif left >= cols["date"] - 4:
                    row["date"].append(word)
                elif left >= cols["type"] - 4:
                    row["type"].append(word)
                else:
                    row["desc"].append(word)
    day = _day(signed.group(1))
    return (day, rows) if day and rows else None


def _day(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        return None


def lines_from(rows: list[dict[str, Any]], filed: date, public: date) -> list[dict[str, Any]] | None:
    """Trade lines, or None if any row isn't clear. An amount left empty stays empty."""
    out = []
    for row in rows:
        desc = re.sub(r"\s*\bSee Endnote\b", "", " ".join(row["desc"])).strip()
        kind, amount = " ".join(row["type"]), " ".join(row["amount"])
        traded = _day(" ".join(row["date"]))
        if not desc or kind not in _ACTIONS or not traded or (amount and not _AMOUNT.match(amount)):
            return None
        ticker = None
        found = _TICKER.search(desc)
        if found and found.group(1) not in _NOT_TICKERS:
            ticker, desc = found.group(1), desc[:found.start()].strip()
        out.append(common.trade_line(
            asset=desc, ticker=ticker, kind=None, action=_ACTIONS[kind], partial=False,
            amount=amount, traded=traded, filed=filed, public=public, owner="", note=""))
    return out


def read_report(web: Web, rec: dict[str, Any], tool: str) -> dict[str, Any]:
    raw = web.get(rec["url"], headers=_HEADERS).content
    if not raw.startswith(b"%PDF"):
        web.close(rec["url"])
        raise Refused("a page came back where a PDF was expected")
    found = read_pages(pdf.words(tool, raw))
    if found:
        filed, rows = found
        lines = lines_from(rows, filed, date.fromisoformat(rec["public"]))
        if lines is not None:
            return {"status": "typed", "filed": filed.isoformat(), "lines": lines}
    return {"status": "link"}


# ── the nightly read ──────────────────────────────────────────────────────────

def update(cfg: ProfileConfig, state: dict[str, Any], *, now: datetime, web: Web, tool: str,
           clock: Callable[[], float] = time.monotonic) -> int:
    conf = cfg.oge_trades
    horizon = now.date() - timedelta(days=conf.lookback_days)
    common.keep_window(state, listing(web, horizon), horizon)
    return common.catch_up(state, lambda rec: read_report(web, rec, tool),
                           max_new=conf.max_new_per_run, max_seconds=conf.max_seconds,
                           label="oge_trades", clock=clock)


def collect(cfg: ProfileConfig, *, now: datetime | None = None, web: Web | None = None,
            state_path: Path = STATE) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    state = common.read_state(state_path)
    try:
        try:
            web = web or Web(browser_session())
            tool = pdf.find_tool(cfg.oge_trades.pdftotext)
            read = update(cfg, state, now=now, web=web, tool=tool)
            log.info("oge_trades: read %d new report(s)", read)
        except (FetchError, pdf.PdfToolMissing) as exc:
            log.warning("oge_trades: could not update, showing the last reading: %s", exc)
            if not state["filings"]:
                raise
    finally:
        common.write_state(state_path, state)
    return common.build(state, now, "Office of Government Ethics")
