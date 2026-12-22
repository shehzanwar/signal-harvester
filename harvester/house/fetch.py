"""The nightly catch-up: read any House trade reports we haven't seen, write house_trades.json.

What was already read is kept in output/house_trades/state.json, so a night the PC was
off costs nothing: the next run reads everything filed since, newest first. Requests are
at least 2 seconds apart, and a run stops when it has read its quota or run out of time,
leaving the rest for the next night. Nothing here can fail the upload.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from harvester.config import ProfileConfig
from harvester.house import index, pdf
from harvester.scores.common import new_client

log = logging.getLogger(__name__)

STATE = Path(__file__).parent.parent.parent / "output" / "house_trades" / "state.json"
MIN_GAP = 2.0  # seconds between requests to the Clerk's site
_ROSTER_EVERY = timedelta(days=7)
_MAX_TRIES = 3
_MAX_LINES = 6000  # six months of reports
_SUFFIX = re.compile(r"\b(?:Jr|Sr|II|III|IV|Mr|Mrs|Ms|Dr)\.?(?=\s|$)")


class Throttle:
    """Keeps requests at least MIN_GAP apart."""

    def __init__(self, gap: float = MIN_GAP, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.gap, self._clock, self._sleep = gap, clock, sleep
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            left = self.gap - (self._clock() - self._last)
            if left > 0:
                self._sleep(left)
        self._last = self._clock()


def _read_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("filings"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"filings": {}, "roster": {}, "roster_at": ""}


def _write_state(path: Path, state: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("house_trades: could not save %s: %s", path, exc)


def _get(client: httpx.Client, throttle: Throttle, url: str) -> httpx.Response:
    """One polite request, with one retry for a dropped connection or a 5xx."""
    for attempt in (1, 2):
        throttle.wait()
        try:
            res = client.get(url)
            if res.status_code >= 500 and attempt == 1:
                continue
            res.raise_for_status()
            return res
        except httpx.TransportError:
            if attempt == 2:
                raise
    raise RuntimeError("unreachable")


def _clean_name(raw: str) -> str:
    return re.sub(r"\s+", " ", _SUFFIX.sub("", raw)).strip()


def _party(roster: dict[str, Any], state_dst: str, last: str) -> str:
    known = roster.get(state_dst)
    # The index may file "McClain Delaney" under "Delaney"; the district is the same.
    if known and known[1] in ("R", "D", "I") and last.lower() in (known[0].lower(), *known[0].lower().split()[-1:]):
        return str(known[1])
    return ""


def _line(line: pdf.Line, filed: date) -> dict[str, Any]:
    return {
        "asset": line.asset, "ticker": line.ticker, "kind": line.asset_kind,
        "action": line.action, "partial": line.partial, "amount": line.amount,
        "traded": line.traded.isoformat(), "days": (filed - line.traded).days,
        "owner": line.owner, "note": line.detail,
    }


def read_report(entry: index.Entry, raw: bytes, tool: str) -> dict[str, Any]:
    """What we keep for one filing: its lines when typed and clear, else just the link."""
    report = pdf.read(tool, raw, entry.doc_id)
    name = _clean_name(f"{entry.first} {entry.last} {entry.suffix}")
    base: dict[str, Any] = {
        "id": entry.doc_id, "year": entry.year, "last": entry.last, "state": entry.state_dst,
        "filed": entry.filed.isoformat(), "url": entry.url, "member": name,
    }
    if report is None:
        return {**base, "status": "link", "lines": [], "amended": False}
    if report.member_name:
        base["member"] = _clean_name(report.member_name)
    return {**base, "status": "typed", "amended": report.amended,
            "lines": [_line(line, entry.filed) for line in report.lines]}


def _pending(entry: index.Entry) -> dict[str, Any]:
    return {
        "id": entry.doc_id, "year": entry.year, "last": entry.last, "state": entry.state_dst,
        "filed": entry.filed.isoformat(), "url": entry.url,
        "member": _clean_name(f"{entry.first} {entry.last} {entry.suffix}"),
        "status": "pending", "lines": [], "amended": False, "tries": 0,
    }


def _years(today: date, lookback: int) -> list[int]:
    first = (today - timedelta(days=lookback)).year
    return list(range(today.year, first - 1, -1))


def update(cfg: ProfileConfig, state: dict[str, Any], *, now: datetime, client: httpx.Client,
           throttle: Throttle, tool: str, clock: Callable[[], float] = time.monotonic) -> int:
    """Read the index and any new reports into state. Returns how many were read."""
    conf = cfg.house_trades
    today = now.date()
    horizon = today - timedelta(days=conf.lookback_days)
    entries: list[index.Entry] = []
    for year in _years(today, conf.lookback_days):
        try:
            raw = _get(client, throttle, index.index_url(year)).content
        except httpx.HTTPStatusError as exc:
            # Early January: the new year's index may not be there yet.
            if exc.response.status_code == 404 and year == today.year:
                continue
            raise
        entries += index.parse_index(raw, year)
    wanted = list({e.doc_id: e for e in entries if e.filed >= horizon}.values())
    wanted.sort(key=lambda e: (e.filed, e.doc_id), reverse=True)
    for e in wanted:
        state["filings"].setdefault(e.doc_id, _pending(e))
    state["horizon"] = horizon.isoformat()
    # Forget what has aged out of the window.
    state["filings"] = {k: v for k, v in state["filings"].items() if v["filed"] >= horizon.isoformat()}

    started = clock()
    read = 0
    todo = [e for e in wanted if state["filings"][e.doc_id]["status"] == "pending"]
    for e in todo[: conf.max_new_per_run]:
        if clock() - started > conf.max_seconds:
            break
        rec = state["filings"][e.doc_id]
        try:
            raw = _get(client, throttle, e.url).content
            state["filings"][e.doc_id] = read_report(e, raw, tool)
            read += 1
        except httpx.HTTPError as exc:
            rec["tries"] = rec.get("tries", 0) + 1
            log.warning("house_trades: %s: %s", e.doc_id, exc)
            if rec["tries"] >= _MAX_TRIES:
                rec["status"] = "link"
    return read


def _refresh_roster(state: dict[str, Any], client: httpx.Client, throttle: Throttle,
                    now: datetime) -> None:
    try:
        stamp = datetime.fromisoformat(state.get("roster_at") or "1970-01-01T00:00:00+00:00")
    except ValueError:
        stamp = datetime.fromtimestamp(0, UTC)
    if state.get("roster") and now - stamp < _ROSTER_EVERY:
        return
    try:
        state["roster"] = index.parse_roster(_get(client, throttle, index.ROSTER_URL).content)
        state["roster_at"] = now.isoformat()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("house_trades: no member list this time: %s", exc)


def _key(line: dict[str, Any]) -> tuple[Any, ...]:
    return (line["asset"].lower(), line["action"], line["traded"], line["amount"], line["owner"])


def settle(filings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Newest first, with amended reports taking the place of what they correct.

    An amended report replaces an earlier report by the same member that it overlaps
    (same asset on the same trade date); a line repeated in a later report is shown once,
    from the later report.
    """
    ordered = sorted(filings, key=lambda f: (f["filed"], f["id"]))
    out: list[dict[str, Any]] = []
    for f in ordered:
        if f["status"] == "typed":
            mine = {(x["asset"].lower(), x["traded"]) for x in f["lines"]}
            keys = {_key(x) for x in f["lines"]}
            kept: list[dict[str, Any]] = []
            for old in out:
                same = old["status"] == "typed" and old["last"] == f["last"] and old["state"] == f["state"]
                if same and f["amended"] and mine & {(x["asset"].lower(), x["traded"]) for x in old["lines"]}:
                    continue  # replaced whole
                if same:
                    old = {**old, "lines": [x for x in old["lines"] if _key(x) not in keys]}
                    if not old["lines"]:
                        continue
                kept.append(old)
            out = kept
        out.append(f)
    return out[::-1]


