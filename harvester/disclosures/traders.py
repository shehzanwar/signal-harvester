"""Who traded the most, and in what: traders.json for the private site.

Worked out from what the three nightly reads have saved; nothing is fetched here. A total
is the bottom of each reported range, added up over the House and Senate trades made since
`from`, so it is "at least". Buys and sells both add, a partial sale too; an
exchange or a line with no amount adds nothing. Only shares, options and funds bought on a
market count (market.py); the rest stays on the person's screen, marked. Amended reports
are settled first. The executive branch has no place in the order. The President is shown
apart, with larger trades only; other officials come forward only when the owner asks.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from harvester.config import ProfileConfig, TopTradersConfig
from harvester.disclosures import cabinet, common, market, senate
from harvester.house import fetch as house
from harvester.saves import live_taps
from harvester.store.db import Database

PRESIDENT = "President of the United States"
_OPTIONS = {"OP", "Stock Option"}
_FUNDS = re.compile(r"\b(?:ETF|fund|index|trust shares|iShares|SPDR|Vanguard)\b", re.I)
_TAIL = re.compile(
    r"\s*(?:-\s*)?\b(?:class [a-z]\b)?\s*(?:common stock|common shares|ordinary shares|"
    r"american depositary shares?|shares of beneficial interest)\b.*$", re.I)
_CORPORATE = re.compile(r"\b(?:the|inc|incorporated|corp|corporation|company|co|ltd|limited|plc)\b\.?")
_PIN_ACTIONS = {"show_trader": "show", "hide_trader": "hide", "reset_trader": ""}


@dataclass
class Person:
    id: str
    chamber: str
    last: str
    given: str
    name: str = ""
    party: str = ""
    state: str = ""
    ids: set[str] = field(default_factory=set)
    filings: list[dict[str, Any]] = field(default_factory=list)  # settled, oldest first


def floor_of(amount: str) -> int:
    """The least a reported range can be: "$1,001 - $15,000" is 1001."""
    found = re.search(r"\$\s*([\d,]+)", amount)
    if not found:
        return 0
    value = int(found.group(1).replace(",", "") or 0)
    return value + 1 if amount.lower().startswith("over") else value


def months_back(today: date, months: int) -> date:
    month = today.year * 12 + today.month - 1 - months
    year, month = divmod(month, 12)
    for day in (today.day, 30, 29, 28):
        try:
            return date(year, month + 1, day)
        except ValueError:
            continue
    raise AssertionError("every month has 28 days")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z]+", "-", text.lower()).strip("-")


def _bare(last: str) -> str:
    return re.sub(r",?\s+(?:Jr\.?|Sr\.?|II|III|IV)$", "", last).strip()


def tidy_name(name: str) -> str:
    """A filer's name without a degree after it or a word said twice, both seen in the
    House index ("Neal Patrick MD, Facs Dunn", "Scott Scott Franklin"), or a stray comma."""
    name = re.sub(r"\b(?:MD|FACS|PhD)\b\.?,?", "", name, flags=re.I)
    name = re.sub(r"\b(\w+)( \1\b)+", r"\1", " ".join(name.split()), flags=re.I)
    return name.strip(" ,")


def _public(f: Mapping[str, Any]) -> str:
    return str(f.get("public") or f["filed"])


# ── what was read ─────────────────────────────────────────────────────────────

def covered_from(state: Mapping[str, Any]) -> str:
    """The date from which every listed filing has been read."""
    filings = state.get("filings", {}).values()
    horizon = str(state.get("horizon") or min((_public(f) for f in filings), default="9999-12-31"))
    waiting = [_public(f) for f in filings if f["status"] == "pending"]
    if not waiting:
        return horizon
    # The catch-up reads newest first, so what is read reaches back to here.
    return max(horizon, (date.fromisoformat(max(waiting)) + timedelta(days=1)).isoformat())


def _house_filings(state: Mapping[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    roster = state.get("roster") or {}
    for f in house.settle([x for x in state["filings"].values() if x["status"] != "pending"]):
        party = house._party(roster, f["state"], f["last"])
        yield f"house:{f['state']}:{_slug(_bare(f['last']))}", {**f, "party": party}


def _settled(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return common.settle([x for x in state["filings"].values() if x["status"] != "pending"])


def people(states: Mapping[str, Mapping[str, Any]], start: str) -> list[Person]:
    """One Person per filer, with the trades made on or after `start`.

    Every report of such a trade was filed on or after that day too, so having read those
    is having read them all. An amendment can restate trades from years before; they are
    not part of the window.
    """
    found: dict[str, Person] = {}

    def add(key: str, chamber: str, f: Mapping[str, Any], last: str, given: str) -> None:
        if _public(f) < start:
            return
        who = found.get(key)
        if who is None:
            who = found[key] = Person(key, chamber, _slug(_bare(last)), _slug(given), ids={key})
        who.filings.append({**f, "lines": [x for x in f["lines"] if x["traded"] >= start]})

    if "house" in states:
        for key, f in _house_filings(states["house"]):
            add(key, "house", f, f["last"], f["member"].split()[0])
    if "senate" in states:
        for f in _settled(states["senate"]):
            given = f["member"].split()[0]
            # One senator per state and surname; without a state, the given name tells them apart.
            key = f"senate:{f.get('state') or _slug(given)}:{_slug(_bare(f['last']))}"
            add(key, "senate", f, f["last"], given)
    if "exec" in states:
        for f in states["exec"]["filings"].values():  # Open Cabinet has settled amendments
            add(f"exec:{_slug(f['member'])}", "exec", f, f["member"].split()[-1], f["member"].split()[0])
    for who in found.values():
        who.filings.sort(key=lambda f: (_public(f), str(f["id"])))
        newest = who.filings[-1]
        who.name, who.party = tidy_name(str(newest["member"])), str(newest.get("party") or "")
        who.state = str(newest.get("state") or "")[:2]
    _join_chambers(found)
    return list(found.values())


def _join_chambers(found: dict[str, Person]) -> None:
    """A representative who became a senator is one person: same state, surname and first name."""
    for key, senator in list(found.items()):
        if senator.chamber != "senate" or not senator.state:
            continue
        for other_key, other in list(found.items()):
            if (other.chamber == "house" and other.state == senator.state
                    and other.last == senator.last and other.given == senator.given):
                senator.filings = sorted(senator.filings + other.filings,
                                         key=lambda f: (_public(f), str(f["id"])))
                senator.ids |= other.ids
                del found[other_key]


# ── companies ─────────────────────────────────────────────────────────────────

def short_name(asset: str) -> str:
    """"Apple Inc. - Common Stock" as "Apple Inc."."""
    return _TAIL.sub("", asset).strip(" -,") or asset


def _name_key(asset: str) -> str:
    text = re.sub(r"\([^)]*\)", " ", short_name(asset).lower())
    return re.sub(r"[^a-z0-9]+", " ", _CORPORATE.sub(" ", text)).strip() or asset.lower()


def tickers_by_name(lines: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """So a line filed without a ticker joins the same company's lines that have one."""
    seen: dict[str, Counter[str]] = {}
    for x in lines:
        if x.get("ticker"):
            seen.setdefault(_name_key(x["asset"]), Counter())[x["ticker"].upper()] += 1
    return {name: found.most_common(1)[0][0] for name, found in seen.items()}


