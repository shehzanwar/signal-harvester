"""Executive-branch trades, from Open Cabinet's published data files (MIT, credit and link).

Open Cabinet (open-cabinet.org, github.com/tbrown034/open-cabinet) reads the Office of
Government Ethics filings, the President's scanned ones too. Only its published files are
read, never its /api/ addresses, which its robots.txt closes to programs:

- all-transactions.csv: every row, with how it was checked. The per-official files don't
  say that, so this is the one full file used.
- officials-index.json, and one official's file only when a filing appears whose posting
  date isn't known yet: the CSV doesn't carry it.

Asked for at most once a day, and only for what changed. Periodic (278-T) rows marked as
checked are kept, each field validated. A row with no ticker takes the one the same file
gives that company name elsewhere: many large listed companies are filed without one, and
private companies never have one. A file that is missing, has changed shape or has
shrunk sharply leaves the last good copy in place.
"""
from __future__ import annotations

import csv
import hashlib
import logging
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from harvester.config import ProfileConfig
from harvester.disclosures import common
from harvester.disclosures.web import FetchError, Refused, Reply, Web

log = logging.getLogger(__name__)

SITE = "https://open-cabinet.org"
TRADES = f"{SITE}/data/all-transactions.csv"
_RAW = "https://raw.githubusercontent.com/tbrown034/open-cabinet/main/data"
INDEX = f"{_RAW}/meta/officials-index.json"
OFFICIAL = _RAW + "/officials/{slug}.json"
SOURCE = "Open Cabinet"
STATE = Path(__file__).parent.parent.parent / "output" / "open_cabinet" / "state.json"
_HEADERS = {"User-Agent": "signal-harvester (personal reader)"}
_FILING = "https://extapps2.oge.gov/"
_KEEP_SHARE = 0.9  # fewer rows than this share of the last good copy is a fault
_COLUMNS = {"official_name", "official_title", "description", "ticker", "resolved_ticker", "type", "date",
            "amount_range", "late_filing", "source_filing_url", "verificationState", "instrument_type",
            "historical_report", "source_kind"}
_CHECKED = {"checked", "human_verified"}
_ACTIONS = {"Purchase": ("buy", False), "Sale": ("sell", False), "Sale (Partial)": ("sell", True),
            "Exchange": ("exchange", False)}
# The ranges printed on the form.
_BOUNDS = (1001, 15_000, 50_000, 100_000, 250_000, 500_000, 1_000_000, 5_000_000, 25_000_000, 50_000_000)
_AMOUNTS = {f"${1001 if low == 1001 else low + 1:,}-${high:,}"
            for low, high in zip(_BOUNDS, _BOUNDS[1:], strict=False)} | {"Over $1,000,000", "Over $50,000,000"}
# What brokers add after a company's name: share class, "COM", "INC" and the like.
_ADDED = re.compile(r"\([^)]*\)|\b(?:class|cl) [a-z]\b|\b(?:the|com|common stock|inc|incorporated|corp|"
                    r"corporation|co|company|ltd|limited|plc|new|del|unsolicited|class)\b")
# Their instrument types in the words market.py decides on. A stock or preferred without
# a ticker is left untyped: several of those are private companies.
_KINDS = {"option": "OP", "etf": "EF", "mutual_fund": "MF", "municipal_bond": "GS", "treasury": "GS",
          "corporate_note": "CS", "private": "PS", "crypto": "CT"}


class Changed(ValueError):
    """The file is not what it was: keep the last good copy."""


def _session() -> Any:
    try:
        from curl_cffi import requests as cr
    except ImportError as exc:
        raise FetchError("curl_cffi is not installed (pip install -e .[markets])") from exc
    return cr.Session(timeout=120)


def name_of(official: str) -> str:
    """"Kennedy, Robert F., Jr." as "Robert F. Kennedy Jr."."""
    parts = [p.strip() for p in official.split(",") if p.strip()]
    if len(parts) < 2:
        return official.strip()
    return " ".join([parts[1], parts[0], *parts[2:]])


