"""The nightly look at the named funds: has anyone filed a new quarter, and what changed.

One request lists the curated funds with the quarter each last filed; a fund that isn't on
that list costs one more. A fund's changes are read only when its quarter is new, and once a
week after that in case the filing was corrected. A fund that has missed a deadline is shown
as not having filed, never as having sold anything.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from harvester.funds import rows
from harvester.keyed import Api, SourceError, Stop, read_state, write_state

log = logging.getLogger(__name__)

_OUTPUT = Path(__file__).parent.parent.parent / "output"
STATE = _OUTPUT / "funds" / "state.json"
QUOTA = _OUTPUT / "keyed" / "equibles.json"  # shared with the insider sale check
EQ_CAP = 40
_DUE_DAYS = 45  # a 13F is due this long after its quarter ends
_REREAD = timedelta(days=7)
NEW_FOR = timedelta(days=7)  # how long a new quarter counts as news


@dataclass(frozen=True)
class Fund:
    name: str
    cik: str


# Pershing Square's holdings have been in its public parent's filing since mid-2026.
FUNDS = (
    Fund("Berkshire Hathaway", "1067983"),
    Fund("Pershing Square", "2026053"),
    Fund("Scion", "1649339"),
    Fund("Bridgewater", "1350694"),
    Fund("Renaissance", "1037389"),
    Fund("Appaloosa", "1656456"),
    Fund("Baupost", "1061768"),
    Fund("Duquesne", "1536411"),
    Fund("Tiger Global", "1167483"),
    Fund("Third Point", "1040273"),
)


def due_quarter(today: date) -> date:
    """The newest quarter whose filing deadline has passed."""
    ends = [date(y, m, d) for y in (today.year - 1, today.year)
            for m, d in ((3, 31), (6, 30), (9, 30), (12, 31))]
    # A deadline on a weekend moves to the next weekday: give it three days' grace.
    return max(e for e in ends if e + timedelta(days=_DUE_DAYS + 3) < today)


def filing_list_url(cik: str) -> str:
    return ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany"
            f"&CIK={int(cik):010d}&type=13F-HR")


def _listed(api: Api) -> dict[str, str]:
    got = api.get("/v1/super-investors")
    data = got.get("data") if isinstance(got, dict) else None
    if not isinstance(data, list):
        raise SourceError("Equibles: the fund list did not come")
    return {x["cik"]: x["asOf"] for x in data
            if isinstance(x, dict) and isinstance(x.get("cik"), str)
            and isinstance(x.get("asOf"), str)}


def _quarter_of(api: Api, fund: Fund, listed: dict[str, str]) -> str:
    if fund.cik in listed:
        return rows.quarter_end(listed[fund.cik]).isoformat()
    got = api.get(f"/v1/institutions/{fund.cik}/summary")
    return rows.quarter_end(got.get("reportDate") if isinstance(got, dict) else None).isoformat()


def update(api: Api, state: dict[str, Any], funds: Sequence[Fund], *, now: datetime) -> None:
    kept: dict[str, Any] = state.setdefault("funds", {})
    try:
        listed = _listed(api)
    except SourceError as exc:
        log.warning("funds: %s", exc)
        return
    for fund in funds:
        rec = kept.setdefault(fund.cik, {})
        try:
            latest = _quarter_of(api, fund, listed)
            rec["latest"] = latest
            rec["checked_at"] = now.isoformat()
            if latest < due_quarter(now.date()).isoformat():
                continue  # it hasn't filed: nothing to read, and nothing to call sold
            had = rec.get("quarter") or {}
            read_at = rec.get("read_at")
            if (had.get("report_date") == latest and read_at
                    and now - datetime.fromisoformat(read_at) < _REREAD):
                continue
            found = rows.activity(api.get(f"/v1/institutions/{fund.cik}/activity",
                                          {"limit": 500}))
            if had and found["report_date"] < had["report_date"]:
                raise rows.BadReply("an older quarter than the one already read")
            # The first reading of a fund isn't news; a quarter that appears later is.
            if had and found["report_date"] > had["report_date"]:
                rec["new_on"] = now.date().isoformat()
            rec["quarter"], rec["read_at"] = found, now.isoformat()
        except Stop as exc:
            log.warning("funds: stopping: %s", exc)
            return
        except (SourceError, rows.BadReply) as exc:
            log.warning("funds: keeping the last copy of %s: %s", fund.name, exc)


def build(state: dict[str, Any], funds: Sequence[Fund], *, now: datetime) -> dict[str, Any]:
    out = []
    due = due_quarter(now.date()).isoformat()
    for fund in funds:
        rec = (state.get("funds") or {}).get(fund.cik) or {}
        latest = rec.get("latest")
        if not latest:
            continue
        card: dict[str, Any] = {"name": fund.name, "url": filing_list_url(fund.cik),
                                "as_of": latest}
        if latest < due:
            card["status"] = "not_filed"
        elif (rec.get("quarter") or {}).get("report_date"):
            card.update(rec["quarter"], status="filed", as_of=rec["quarter"]["report_date"])
            new_on = rec.get("new_on")
            card["new"] = card.get("new", [])
            card["is_news"] = (new_on is not None
                               and now.date() - date.fromisoformat(new_on) < NEW_FOR)
        else:
            continue
        out.append(card)
    if not out:
        raise SourceError("funds: nothing has been read yet")
    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "Equibles",
            "funds": out}


def collect(*, funds: Sequence[Fund] = FUNDS, now: datetime | None = None,
            client: httpx.Client | None = None, state_path: Path = STATE,
            quota_path: Path = QUOTA, key: str | None = None,
            api_options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Look for new filings and return a card for each fund."""
    key = os.environ.get("EQUIBLES_API_KEY", "") if key is None else key
    if not key:
        raise SourceError("funds: EQUIBLES_API_KEY is not set")
    now = now or datetime.now(UTC)
    state, quota = read_state(state_path), read_state(quota_path)
    own = client is None
    client = client or httpx.Client(timeout=30.0, headers={"User-Agent": "SignalHarvester/1.0"})
    try:
        api = Api(name="Equibles", base="https://api.equibles.com",
                  headers={"Authorization": f"Bearer {key}"}, daily_cap=EQ_CAP, state=quota,
                  client=client, **{"now": lambda: now, **(api_options or {})})
        update(api, state, funds, now=now)
        return build(state, funds, now=now)
    finally:
        if own:
            client.close()
        write_state(state_path, state)
        write_state(quota_path, quota)