def company_of(line: Mapping[str, Any], known: Mapping[str, str]) -> str:
    ticker = (line.get("ticker") or "").upper() or known.get(_name_key(line["asset"]), "")
    return ticker or "name:" + _name_key(line["asset"])


def counted(line: Mapping[str, Any]) -> bool:
    return not market.why_not(line)


# ── one person ────────────────────────────────────────────────────────────────

def trade_of(line: Mapping[str, Any], f: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "action": line["action"], "partial": bool(line.get("partial")),
        "option": line.get("kind") in _OPTIONS, "amount": line["amount"], "traded": line["traded"],
        "days": line.get("days"), "late": bool(line.get("late", (line.get("days") or 0) > 45)),
        "owner": line.get("owner", ""), "note": line.get("note", ""),
        "public": _public(f), "url": f["url"],
    }


def _adds(line: Mapping[str, Any]) -> int:
    return floor_of(line["amount"]) if line["action"] in ("buy", "sell") else 0


def describe(who: Person, known: Mapping[str, str], names: Mapping[str, str],
             new_from: str, conf: TopTradersConfig) -> dict[str, Any]:
    """The person's totals, companies, recent large trades and what isn't counted."""
    role = str(who.filings[-1].get("role") or "")
    president = who.chamber == "exec" and role == PRESIDENT
    new_min = conf.president_min if president else conf.new_min
    companies: dict[str, dict[str, Any]] = {}
    new: list[dict[str, Any]] = []
    uncounted: list[dict[str, Any]] = []
    total = trades = smaller = 0
    unread = sum(1 for f in who.filings if f["status"] != "typed")
    largest: dict[str, Any] | None = None
    for f in who.filings:
        dated = not f.get("undated")
        lots: dict[tuple[str, str, bool], dict[str, Any]] = {}
        if f["status"] != "typed" and _public(f) >= new_from:
            new.append({"public": _public(f), "url": f["url"], "report": True})
        for line in f["lines"]:
            why = market.why_not(line)
            if why:
                # The President's reports run to hundreds of bonds: the large ones are named.
                # A line that couldn't be placed is named whatever its size.
                if president and why != market.UNPLACED and floor_of(line["amount"]) < new_min:
                    smaller += 1
                else:
                    uncounted.append({**trade_of(line, f), "name": short_name(line["asset"]), "why": why})
                continue
            key = company_of(line, known)
            ticker = None if key.startswith("name:") else key
            amount = _adds(line)
            moved = line["action"] in ("buy", "sell")
            if moved:
                total, trades = total + amount, trades + 1
                if largest is None or amount > floor_of(largest["amount"]):
                    largest = {"amount": line["amount"], "name": names[key], "ticker": ticker}
            option = line.get("kind") in _OPTIONS
            lot = lots.setdefault((key, line["action"], option), {
                "public": _public(f) if dated else "", "url": f["url"], "name": names[key], "ticker": ticker,
                "action": line["action"], "option": option, "total": 0, "lines": [],
            })
            lot["total"] += amount
            lot["lines"].append(line)
        for (key, action, _), lot in lots.items():
            lines = lot.pop("lines")
            if president and lot["total"] < new_min:
                smaller += len(lines)
                continue
            entry = companies.setdefault(
                key, {"name": names[key], "ticker": lot["ticker"], "total": 0, "trades": []})
            entry["total"] += lot["total"]
            entry["trades"] += [trade_of(line, f) for line in lines]
            if action != "exchange" and dated and lot["public"] >= new_from and lot["total"] >= new_min:
                owners = {line.get("owner", "") for line in lines}
                new.append({**lot, "lots": len(lines), "owner": owners.pop() if len(owners) == 1 else "",
                            "first": min(x["traded"] for x in lines), "last": max(x["traded"] for x in lines)})
    for entry in companies.values():
        entry["trades"].sort(key=lambda t: (t["traded"], t["public"]), reverse=True)
    uncounted.sort(key=lambda t: (-floor_of(t["amount"]), t["name"], t["traded"]))
    ranked = who.chamber != "exec"
    return {
        "id": who.id, "ids": sorted(who.ids), "chamber": who.chamber, "name": who.name,
        "party": who.party, "state": who.state, "role": role, "president": president,
        "total": total if ranked or president else None, "trades": trades,
        "uncounted": uncounted, "smaller": smaller,
        "largest": largest if ranked or president else None, "latest": _public(who.filings[-1]),
        "unread": unread,
        "companies": sorted(companies.values(), key=lambda c: (-c["total"], c["name"])),
        "new": sorted(new, key=lambda n: (n["public"], n.get("total", 0)), reverse=True),
        "reports": [f"{who.chamber}:{f['id']}" for f in who.filings],
    }


