"""What the two nightly reads share: the saved state, the catch-up, amendments, the file.

A filing is a plain dict: id, member, role, party, state, filed (when it was signed or
submitted), public (when it could first be seen), url, status (pending, typed or link),
amended, lines. A line has the same fields as a House trade, plus `late`.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from harvester.disclosures.web import FetchError, Refused

log = logging.getLogger(__name__)

LIMIT_DAYS = 45  # the legal limit for filing after a trade
_MAX_TRIES = 3
_MAX_PER_FILING = 1500  # the President's largest report has about 1,200
_MAX_LINES = 10_000  # six months of reports


def read_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("filings"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"filings": {}, "roster": [], "roster_at": ""}


def write_state(path: Path, state: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("disclosures: could not save %s: %s", path, exc)


def trade_line(*, asset: str, ticker: str | None, kind: str | None, action: str, partial: bool,
               amount: str, traded: date, filed: date, public: date, owner: str,
               note: str) -> dict[str, Any]:
    return {
        "asset": asset, "ticker": ticker, "kind": kind, "action": action, "partial": partial,
        "amount": amount, "traded": traded.isoformat(), "days": (public - traded).days,
        "late": (filed - traded).days > LIMIT_DAYS, "owner": owner, "note": note,
    }


def keep_window(state: dict[str, Any], listed: list[dict[str, Any]], horizon: date) -> None:
    """Add newly listed filings as pending and forget what has aged out."""
    state["horizon"] = horizon.isoformat()
    for rec in listed:
        state["filings"].setdefault(rec["id"], {**rec, "status": "pending", "lines": [], "tries": 0})
    state["filings"] = {k: v for k, v in state["filings"].items()
                        if v["public"] >= horizon.isoformat()}


def catch_up(state: dict[str, Any], read_one: Callable[[dict[str, Any]], dict[str, Any]], *,
             max_new: int, max_seconds: int, label: str,
             clock: Callable[[], float] = time.monotonic) -> int:
    """Read pending filings, newest first, within tonight's quota. Returns how many."""
    todo = sorted((f for f in state["filings"].values() if f["status"] == "pending"),
                  key=lambda f: (f["public"], f["id"]), reverse=True)
    started, read = clock(), 0
    for rec in todo[:max_new]:
        if clock() - started > max_seconds:
            break
        try:
            state["filings"][rec["id"]] = {**rec, **read_one(rec)}
            read += 1
        except Refused:
            raise
        except FetchError as exc:
            rec["tries"] = rec.get("tries", 0) + 1
            log.warning("%s: %s: %s", label, rec["id"], exc)
            if rec["tries"] >= _MAX_TRIES:
                rec["status"] = "link"
    return read


def _key(line: dict[str, Any]) -> tuple[Any, ...]:
    # Not the asset's name: correcting the name is a common reason to amend.
    return (line["traded"], line["action"], line["amount"], line["owner"])


def settle(filings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Newest first, with an amended report taking the place of the one it restates.

    The original is the filing by the same person (and, where the source says which, of
    the same original date) that shares the most lines, at least half of the smaller of
    the two. If none does, both are shown: a repeat is better than a lost trade. A line
    the amendment carries over keeps the date it first became public; when the original
    isn't here to say, that isn't known.
    """
    out: list[dict[str, Any]] = []
    for f in sorted(filings, key=lambda f: (f["public"], f.get("seq", 0), f["id"])):
        if f["status"] != "typed" or not f.get("amended"):
            out.append(f)
            continue
        mine = Counter(_key(x) for x in f["lines"])
        best, shared = None, 0
        for old in out:
            if (old["status"] != "typed" or old["member"] != f["member"]
                    or (f.get("report_date") and old.get("report_date") != f["report_date"])):
                continue
            n = sum((mine & Counter(_key(x) for x in old["lines"])).values())
            if n > shared and 2 * n >= min(len(f["lines"]), len(old["lines"])):
                best, shared = old, n
        if best is None:
            lines = [{**x, "days": None, "late": False} for x in f["lines"]]
        else:
            out.remove(best)
            first: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
            for x in best["lines"]:
                first.setdefault(_key(x), []).append(x)
            lines = []
            for x in f["lines"]:
                was = first.get(_key(x))
                if was:
                    old_line = was.pop(0)
                    x = {**x, "days": old_line["days"], "late": old_line["late"]}
                lines.append(x)
        out.append({**f, "lines": lines})
    return out[::-1]


def build(state: dict[str, Any], now: datetime, source: str) -> dict[str, Any]:
    budget = _MAX_LINES
    filings = []
    for f in settle(list(state["filings"].values())):
        lines = f["lines"][:min(budget, _MAX_PER_FILING)]
        budget -= len(lines)
        filings.append({
            "id": f["id"], "member": f["member"], "role": f.get("role", ""),
            "party": f.get("party", ""), "state": f.get("state", ""), "filed": f["filed"],
            "public": f["public"], "url": f["url"], "typed": f["status"] == "typed",
            "amended": bool(f.get("amended")), "total": len(f["lines"]), "lines": lines,
        })
    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": source,
            "filings": filings}