def company_key(asset: str) -> str:
    text = re.sub(r"[^a-z0-9()]+", " ", asset.lower())
    return " ".join(_ADDED.sub(" ", text).split())


def _ticker(row: Mapping[str, str]) -> str:
    return (row["ticker"] or row["resolved_ticker"] or "").strip().upper()


def _valid(row: Mapping[str, str], today: date, named: Mapping[str, str]) -> dict[str, Any] | None:
    """A row as this project keeps it, or None when any field isn't clear."""
    action = _ACTIONS.get(row["type"])
    amount = row["amount_range"]
    url = row["source_filing_url"].strip()
    official, asset = row["official_name"].strip(), " ".join(row["description"].split())
    try:
        traded = date.fromisoformat(row["date"])
    except ValueError:
        return None
    if (not action or amount not in _AMOUNTS or not url.startswith(_FILING) or not official or not asset
            or not date(2000, 1, 1) <= traded <= today or row["late_filing"] not in ("yes", "no", "")):
        return None
    ticker, instrument = _ticker(row) or None, row["instrument_type"]
    if not ticker and instrument in ("common_stock", "preferred", "private"):
        ticker = named.get(company_key(asset))
        if ticker:
            instrument = "common_stock"
    kind = _KINDS.get(instrument) or ("ST" if ticker and instrument in ("common_stock", "preferred") else None)
    return {
        "official": official, "title": row["official_title"].strip(), "asset": asset, "ticker": ticker,
        "kind": kind, "action": action[0], "partial": action[1], "amount": amount.replace("-$", " - $"),
        "traded": traded.isoformat(), "late": row["late_filing"] == "yes",
        "url": quote(url, safe=":/$%()+,.-_~&=?"), "source_url": url,
    }


def parse(text: str, today: date) -> tuple[list[dict[str, Any]], int]:
    """(good periodic rows, how many periodic rows were dropped)."""
    body = (line for line in text.lstrip("﻿").splitlines(keepends=True)
            if not line.startswith(("#", '"#')))
    reader = csv.DictReader(body)
    missing = _COLUMNS - set(reader.fieldnames or ())
    if missing:
        raise Changed(f"columns gone: {', '.join(sorted(missing))}")
    rows = list(reader)
    seen: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        if _ticker(row):
            seen[company_key(row["description"] or "")][_ticker(row)] += 1
    named = {key: found.most_common(1)[0][0] for key, found in seen.items() if key}
    good: list[dict[str, Any]] = []
    dropped = 0
    for row in rows:
        if row["source_kind"] != "278-T" or row["historical_report"] == "yes":
            continue
        found = _valid(row, today, named) if row["verificationState"] in _CHECKED else None
        if found is None:
            dropped += 1
        else:
            good.append(found)
    return good, dropped


def _changed(web: Web, url: str, etags: dict[str, str]) -> Reply | None:
    """The file, or None when the host says it is as we last took it."""
    headers = {**_HEADERS, **({"If-None-Match": etags[url]} if url in etags else {})}
    got = web.get(url, headers=headers)
    return None if got.status == 304 else got


def _keep_etag(etags: dict[str, str], url: str, got: Reply) -> None:
    if got.headers.get("etag"):
        etags[url] = got.headers["etag"]


def _as_of(got: Reply, today: date) -> str:
    try:
        return parsedate_to_datetime(got.headers["last-modified"]).date().isoformat()
    except (KeyError, TypeError, ValueError):
        return today.isoformat()


def _read_trades(web: Web, state: dict[str, Any], today: date, horizon: str) -> None:
    got = _changed(web, TRADES, state["etags"])
    if got is None:
        return
    rows, dropped = parse(got.text, today)
    before = state.get("valid", 0)
    if not rows or len(rows) < before * _KEEP_SHARE:
        raise Changed(f"{len(rows)} good rows where there were {before}")
    if dropped:
        log.info("open_cabinet: dropped %d row(s) not checked or not clear", dropped)
    state["rows"] = [r for r in rows if r["traded"] >= horizon]
    state.update(valid=len(rows), dropped=dropped, as_of=_as_of(got, today))
    _keep_etag(state["etags"], TRADES, got)


