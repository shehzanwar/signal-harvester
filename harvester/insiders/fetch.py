"""The nightly read of insider trades: what to ask for, what to keep, what to show.

Each filing day is kept as it was last read and replaced whole on the next read, so a filing
the source has since marked superseded drops out. The newest days are read every night; a
few older ones are read again in turn, as group purchases look back 30 days. A day that
can't be read keeps its last good copy.

Two things the source gets wrong are checked here:
  - it doesn't always supersede a corrected filing, so a later filing that could be a
    correction is looked up and, if it is one, replaces the earlier rows;
  - it sometimes marks a sale made under an advance plan as unplanned, so every sale about to
    be shown is checked against Equibles' copy of the same filing.
"""
from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from harvester.insiders import lines, names, rows
from harvester.keyed import Api, SourceError, Stop, read_state, write_state

log = logging.getLogger(__name__)

_OUTPUT = Path(__file__).parent.parent.parent / "output"
STATE = _OUTPUT / "insiders" / "state.json"
EQUIBLES_QUOTA = _OUTPUT / "keyed" / "equibles.json"  # shared with the fund reads

F4_CAP = 100  # requests a day; the free plan allows 500
EQ_CAP = 40  # the free plan allows 100
WINDOW_DAYS = 45  # purchases kept: group buying looks back 30 days from each day shown
SHOWN_DAYS = 10  # filing days shown, and for which sales are kept
REFRESH_DAYS = 5  # newest filing days read every night
ROTATE_DAYS = 3  # older days read again each night, oldest read first
_MAX_PAGES = 10
_MAX_LOOKUPS = 10  # correction lookups a night
_MAX_SALE_CHECKS = 15  # a night, newest filing days first, so the fund reads are never starved
# Rows left out for what they are rather than because the reply is broken.
_EXPECTED = {"ticker", "securityTitle", "valueQuality", "pricePerShare", "sharesAmount"}
_BROKEN_SHARE = 0.05


def filing_days(today: date) -> list[str]:
    """Weekdays before today within the window, newest first."""
    days = (today - timedelta(days=n) for n in range(1, WINDOW_DAYS + 1))
    return [d.isoformat() for d in days if d.weekday() < 5]


def read_day(api: Api, day: str, code: str) -> list[dict[str, Any]]:
    """Every unplanned open-market trade of one direction filed on one day."""
    out: list[dict[str, Any]] = []
    broken = seen = 0
    for page in range(1, _MAX_PAGES + 1):
        got = api.get("/v1/transactions", {
            "code": code, "significant": "true", "filed_from": day, "filed_to": day,
            "per_page": 100, "page": page})
        if not isinstance(got, list):
            raise SourceError(f"Form4API: {day} did not send a list")
        for row in got:
            seen += 1
            try:
                out.append(rows.trade(row, code=code, filed_on=date.fromisoformat(day)))
            except rows.BadRow as exc:
                if str(exc) not in _EXPECTED:
                    broken += 1
        if len(got) < 100:
            break
    else:
        log.warning("insiders: %s %s has more than %d pages; the rest is left", day, code,
                    _MAX_PAGES)
    if broken > max(2, seen * _BROKEN_SHARE):
        raise SourceError(f"Form4API: {day}: {broken} of {seen} rows are not as expected")
    return out


def plan_reads(days: list[str], kept: dict[str, Any]) -> list[tuple[str, str]]:
    """What to read tonight, most wanted first: (day, P or S)."""
    fresh = [(d, c) for d in days[:REFRESH_DAYS] for c in ("P", "S")]
    missing = [(d, "P") for d in days[REFRESH_DAYS:] if "P" not in kept.get(d, {})]
    missing += [(d, "S") for d in days[REFRESH_DAYS:SHOWN_DAYS] if "S" not in kept.get(d, {})]
    have = [d for d in days[REFRESH_DAYS:] if "P" in kept.get(d, {})]
    again = sorted(have, key=lambda d: (kept[d].get("P_at", ""), d))[:ROTATE_DAYS]
    # Last, with what is left of the day's allowance: older days' sales, without which a
    # transfer filed as a purchase and a sale can't be told from a purchase.
    older = [(d, "S") for d in days[SHOWN_DAYS:] if "S" not in kept.get(d, {})]
    return fresh + missing + [(d, "P") for d in again] + older