def build(state: dict[str, Any], now: datetime) -> dict[str, Any]:
    roster = state.get("roster") or {}
    shown = settle(list(state["filings"].values()))
    budget = _MAX_LINES
    filings = []
    for f in shown:
        lines = f["lines"][:budget]
        budget -= len(lines)
        filings.append({
            "id": f["id"], "member": f["member"], "party": _party(roster, f["state"], f["last"]),
            "state": f["state"], "filed": f["filed"], "url": f["url"], "typed": f["status"] == "typed",
            "amended": f["amended"], "total": len(f["lines"]), "lines": lines,
        })
    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "House Clerk",
            "filings": filings}


def collect(cfg: ProfileConfig, *, now: datetime | None = None,
            client: httpx.Client | None = None, state_path: Path = STATE,
            throttle: Throttle | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    state = _read_state(state_path)
    own = client is None
    client = client or new_client()
    throttle = throttle or Throttle()
    try:
        try:
            tool = pdf.find_tool(cfg.house_trades.pdftotext)
            read = update(cfg, state, now=now, client=client, throttle=throttle, tool=tool)
            log.info("house_trades: read %d new report(s)", read)
        except (httpx.HTTPError, pdf.PdfToolMissing, zipfile.BadZipFile) as exc:
            # The last good reading is still shown; the next night tries again.
            log.warning("house_trades: could not update, showing the last reading: %s", exc)
            if not state["filings"]:
                raise
        _refresh_roster(state, client, throttle, now)
    finally:
        if own:
            client.close()
        _write_state(state_path, state)
    return build(state, now)


def write_house_trades(cfg: ProfileConfig, data_dir: Path, **kwargs: Any) -> None:
    """Add house_trades.json to a private export. Does nothing when the switch is off."""
    if not cfg.house_trades.enabled:
        return
    found = collect(cfg, **kwargs)
    (data_dir / "house_trades.json").write_text(
        json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    typed = sum(1 for f in found["filings"] if f["typed"])
    print(f"House trades: {len(found['filings'])} report(s), {typed} typed.")


def check(cfg: ProfileConfig, **kwargs: Any) -> int:
    """Run the nightly read once into a scratch state and print what came back."""
    with tempfile.TemporaryDirectory() as tmp:
        found = collect(cfg, state_path=Path(tmp) / "state.json", **kwargs)
    for f in found["filings"][:10]:
        print(f"{f['filed']}  {f['member']} ({f['party'] or '?'}-{f['state']})  "
              f"{f['total'] if f['typed'] else 'link only'}")
    return 0
