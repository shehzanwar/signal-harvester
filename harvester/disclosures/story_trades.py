"""Which stories are about a company the Markets page shows a trade in: story_trades.json.

Worked out from files the export has already written; nothing is fetched. A story matches a
company only when the company is in the story's own list of names *and* its name is in the
headline as a whole word. Who counts: the President and the top ten, as the Markets page
picks them, and every company insider line. All matching is here; the app only shows it.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from harvester.disclosures import cabinet, market
from harvester.disclosures.traders import floor_of, short_name, tidy_name, trade_of

log = logging.getLogger(__name__)

NAME = "story_trades.json"
# A top trader counts with this much in one company; the President with president_min.
MIN_AMOUNT = 50_001
# By the day a trade became public, not the day it was made.
DAYS = 90
# Lines in the whole block; the rest is "and N more".
LINES = 3

# Names a headline uses that the filings don't. The first is the one shown.
ALIASES = {
    "AMZN": ("Amazon", "Amazon.com"),
    "COST": ("Costco",),
    "DIS": ("Disney",),
    "EL": ("Estée Lauder",),
    "FLG": ("Flagstar",),
    "GOOGL": ("Google", "Alphabet"),
    "GS": ("Goldman Sachs",),
    "HOOD": ("Robinhood",),
    "IBM": ("IBM",),
    "JMIA": ("Jumia",),
    "JPM": ("JPMorgan", "JP Morgan"),
    "LMT": ("Lockheed Martin", "Lockheed"),
    "MCD": ("McDonald's", "McDonalds"),
    "META": ("Meta", "Meta Platforms", "Facebook"),
    "MRSH": ("Marsh McLennan",),
    "SIRI": ("SiriusXM", "Sirius XM"),
    "SKYD": ("Paramount", "Skydance", "Paramount Skydance"),
    "WBD": ("Warner Bros", "Warner Bros. Discovery"),
    "XOM": ("Exxon", "ExxonMobil", "Exxon Mobil"),
}
# Other share classes of one company, so its own name doesn't fit two tickers.
_SAME = {"GOOG": "GOOGL", "BRK.A": "BRK.B", "BRK-A": "BRK.B", "BRK-B": "BRK.B",
         "FOX": "FOXA", "NWS": "NWSA"}
# One-word names that are mostly something else (a film, a bird, a style guide). They
# match only with the legal ending, as in "Tron Inc".
_NOT_ALONE = {"apa", "crane", "marsh", "news", "noble", "ptc", "tron", "waters"}
_FUND = re.compile(r"\b(?:ETF|fund|index|iShares|SPDR|Vanguard|ProShares|Direxion|QQQ|trust shares)\b", re.I)
_ENDING = re.compile(
    r"(?:,\s*|\s+)(?:&\s*co|and company|incorporated|inc|corporation|corp|company|co|limited|ltd|"
    r"l\.?l\.?c|l\.?p|public limited|public ltd|public|plc|n\.?v|s\.?a|ag|se|national association|"
    r"class [a-c]|cl [a-c]|series [a-c]|common stock|common shares|ordinary shares?)\.?\s*$", re.I)


def legal_free(name: str) -> str:
    """"The Walt Disney Company" as "Walt Disney": only legal endings are removed."""
    text = " ".join(re.sub(r"\([^)]*\)", " ", short_name(name)).split())
    text = re.sub(r"^the\s+", "", text, flags=re.I)
    while (cut := _ENDING.sub("", text).strip(" ,-&")) and cut != text:
        text = cut
    return text


def norm(text: str) -> str:
    """Lower case, no accents, no possessive 's, words apart by one space."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode() if not text.isascii() \
        else text
    text = re.sub(r"['`]s\b", "", text.lower())
    return " ".join(re.sub(r"[^a-z0-9&]+", " ", text).split())


def _plain(text: str) -> str:
    # A curly apostrophe would be lost with the accents, before "'s" is seen.
    return norm(text.replace("’", "'"))