def _read_officials(web: Web, state: dict[str, Any]) -> None:
    got = _changed(web, INDEX, state["etags"])
    if got is None:
        return
    listed = got.json().get("officials")
    if not isinstance(listed, list) or not listed:
        raise Changed("the officials' index has no officials")
    state["officials"] = {
        str(o["name"]): {"slug": str(o["slug"]), "party": str(o.get("party") or "")}
        for o in listed if o.get("name") and str(o.get("slug", "")).replace("-", "").isalnum()
    }
    _keep_etag(state["etags"], INDEX, got)


def _read_posted(web: Web, state: dict[str, Any], limit: int) -> None:
    """The day each new filing was posted, from that official's own file."""
    posted = state["posted"]
    wanted = sorted({r["official"] for r in state["rows"] if r["source_url"] not in posted})
    for official in wanted[:limit]:
        known = state["officials"].get(official)
        if not known:
            continue
        url = OFFICIAL.format(slug=known["slug"])
        try:
            got = _changed(web, url, state["etags"])
            if got is None:
                continue
            for filing in got.json()["sourceFilings"]:
                day = str(filing.get("date", ""))[:10]
                date.fromisoformat(day)
                posted[str(filing["url"])] = day
            _keep_etag(state["etags"], url, got)
        except Refused:
            raise
        except (FetchError, KeyError, TypeError, ValueError) as exc:
            log.warning("open_cabinet: no posting dates for %s: %s", official, exc)


def filings(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The kept rows as filings, one per official and report, shaped like the Senate's."""
    grouped: defaultdict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in state.get("rows", []):
        grouped[(row["official"], row["source_url"])].append(row)
    out: dict[str, dict[str, Any]] = {}
    for (official, source_url), rows in grouped.items():
        known = state.get("officials", {}).get(official, {})
        posted = state.get("posted", {}).get(source_url)
        # Without a posting date the newest trade places it, and it is never called new.
        public = posted or max(r["traded"] for r in rows)
        lines = [{
            "asset": r["asset"], "ticker": r["ticker"], "kind": r["kind"], "action": r["action"],
            "partial": r["partial"], "amount": r["amount"], "traded": r["traded"],
            "days": (date.fromisoformat(posted) - date.fromisoformat(r["traded"])).days if posted else None,
            "late": r["late"], "owner": "", "note": "",
        } for r in sorted(rows, key=lambda r: (r["traded"], r["asset"]), reverse=True)]
        key = f"{known.get('slug') or 'official'}-{hashlib.sha1(source_url.encode()).hexdigest()[:12]}"
        out[key] = {
            "id": key, "member": name_of(official), "role": rows[0]["title"], "party": known.get("party", ""),
            "state": "", "filed": public, "public": public, "undated": not posted,
            "url": rows[0]["url"], "status": "typed", "amended": False, "lines": lines,
        }
    return out


def collect(cfg: ProfileConfig, *, now: datetime | None = None, web: Web | None = None,
            state_path: Path = STATE) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    today = now.date()
    horizon = (today - timedelta(days=cfg.oge_trades.lookback_days)).isoformat()
    state = common.read_state(state_path)
    for name, empty in (("etags", {}), ("rows", []), ("officials", {}), ("posted", {})):
        state.setdefault(name, type(empty)())
    if state.get("checked") != today.isoformat():
        state["checked"] = today.isoformat()
        try:
            web = web or Web(_session())
            _read_officials(web, state)
            _read_trades(web, state, today, horizon)
            _read_posted(web, state, cfg.oge_trades.max_new_per_run)
        except (FetchError, Changed, csv.Error) as exc:
            log.warning("open_cabinet: could not update, showing the last good copy: %s", exc)
    state["rows"] = [r for r in state["rows"] if r["traded"] >= horizon]
    state["filings"] = filings(state)
    state["horizon"] = horizon
    common.write_state(state_path, state)
    if not state["filings"]:
        raise FetchError("nothing has been read from Open Cabinet yet")
    return {**common.build(state, now, SOURCE), "as_of": state.get("as_of", "")}