def update(api: Api, state: dict[str, Any], *, now: datetime) -> int:
    """Read what tonight calls for into state. Returns how many day-directions were read."""
    days = filing_days(now.date())
    kept = {d: v for d, v in (state.get("days") or {}).items() if d in days}
    state["days"] = kept
    read = failures = 0
    for day, code in plan_reads(days, kept):
        try:
            got = read_day(api, day, code)
        except Stop as exc:
            log.warning("insiders: stopping: %s", exc)
            break
        except SourceError as exc:
            log.warning("insiders: keeping the last copy of %s %s: %s", day, code, exc)
            failures += 1
            if failures >= 3:
                break
            continue
        kept.setdefault(day, {}).update({code: got, f"{code}_at": now.isoformat()})
        read += 1
    return read


def all_rows(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for v in state.get("days", {}).values() for c in ("P", "S") for r in v.get(c, [])]


def check_amendments(api: Api, state: dict[str, Any], trades: list[dict[str, Any]]) -> set[str]:
    """Which of the later filings are corrections. Each is asked about once."""
    known: dict[str, bool] = state.setdefault("amendments", {})
    asked = 0
    for accession in lines.amended_candidates(trades):
        if accession in known or asked >= _MAX_LOOKUPS:
            continue
        asked += 1
        try:
            got = api.get(f"/v1/filings/{accession}")
        except Stop:
            break
        except SourceError as exc:
            log.warning("insiders: %s", exc)
            continue
        kind = got.get("amendmentType") if isinstance(got, dict) else None
        if kind in ("Original", "Amendment"):
            known[accession] = kind == "Amendment"
    return {a for a, amended in known.items() if amended}


def _plain(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def under_plan(api: Api, ticker: str, who: str, since: str, until: str) -> bool | None:
    """Whether Equibles has this sale under an advance plan. None when it can't say."""
    got = api.get(f"/v1/stocks/{quote(ticker, safe='')}/insider-transactions",
                  {"startDate": since, "endDate": until, "limit": 500})
    data = got.get("data") if isinstance(got, dict) else None
    if not isinstance(data, list):
        return None
    found = [x.get("isRule10b5One") for x in data
             if isinstance(x, dict) and x.get("transactionCode") == "Sale"
             and _plain(str(x.get("insiderName", ""))) == _plain(who)
             and since <= str(x.get("transactionDate", "")) <= until]
    if not found or not all(isinstance(f, bool) for f in found):
        return None
    return any(found)


def check_sales(api: Api | None, state: dict[str, Any], trades: list[dict[str, Any]],
                days: list[str], limits: lines.Limits) -> list[dict[str, Any]]:
    """The rows, without the sales that turn out to have been planned."""
    verdicts: dict[str, bool] = state.setdefault("plans", {})
    wide = lines.Limits(**{**limits.__dict__, "max_per_day": 10_000})
    planned: set[tuple[str, str, str]] = set()
    asked = 0
    for day in days:
        for x in lines.day_lines(trades, day, wide)[0]:
            if x["type"] != "sale":
                continue
            since = str(x.get("since") or x["traded"])
            key = f"{x['ticker']}|{_plain(x['who'])}|{since}|{x['traded']}"
            if key not in verdicts and api is not None and asked < _MAX_SALE_CHECKS:
                asked += 1
                try:
                    verdict = under_plan(api, x["ticker"], x["who"], since, x["traded"])
                except Stop as exc:
                    log.warning("insiders: sales not checked: %s", exc)
                    api = None
                    continue
                except SourceError as exc:
                    log.warning("insiders: %s", exc)
                    continue
                if verdict is not None:
                    verdicts[key] = verdict
            if verdicts.get(key):
                planned.add((x["ticker"], x["who"], x["filed"]))
    return [r for r in trades
            if not (r["code"] == "S" and (r["ticker"], r["who"], r["filed"]) in planned)]


def _tidy(found: list[dict[str, Any]]) -> None:
    """Write names, firms and titles for reading. Matching against sources is done before."""
    for x in found:
        x["company"] = names.capitals(x["company"], x["ticker"])
        if x["type"] == "group":
            x["names"] = [_tidy_member(n) for n in x["names"]]
            continue
        firm = x["kind"] == "firm"
        x["who"] = (names.capitals(x["who"]) if firm
                    else names.person(x["who"], sure=x["kind"] in ("officer", "director")))
        if x["kind"] == "officer":
            x["role"] = names.capitals(x["role"])
        x["also"] = [names.capitals(n) if lines.is_firm(n) else names.person(n, sure=False)
                     for n in x["also"]]


def _tidy_member(entry: str) -> str:
    """A group member, "DOE JANE (Director)": only officers and directors are in groups."""
    who, _, role = entry.partition(" (")
    return f"{names.person(who)} ({names.capitals(role[:-1])})"


def build(state: dict[str, Any], trades: list[dict[str, Any]], *, now: datetime,
          limits: lines.Limits) -> dict[str, Any]:
    kept = state.get("days") or {}
    shown = [d for d in sorted(kept, reverse=True)
             if "P" in kept[d] and "S" in kept[d]][:SHOWN_DAYS]
    if not shown:
        raise SourceError("insiders: nothing has been read yet")
    days = []
    for day in shown:
        found, total = lines.day_lines(trades, day, limits)
        for x in found:
            if x["type"] == "sale":
                since = str(x.get("since") or x["traded"])
                key = f"{x['ticker']}|{_plain(x['who'])}|{since}|{x['traded']}"
                # Only these may be shown as made without an advance plan (owner, 2026-12-22).
                x["plan_checked"] = key in state.get("plans", {})
        _tidy(found)
        days.append({"date": day, "lines": found, "total": total})
    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "Form4API",
            "as_of": shown[0], "days": days}