# ── several members, one company ──────────────────────────────────────────────

def together(everyone: Iterable[Person], known: Mapping[str, str], names: Mapping[str, str],
             traded_from: str, members: int, limit: int) -> list[dict[str, Any]]:
    """Companies that several members of Congress bought, or sold, lately. Shares only:
    an option can be a bet either way, and a fund isn't a company."""
    seen: dict[tuple[str, str], dict[str, str]] = {}
    for who in everyone:
        if who.chamber == "exec":
            continue
        for f in who.filings:
            for line in f["lines"]:
                if (not counted(line) or line["action"] not in ("buy", "sell") or line["traded"] < traded_from
                        or line.get("kind") in _OPTIONS | {"EF", "ET", "MF"} or _FUNDS.search(line["asset"])):
                    continue
                when = seen.setdefault((company_of(line, known), line["action"]), {})
                when[who.id] = max(line["traded"], when.get(who.id, ""))
    found = [
        {"name": names[key], "ticker": None if key.startswith("name:") else key, "action": action,
         "members": len(when), "latest": max(when.values())}
        for (key, action), when in seen.items() if len(when) >= members
    ]
    return sorted(found, key=lambda c: (c["members"], c["latest"], c["name"]), reverse=True)[:limit]


# ── the file ──────────────────────────────────────────────────────────────────