def _key(name: str) -> str:
    """The words a name is looked for by, or "" when it can't be told from something else."""
    key = _plain(legal_free(name))
    if key not in _NOT_ALONE:
        return key if len(key) > 1 else ""
    full = _plain(name)
    return full if full != key else ""


def _ticker(ticker: str) -> str:
    return _SAME.get(ticker.upper(), ticker.upper())


class Companies:
    """Names to tickers, from the filings and the short list above."""

    def __init__(self, named: Iterable[tuple[str, str]]) -> None:
        seen: dict[str, list[str]] = {}
        for ticker, name in named:
            seen.setdefault(_ticker(ticker), []).append(name)
        self.funds = {t for t, names in seen.items() if any(_FUND.search(n) for n in names)}
        index: dict[str, set[str]] = {}
        self.shown: dict[str, str] = {}
        for ticker, names in seen.items():
            aliases = ALIASES.get(ticker, ())
            self.shown[ticker] = aliases[0] if aliases else min(
                (legal_free(n) for n in names), key=lambda n: (n.isupper(), len(n), n))
            for name in (*names, *aliases):
                if key := _key(name):
                    index.setdefault(key, set()).add(ticker)
        # A name that fits two companies finds neither.
        self.index = {k: next(iter(t)) for k, t in index.items() if len(t) == 1 and not t <= self.funds}

    def of_names(self, names: Iterable[str]) -> set[str]:
        return {self.index[k] for n in names if (k := _key(n)) in self.index}

    def in_headline(self, title: str) -> set[str]:
        words = f" {_plain(title)} "
        return {ticker for key, ticker in self.index.items() if f" {key} " in words}

    def match(self, title: str, entities: Iterable[str]) -> set[str]:
        return self.of_names(entities) & self.in_headline(title)


# ── who traded ────────────────────────────────────────────────────────────────