def collect(*, limits: lines.Limits | None = None, now: datetime | None = None,
            client: httpx.Client | None = None, state_path: Path = STATE,
            quota_path: Path = EQUIBLES_QUOTA, keys: dict[str, str] | None = None,
            api_options: dict[str, Any] | None = None,
            stamp: Callable[[], datetime] | None = None) -> dict[str, Any]:
    """Read what's new and return the lines. Raises SourceError when there is nothing to show."""
    keys = dict(os.environ) if keys is None else keys
    if not keys.get("FORM4API_KEY"):
        raise SourceError("insiders: FORM4API_KEY is not set")
    now = now or datetime.now(UTC)
    limits = limits or lines.Limits()
    options = {"now": stamp or (lambda: now), **(api_options or {})}
    state, quota = read_state(state_path), read_state(quota_path)
    own = client is None
    client = client or httpx.Client(timeout=30.0, headers={"User-Agent": "SignalHarvester/1.0"})
    try:
        f4 = Api(name="Form4API", base="https://api.form4api.com",
                 headers={"X-Api-Key": keys["FORM4API_KEY"]}, daily_cap=F4_CAP, state=state,
                 client=client, **options)
        eq = None
        if keys.get("EQUIBLES_API_KEY"):
            eq = Api(name="Equibles", base="https://api.equibles.com",
                     headers={"Authorization": f"Bearer {keys['EQUIBLES_API_KEY']}"},
                     daily_cap=EQ_CAP, state=quota, client=client, **options)
        log.info("insiders: read %d day(s)", update(f4, state, now=now))
        trades = all_rows(state)
        trades = lines.drop_amended(trades, check_amendments(f4, state, trades))
        shown = filing_days(now.date())[:SHOWN_DAYS]
        trades = check_sales(eq, state, trades, shown, limits)
        return build(state, trades, now=now, limits=limits)
    finally:
        if own:
            client.close()
        write_state(state_path, state)
        write_state(quota_path, quota)