def build(cfg: ProfileConfig, states: Mapping[str, Mapping[str, Any]], now: datetime,
          pins: Mapping[str, str], pulled_at: str | None) -> dict[str, Any]:
    conf = cfg.top_traders
    today = now.date()
    since = months_back(today, conf.months).isoformat()
    congress = [covered_from(states[k]) for k in ("house", "senate") if k in states]
    start = max([since, *congress])
    everyone = people(states, start)
    lines = [x for who in everyone for f in who.filings for x in f["lines"]]
    known = tickers_by_name(lines)
    spelled: dict[str, Counter[str]] = {}
    for x in lines:
        spelled.setdefault(company_of(x, known), Counter())[short_name(x["asset"])] += 1
    # The commonest spelling, one not all in capitals where there is one.
    names = {key: max(c.items(), key=lambda i: (not i[0].isupper(), i[1], -len(i[0]), i[0]))[0]
             for key, c in spelled.items()}
    new_from = (today - timedelta(days=conf.new_days)).isoformat()
    described = [describe(who, known, names, new_from, conf) for who in everyone]
    described.sort(key=lambda p: (p["total"] is None, -(p["total"] or 0), -p["trades"], p["name"]))
    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "since": since, "from": start, "complete": bool(congress) and start <= since,
        "sources": [k for k in ("house", "senate", "exec") if k in states],
        "count": conf.count, "new_lines": conf.new_lines,
        "president_new_lines": conf.president_new_lines, "president_min": conf.president_min,
        "exec_as_of": str(states.get("exec", {}).get("as_of") or ""),
        "pins": dict(pins), "pulled_at": pulled_at,
        "together": together(everyone, known, names,
                             (today - timedelta(days=conf.together_days)).isoformat(),
                             conf.together_members, conf.together_lines),
        "people": described,
    }


def read_pins(cfg: ProfileConfig) -> tuple[dict[str, str], str | None]:
    """The owner's "Always show" and "Hide" taps, as the PC has pulled them."""
    db = Database.from_config(cfg)
    db.init_schema()
    with db._conn() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT id, article_id, action, value, created_at, pulled_at FROM feedback"
            " WHERE action IN ('show_trader', 'hide_trader', 'reset_trader', 'undo')")]
        pulled_at = con.execute("SELECT MAX(pulled_at) FROM feedback").fetchone()[0]
    pins: dict[str, str] = {}
    for tap in live_taps(rows):
        if tap["action"] in _PIN_ACTIONS and tap["value"]:
            pins[tap["value"]] = _PIN_ACTIONS[tap["action"]]
    return {key: pin for key, pin in pins.items() if pin}, pulled_at


def write(cfg: ProfileConfig, data_dir: Path, *, now: datetime | None = None,
          paths: Mapping[str, Path] | None = None) -> dict[str, Any] | None:
    """Add traders.json to a private export, from whichever sources are switched on."""
    paths = paths or {"house": house.STATE, "senate": senate.STATE, "exec": cabinet.STATE}
    on = {"house": cfg.house_trades.enabled, "senate": cfg.senate_trades.enabled,
          "exec": cfg.oge_trades.enabled}
    states = {}
    for key, enabled in on.items():
        state = common.read_state(paths[key]) if enabled else None
        if state and state["filings"]:
            states[key] = state
    if not states:
        return None
    pins, pulled_at = read_pins(cfg)
    found = build(cfg, states, now or datetime.now(UTC), pins, pulled_at)
    (data_dir / "traders.json").write_text(
        json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return found
