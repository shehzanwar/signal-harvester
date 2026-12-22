"""Check every field of a fund's quarterly changes before any of it is used."""
from __future__ import annotations

from datetime import date
from typing import Any

from harvester.insiders.names import capitals

BUCKETS = {"initiated": "new", "increased": "added", "reduced": "cut", "exited": "sold"}
_TYPES = ("Common", "Put", "Call", "Principal")
_QUARTER_ENDS = {(3, 31), (6, 30), (9, 30), (12, 31)}
_PER_LIST = 25  # the largest moves kept in each list; the true count is kept beside them


class BadReply(ValueError):
    """The reply can't be trusted, so the last good copy stays."""


def quarter_end(value: Any) -> date:
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise BadReply(f"not a date: {value!r}") from None
    if (day.month, day.day) not in _QUARTER_ENDS:
        raise BadReply(f"not a quarter's last day: {value}")
    return day


def _count(row: dict[str, Any], key: str) -> int:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BadReply(key)
    return value


def _position(row: Any, bucket: str) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise BadReply("row")
    now, before = _count(row, "currentShares"), _count(row, "previousShares")
    fits = {"initiated": before == 0 < now, "exited": now == 0 < before,
            "increased": now > before > 0, "reduced": before > now > 0}
    if not fits[bucket]:
        raise BadReply(f"{bucket} with {before} then {now} shares")
    kind, company = row.get("positionType"), row.get("company")
    if kind not in _TYPES or not isinstance(company, str) or not 0 < len(company.strip()) <= 200:
        raise BadReply("positionType or company")
    ticker = row.get("ticker")
    move = row.get("deltaValue")
    return {
        "company": capitals(company.strip(), ticker if isinstance(ticker, str) else ""),
        "ticker": ticker if isinstance(ticker, str) and len(ticker) <= 12 else "",
        # Put and Call are options, counted as the shares under them; Principal is debt in USD.
        "kind": {"Common": "shares", "Put": "put", "Call": "call", "Principal": "debt"}[kind],
        "now": now, "before": before,
        "change_pct": None if not before else round((now - before) / before * 100, 1),
        "_size": abs(move) if isinstance(move, (int, float)) else 0,
    }


def activity(reply: Any) -> dict[str, Any]:
    """One fund's quarter: the dates, and what it bought, added to, cut and sold."""
    if not isinstance(reply, dict):
        raise BadReply("not an object")
    report = quarter_end(reply.get("reportDate"))
    previous = quarter_end(reply.get("previousReportDate"))
    if previous >= report:
        raise BadReply("quarters out of order")
    out: dict[str, Any] = {"report_date": report.isoformat(),
                           "previous_date": previous.isoformat(), "totals": {}}
    for bucket, label in BUCKETS.items():
        found = reply.get(bucket)
        total = reply.get(f"{bucket}Total")
        if not isinstance(found, list) or not isinstance(total, int) or total < len(found):
            raise BadReply(bucket)
        kept = sorted((_position(r, bucket) for r in found), key=lambda p: -p["_size"])
        out[label] = [{k: v for k, v in p.items() if k != "_size"} for p in kept[:_PER_LIST]]
        out["totals"][label] = total
    totals = out["totals"]
    # An unfinished or replaced filing shows up as everything sold and nothing else.
    if totals["sold"] > 5 and not (totals["new"] or totals["added"] or totals["cut"]):
        raise BadReply("everything sold and nothing else: the filing looks incomplete")
    return out
