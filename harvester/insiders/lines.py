"""Turn filed rows into the few lines worth showing.

One trade reported by related filers counts once. One person's lots on a day are added up.
Purchases at the same price on the same day are one line, as they are usually one company
programme or offering. A firm is never shown as if it were an executive.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

Row = dict[str, Any]
Line = dict[str, Any]

# Words that mark a filer as an organisation. People file as "Surname First Middle".
_FIRM = re.compile(
    r"(?<![A-Za-z])(?:L\.?L\.?C|L\.?L\.?L\.?P|L\.?P|Inc|Corp|Corporation|Co|Company|Ltd|Limited|"
    r"Capital|Partners|Partnership|Holdings?|Holdco|Fund|Management|Trust|Group|AG|S\.?A|"
    r"S\.?R\.?L|N\.?V|B\.?V|PLC|GmbH|A/S|Associates|Ventures|Advisors|Advisers|Investments?|"
    r"Aggregator|Bank|Insurance|Foundation|Enterprises?)(?![A-Za-z])", re.IGNORECASE)


@dataclass(frozen=True)
class Limits:
    """Set on ten filing days in December 2026 to give 3 to 8 lines a day."""

    buy: float = 1_000_000  # one officer or director
    firm_buy: float = 25_000_000  # a firm, or someone who is only a holder over 10%
    sale: float = 50_000_000  # one officer or director, not under an advance plan
    firm_sale: float = 500_000_000
    group_size: int = 3  # officers or directors buying at one company ...
    group_days: int = 30  # ... within this many days
    group_min: float = 100_000  # smaller purchases don't count towards a group
    max_per_day: int = 8


def is_firm(name: str) -> bool:
    return bool(_FIRM.search(name))


def kind(row: Row) -> str:
    """officer, director, holder (a person who only owns over 10%) or firm."""
    if is_firm(row["who"]):
        return "firm"
    if row["officer"]:
        return "officer"
    if row["director"]:
        return "director"
    return "holder"


def role(row: Row) -> str:
    what = kind(row)
    if what == "firm":
        if row["director"] or row["officer"]:
            return "Firm with a board seat"
        return "Firm holding over 10%" if row["ten"] else "Related firm"
    if what == "officer":
        title = row["title"]
        return "Officer" if not title or "remarks" in title.lower() else title
    if what == "director":
        return "Director"
    return "Holder of over 10%" if row["ten"] else "Related holder"


_RANK = {"officer": 0, "director": 1, "holder": 2, "firm": 3}


def _newest(rows: list[Row]) -> Row:
    return max(rows, key=lambda r: (r["filed"], r["accession"]))


def drop_refiled(rows: list[Row]) -> list[Row]:
    """The same person's same lot filed twice: keep the later filing's copy."""
    groups: dict[tuple[Any, ...], list[Row]] = {}
    for r in rows:
        key = (r["cik"], r["ticker"], r["code"], r["traded"], r["shares"], r["price"], r["after"])
        groups.setdefault(key, []).append(r)
    out: list[Row] = []
    for same in groups.values():
        last = _newest(same)["accession"]
        out.extend(r for r in same if r["accession"] == last)
    return out


def drop_transfers(rows: list[Row]) -> list[Row]:
    """Leave out what one person both bought and sold, same company, day and price.

    That is shares moving between their own holdings, such as into a family trust, filed
    as a sale and a purchase. Both sides go, even when the sizes differ: the rest of the
    other side may be in another filing or under a relative's name, so what is left over
    would not be an honest market trade either. Their trades at other prices stay.
    """
    def key(r: Row) -> tuple[Any, ...]:
        return r["cik"], r["ticker"], r["traded"], round(r["price"], 4)

    sides: dict[tuple[Any, ...], set[str]] = {}
    for r in rows:
        sides.setdefault(key(r), set()).add(r["code"])
    return [r for r in rows if len(sides[key(r)]) == 1]


def drop_joint(rows: list[Row]) -> list[Row]:
    """One trade reported by several related filers, kept once, under a person when there is one.

    Related copies agree on company, day, shares, price and the holding left afterwards, and
    the source flags them or at least one is an indirect holding. Two people who each bought
    the same number of shares directly are two trades.
    """
    groups: dict[tuple[Any, ...], list[Row]] = {}
    for r in rows:
        key = (r["ticker"], r["code"], r["traded"], r["shares"], r["price"], r["after"])
        groups.setdefault(key, []).append(r)
    out: list[Row] = []
    for same in groups.values():
        ciks = {r["cik"] for r in same}
        related = any(r["joint"] or r["direct"] == "I" for r in same)
        if len(ciks) == 1 or not related or same[0]["after"] is None and not any(r["joint"] for r in same):
            out.extend(same)
            continue
        keep = min(same, key=lambda r: (_RANK[kind(r)], r["joint"], r["cik"]))["cik"]
        others = sorted({r["who"] for r in same if r["cik"] != keep})
        out.extend({**r, "also": others} for r in same if r["cik"] == keep)
    return out


def by_person(rows: list[Row]) -> list[Line]:
    """One line for each person, company, direction and trade day."""
    groups: dict[tuple[Any, ...], list[Row]] = {}
    for r in drop_joint(drop_refiled(rows)):
        groups.setdefault((r["ticker"], r["code"], r["traded"], r["cik"]), []).append(r)
    out = []
    for lots in groups.values():
        last = _newest(lots)
        shares = sum(r["shares"] for r in lots)
        value = sum(r["shares"] * r["price"] for r in lots)
        out.append({
            "code": last["code"], "ticker": last["ticker"], "company": last["company"],
            "who": last["who"], "role": role(last), "kind": kind(last),
            "value": round(value, 2), "shares": round(shares, 4), "price": round(value / shares, 4),
            "traded": last["traded"], "filed": last["filed"], "url": last["url"],
            "ciks": [last["cik"]], "people": 1,
            "also": sorted({n for r in lots for n in r.get("also", [])}),
        })
    return out


def merge_same_price(lines: list[Line]) -> list[Line]:
    """Purchases at the same price on the same day become one line."""
    groups: dict[tuple[Any, ...], list[Line]] = {}
    out: list[Line] = []
    for line in lines:
        if line["code"] == "P":
            groups.setdefault((line["ticker"], line["traded"], line["price"]), []).append(line)
        else:
            out.append(line)
    for same in groups.values():
        same.sort(key=lambda x: (_RANK[x["kind"]], -x["value"], x["who"]))
        lead = same[0]
        if len(same) == 1:
            out.append(lead)
            continue
        out.append({
            **lead,
            "value": round(sum(x["value"] for x in same), 2),
            "shares": round(sum(x["shares"] for x in same), 4),
            "filed": max(x["filed"] for x in same),
            "ciks": [c for x in same for c in x["ciks"]],
            "people": len(same),
        })
    return out


def merge_days(lines: list[Line]) -> list[Line]:
    """What the same buyer or seller did at one company, filed on the same day, as one line."""
    groups: dict[tuple[Any, ...], list[Line]] = {}
    for x in lines:
        key = (x["ticker"], x["code"], x["filed"], frozenset(x["ciks"]))
        groups.setdefault(key, []).append(x)
    out = []
    for same in groups.values():
        same.sort(key=lambda x: x["traded"])
        value, shares = sum(x["value"] for x in same), sum(x["shares"] for x in same)
        out.append({
            **same[-1],
            "value": round(value, 2), "shares": round(shares, 4),
            "price": round(value / shares, 4), "since": same[0]["traded"],
            "also": sorted({n for x in same for n in x["also"]}),
        })
    return out


def amended_candidates(rows: list[Row]) -> list[str]:
    """Filings that may correct an earlier one and are worth asking the source about.

    The source marks most originals superseded and stops sending them, but not all. A later
    filing by the same person for the same company, trade day and direction is either a
    correction or a second report, and only the filing's own type says which.
    """
    seen: dict[tuple[Any, ...], dict[str, str]] = {}
    for r in rows:
        key = (r["cik"], r["ticker"], r["code"], r["traded"])
        seen.setdefault(key, {})[r["accession"]] = r["filed"]
    later: set[str] = set()
    for filings in seen.values():
        first = min(filings.values())
        later.update(a for a, filed in filings.items() if filed > first)
    return sorted(later)


def drop_amended(rows: list[Row], amendments: set[str]) -> list[Row]:
    """Where a later filing is a correction, its rows stand in place of the earlier ones."""
    newest: dict[tuple[Any, ...], tuple[str, str]] = {}
    for r in rows:
        if r["accession"] in amendments:
            key = (r["cik"], r["ticker"], r["code"], r["traded"])
            newest[key] = max(newest.get(key, ("", "")), (r["filed"], r["accession"]))
    out = []
    for r in rows:
        cut = newest.get((r["cik"], r["ticker"], r["code"], r["traded"]))
        if cut and r["filed"] < cut[0]:
            continue
        out.append(r)
    return out


def groups_on(purchases: list[Line], day: str, limits: Limits) -> list[Line]:
    """Companies where enough officers and directors have bought, as of a filing day.

    A company is listed on a day only when a purchase filed that day is one of those counted.
    """
    since = (date.fromisoformat(day) - timedelta(days=limits.group_days)).isoformat()
    companies: dict[str, list[Line]] = {}
    for x in purchases:
        if (x["kind"] in ("officer", "director") and x["filed"] <= day and x["traded"] >= since
                and x["value"] >= limits.group_min):
            companies.setdefault(x["ticker"], []).append(x)
    out = []
    for ticker, bought in companies.items():
        seen: set[str] = set()
        buyers = 0
        # A programme line is one buyer; a person who buys twice is still one.
        for x in sorted(bought, key=lambda x: (x["traded"], x["filed"], x["who"])):
            if not seen & set(x["ciks"]):
                buyers += 1
            seen |= set(x["ciks"])
        if buyers < limits.group_size or not any(x["filed"] == day for x in bought):
            continue
        newest = max(bought, key=lambda x: (x["filed"], x["traded"], x["value"]))
        out.append({
            "type": "group", "code": "P", "ticker": ticker, "company": newest["company"],
            "people": buyers, "value": round(sum(x["value"] for x in bought), 2),
            "traded": max(x["traded"] for x in bought),
            "since": min(x["traded"] for x in bought),
            "filed": day, "url": newest["url"],
            "names": list(dict.fromkeys(f"{x['who']} ({x['role']})" for x in
                                        sorted(bought, key=lambda x: -x["value"])))[:8],
        })
    return out


def _worth_showing(x: Line, limits: Limits) -> bool:
    insider = x["kind"] in ("officer", "director")
    if x["code"] == "P":
        return x["value"] >= (limits.buy if insider else limits.firm_buy)
    return x["value"] >= (limits.sale if insider else limits.firm_sale)


def day_lines(rows: list[Row], day: str, limits: Limits) -> tuple[list[Line], int]:
    """What to show for one filing day, best first, and how many passed before the cap."""
    every = merge_same_price(by_person([r for r in drop_transfers(rows) if r["filed"] <= day]))
    groups = groups_on([x for x in every if x["code"] == "P"], day, limits)
    grouped = {g["ticker"] for g in groups}
    found: list[Line] = list(groups)
    for x in merge_days(every):
        if x["filed"] != day or not _worth_showing(x, limits):
            continue
        if x["code"] == "P" and x["ticker"] in grouped and x["kind"] in ("officer", "director"):
            continue
        found.append({**x, "type": "buy" if x["code"] == "P" else "sale"})

    def order(x: Line) -> tuple[int, float]:
        insider = x["type"] != "group" and x["kind"] in ("officer", "director")
        place = {"group": 0, "buy": 1 if insider else 2, "sale": 3 if insider else 4}
        return place[x["type"]], -x["value"]

    found.sort(key=order)
    return [{k: v for k, v in x.items() if k not in ("ciks", "code")}
            for x in found[:limits.max_per_day]], len(found)