def chosen(file: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The President and the top ten, as the Markets page picks them (shown() in traders.ts)."""
    pins = file.get("pins") or {}

    def hidden(p: Mapping[str, Any]) -> bool:
        return next((pins[i] for i in (p["id"], *p["ids"]) if pins.get(i)), None) == "hide"

    people = [p for p in file["people"] if not hidden(p)]
    top = [p for p in people if p["chamber"] != "exec" and p["trades"] > 0][:file["count"]]
    president = next((p for p in people if p["president"]), None)
    return ([president] if president else []) + top


def _side(actions: set[str]) -> str:
    return "both" if len(actions) > 1 else next(iter(actions))


def _span(days: Iterable[str]) -> list[str]:
    found = sorted(days)
    return [found[0], found[-1]]


def _every_trade(oge: Mapping[str, Any] | None, who: str, companies: Companies,
                 since: str, until: str) -> dict[str, list[dict[str, Any]]] | None:
    """All the President's counted buys and sales by company, shaped as traders.json has them.

    The Markets data lists only the reports' large lots, which can hold small trades and leave
    others out, so his lines are described from the whole list. None when that can't be read:
    no file, or a report cut short.
    """
    if oge is None:
        return None
    found: dict[str, list[dict[str, Any]]] = {}
    for f in oge["filings"]:
        public = str(f.get("public") or f["filed"])
        if tidy_name(f["member"]) != who or not since <= public <= until:
            continue
        if f["total"] > len(f["lines"]):
            return None
        for line in f["lines"]:
            # Without a posting date it isn't known when it became public.
            if line["action"] not in ("buy", "sell") or line["days"] is None or market.why_not(line):
                continue
            ticker = _ticker(line["ticker"]) if line.get("ticker") \
                else companies.index.get(_key(line["asset"]), "")
            found.setdefault(ticker, []).append(trade_of(line, f))
    return found


def _largest(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """The biggest of several trades, the newest where two ranges start the same."""
    t = max(trades, key=lambda t: (floor_of(t["amount"]), t["public"], t["traded"]))
    return {"action": t["action"], "option": t["option"], "amount": t["amount"]}


def trader_lines(file: Mapping[str, Any], oge: Mapping[str, Any] | None, companies: Companies,
                 today: date) -> dict[str, list[dict[str, Any]]]:
    """One line for each person and company that passes the limit."""
    since = (today - timedelta(days=DAYS)).isoformat()
    out: dict[str, list[dict[str, Any]]] = {}
    for person in chosen(file):
        president, is_exec = person["president"], person["chamber"] == "exec"
        every = _every_trade(oge, person["name"], companies, since, today.isoformat()) if president else {}
        if every is None:
            log.warning("story_trades: the President's full list can't be read; left out")
            continue
        mine: dict[str, list[dict[str, Any]]] = {}
        for company in person["companies"]:
            ticker = _ticker(company["ticker"] or "")
            if not ticker or ticker in companies.funds:
                continue
            mine.setdefault(ticker, []).extend(
                t for t in company["trades"]
                # Without a posting date it isn't known when it became public.
                if t["action"] in ("buy", "sell") and since <= t["public"] <= today.isoformat()
                and not (is_exec and t["days"] is None))
        for ticker, trades in mine.items():
            total = sum(floor_of(t["amount"]) for t in trades)
            if not trades or total < (file["president_min"] if president else MIN_AMOUNT):
                continue
            if president and not (trades := every.get(ticker, [])):
                continue
            total = sum(floor_of(t["amount"]) for t in trades)
            actions = {t["action"] for t in trades}
            options = sum(1 for t in trades if t["option"])
            newest = max(trades, key=lambda t: (t["public"], t["traded"], floor_of(t["amount"])))
            one = trades[0] if len(trades) == 1 else None
            out.setdefault(ticker, []).append({
                "kind": "trader", "company": companies.shown[ticker], "who": person["name"],
                "president": president, "count": len(trades), "side": _side(actions),
                "options": "none" if not options else "all" if options == len(trades) else "some",
                "amount": one["amount"] if one else "", "partial": bool(one and one["partial"]),
                "traded": _span(t["traded"] for t in trades),
                "reported": _span(t["public"] for t in trades), "url": newest["url"],
                "largest": None if one else _largest(trades),
                # One trade keeps the filing's own note (a "sale" can be a merger paying out);
                # several keep only the warning that a scan wasn't fully confirmed.
                "note": one["note"] if one else next(
                    (t["note"] for t in trades if t["note"] == cabinet.TWO_READS), ""),
                "exec": is_exec, "size": total,
            })
    return out


def _largest_insider(found: list[dict[str, Any]]) -> dict[str, Any]:
    x = max(found, key=lambda x: (x["value"], x["filed"], x["traded"]))
    return {"action": "sell" if x["type"] == "sale" else "buy", "value": x["value"]}


def insider_lines(file: Mapping[str, Any], companies: Companies) -> dict[str, list[dict[str, Any]]]:
    """One line for each insider and company, and the newest group line of each company."""
    lines = [x for day in file["days"] for x in day["lines"]]
    groups: dict[str, dict[str, Any]] = {}
    for x in lines:
        ticker = _ticker(x["ticker"])
        if x["type"] == "group" and (ticker not in groups or x["filed"] > groups[ticker]["filed"]):
            groups[ticker] = x
    mine: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for x in lines:
        ticker = _ticker(x["ticker"])
        if x["type"] == "group" or ticker in companies.funds:
            continue
        group = groups.get(ticker)
        # A purchase the group line already counts isn't said twice.
        if (group and x["type"] == "buy" and x["traded"] >= group.get("since", group["traded"])
                and any(n.startswith(f"{x['who']} (") for n in group.get("names") or [])):
            continue
        mine.setdefault((ticker, x["who"]), []).append(x)

    out: dict[str, list[dict[str, Any]]] = {}
    for ticker, x in groups.items():
        if ticker not in companies.funds:
            out.setdefault(ticker, []).append(
                {"kind": "insider", "company": companies.shown[ticker], "line": x, "size": x["value"]})
    for (ticker, who), found in mine.items():
        newest = max(found, key=lambda x: (x["filed"], x["traded"], x["value"]))
        base = {"company": companies.shown[ticker], "size": sum(x["value"] for x in found)}
        if len(found) == 1:
            out.setdefault(ticker, []).append({"kind": "insider", "line": newest, **base})
            continue
        sales = [x for x in found if x["type"] == "sale"]
        out.setdefault(ticker, []).append({
            "kind": "insiders", "who": who, "role": newest.get("role", ""),
            "side": _side({"sell" if x["type"] == "sale" else "buy" for x in found}),
            "traded": _span(d for x in found for d in (x.get("since") or x["traded"], x["traded"])),
            "reported": _span(x["filed"] for x in found), "url": newest["url"],
            "plan_checked": bool(sales) and all(x.get("plan_checked") for x in sales),
            "largest": _largest_insider(found), **base,
        })
    return out


# ── stories ───────────────────────────────────────────────────────────────────

def block(tickers: Iterable[str], lines: Mapping[str, list[dict[str, Any]]]) -> dict[str, Any] | None:
    """The lines for one story, largest first and no more than LINES."""
    found = sorted((x for t in tickers for x in lines.get(t, ())),
                   key=lambda x: (-x["size"], x["company"], x.get("who", "")))
    if not found:
        return None
    listed = found[:LINES]
    return {
        # The heading names only companies that have a line under it.
        "companies": list(dict.fromkeys(x["company"] for x in listed)),
        "lines": [{k: v for k, v in x.items() if k != "size"} for x in listed],
        "more": max(0, len(found) - LINES),
    }


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def stories(data_dir: Path) -> list[dict[str, Any]]:
    """The last week's stories, each with its names from its day's detail file."""
    cards = json.loads((data_dir / "index-7d.json").read_text(encoding="utf-8"))["items"]
    details: dict[str, dict[str, Any]] = {}
    found = []
    for card in cards:
        day = str(card["fetched_at"])[:10]
        if day not in details:
            details[day] = json.loads((data_dir / "detail" / f"{day}.json").read_text(encoding="utf-8"))
        entities = details[day].get(card["id"], {}).get("entities") or []
        found.append({**card, "entities": [e for e in entities if isinstance(e, str)]})
    return found


def build(traders: Mapping[str, Any] | None, insiders: Mapping[str, Any] | None,
          oge: Mapping[str, Any] | None, week: Iterable[Mapping[str, Any]],
          now: datetime) -> dict[str, Any]:
    named = [(c["ticker"], c["name"]) for p in (traders or {}).get("people", ())
             for c in p["companies"] if c["ticker"]]
    named += [(x["ticker"], x["company"]) for d in (insiders or {}).get("days", ()) for x in d["lines"]]
    companies = Companies(named)
    lines = trader_lines(traders, oge, companies, now.date()) if traders else {}
    for ticker, more in (insider_lines(insiders, companies) if insiders else {}).items():
        lines.setdefault(ticker, []).extend(more)
    found = {}
    for story in week:
        entry = block(companies.match(story["title"], story["entities"]), lines)
        if entry:
            found[story["id"]] = entry
    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "exec_as_of": (traders or {}).get("exec_as_of", ""),
        "insiders_as_of": (insiders or {}).get("as_of", ""),
        "stories": found,
    }


def write(data_dir: Path, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Add story_trades.json to a private export. None when there are no trades to read.

    Any earlier file goes first, so a failure leaves none behind.
    """
    path = data_dir / NAME
    path.unlink(missing_ok=True)
    traders, insiders = _read(data_dir / "traders.json"), _read(data_dir / "insiders.json")
    if traders is None and insiders is None:
        return None
    found = build(traders, insiders, _read(data_dir / "oge_trades.json"), stories(data_dir),
                  now or datetime.now(UTC))
    path.write_text(json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return found
