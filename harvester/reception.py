"""Reception layer, R1: an hourly collector of headlines from extra outlets.

Reads each outlet's public RSS/Atom feed and keeps headline, link and time only
(no article text, no AI, no GPU). Everything goes in its own small SQLite file,
separate from the briefing database, and nothing here feeds the briefing, the
export or either site.

Every feed reading is logged with its result, so "the outlet didn't cover it" is
never confused with "we couldn't check".

Run:  python -m harvester.reception collect | status | prune
"""
from __future__ import annotations

import argparse
import calendar
import logging
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from datetime import time as dtime
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import feedparser
import httpx
import yaml

log = logging.getLogger("harvester.reception")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTLETS = PROJECT_ROOT / "configs" / "reception_outlets.yaml"
DEFAULT_DB = PROJECT_ROOT / "output" / "reception" / "reception.db"

RETENTION_DAYS = 14
SIDES = ("left", "centre", "right", "not_rated")
USER_AGENT = "signal-harvester-reception/0.1 (personal headline reader; headlines and links only)"
TIMEOUT = 15.0
MAX_BYTES = 3_000_000
PAUSE_BETWEEN_OUTLETS = 0.5  # seconds; feeds are on different hosts, this is just courtesy
MAX_TITLE = 300

# The 06:00 daily run must not be slowed, and nothing of ours runs 05:30-07:00 local.
QUIET_START = dtime(5, 30)
QUIET_END = dtime(7, 0)

# Reading statuses. "ok" and "not_modified" are successful readings; the rest mean we could
# not check that outlet at that time.
OK_STATUSES = ("ok", "not_modified")

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY,
    outlet_id TEXT NOT NULL,
    read_at TEXT NOT NULL,
    status TEXT NOT NULL,
    http_status INTEGER,
    entries INTEGER,
    new_headlines INTEGER,
    duration_ms INTEGER,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_readings_outlet_time ON readings(outlet_id, read_at);
CREATE INDEX IF NOT EXISTS idx_readings_time ON readings(read_at);

CREATE TABLE IF NOT EXISTS headlines (
    outlet_id TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    published_at TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (outlet_id, url)
);
CREATE INDEX IF NOT EXISTS idx_headlines_first_seen ON headlines(first_seen);

CREATE TABLE IF NOT EXISTS feed_state (
    outlet_id TEXT PRIMARY KEY,
    etag TEXT,
    last_modified TEXT
);
"""


@dataclass(frozen=True)
class Outlet:
    id: str
    name: str
    feed: str
    side: str
    country: str
    state_funded: bool
    reason: str
    enabled: bool = True


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_outlets(path: Path = DEFAULT_OUTLETS, *, include_disabled: bool = False) -> list[Outlet]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    out: list[Outlet] = []
    seen: set[str] = set()
    for row in data["outlets"]:
        if row["side"] not in SIDES:
            raise ValueError(f"{row['id']}: side must be one of {SIDES}, got {row['side']!r}")
        if row["id"] in seen:
            raise ValueError(f"duplicate outlet id {row['id']}")
        seen.add(row["id"])
        if not str(row["feed"]).startswith("https://"):
            raise ValueError(f"{row['id']}: feed must be https")
        o = Outlet(
            id=row["id"],
            name=row["name"],
            feed=row["feed"],
            side=row["side"],
            country=row["country"],
            state_funded=bool(row["state_funded"]),
            reason=row["reason"],
            enabled=bool(row.get("enabled", True)),
        )
        if o.enabled or include_disabled:
            out.append(o)
    return out


# ---------------------------------------------------------------- quiet hours

def in_quiet_hours(now: datetime | None = None) -> bool:
    """True from 05:30 to 07:00 local time, when nothing of ours may run."""
    t = (now or datetime.now()).time()
    return QUIET_START <= t < QUIET_END


# ---------------------------------------------------------------- database

def connect(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn


def prune(conn: sqlite3.Connection, now: datetime, days: int = RETENTION_DAYS) -> dict[str, int]:
    cutoff = _iso(now - timedelta(days=days))
    with conn:
        h = conn.execute("DELETE FROM headlines WHERE first_seen < ?", (cutoff,)).rowcount
        r = conn.execute("DELETE FROM readings WHERE read_at < ?", (cutoff,)).rowcount
    return {"headlines": h, "readings": r}


# ---------------------------------------------------------------- parsing

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_TRACKING = re.compile(r"^(utm_|ns_|ito$|cmpid$|ocid$|fbclid$|gclid$|mc_)", re.I)


def clean_title(raw: str | None) -> str:
    text = unescape(_TAG.sub(" ", raw or ""))
    return _WS.sub(" ", text).strip()[:MAX_TITLE]


def clean_url(raw: str | None) -> str | None:
    """Keep http(s) links only, drop the fragment and tracking parameters."""
    if not raw:
        return None
    u = urlparse(raw.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not _TRACKING.match(k)]
    return urlunparse((u.scheme, u.netloc, u.path, u.params, urlencode(q), ""))


def parse_feed(body: bytes, now: datetime) -> tuple[list[dict[str, str | None]], bool]:
    """Return (headlines, malformed). Only title, link and publish time are kept."""
    parsed = feedparser.parse(body)
    out: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for e in parsed.entries:
        title = clean_title(e.get("title"))
        url = clean_url(e.get("link"))
        if not title or not url or url in seen:
            continue
        seen.add(url)
        ts = e.get("published_parsed") or e.get("updated_parsed")
        published = None
        if ts:
            try:
                dt = datetime.fromtimestamp(calendar.timegm(ts), UTC)
                if dt <= now + timedelta(hours=1):  # a date in the future is a feed bug
                    published = _iso(dt)
            except (TypeError, ValueError, OverflowError, OSError):
                pass
        out.append({"title": title, "url": url, "published_at": published})
    return out, not out and not parsed.get("version")  # no entries and not even a feed shell


# ---------------------------------------------------------------- reading one outlet

def _status_for_http(code: int) -> str:
    if code in (401, 402, 403, 429, 451):
        return "blocked"  # the outlet refuses: we don't work around it, it gets dropped from the list
    return "http_error"


def read_outlet(
    conn: sqlite3.Connection, client: httpx.Client, outlet: Outlet, now: datetime
) -> dict[str, Any]:
    """Read one feed once, store its headlines and log the attempt. Never raises."""
    started = time.monotonic()
    status, http_status, entries, new, error = "ok", None, None, None, None
    headers: dict[str, str] = {}
    state = conn.execute(
        "SELECT etag, last_modified FROM feed_state WHERE outlet_id=?", (outlet.id,)
    ).fetchone()
    if state:
        if state[0]:
            headers["If-None-Match"] = state[0]
        if state[1]:
            headers["If-Modified-Since"] = state[1]
    new_state: tuple[str | None, str | None] | None = None
    try:
        with client.stream("GET", outlet.feed, headers=headers) as resp:
            http_status = resp.status_code
            if resp.status_code == 304:
                status = "not_modified"
            elif resp.status_code != 200:
                status = _status_for_http(resp.status_code)
                error = f"HTTP {resp.status_code}"
            else:
                chunks: list[bytes] = []
                size = 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("feed larger than limit")
                    chunks.append(chunk)
                items, malformed = parse_feed(b"".join(chunks), now)
                entries = len(items)
                if malformed:
                    status, error = "parse_error", "feed could not be parsed"
                elif not items:
                    status, error = "empty", "feed has no entries"
                else:
                    new = _store(conn, outlet.id, items, now)
                    new_state = (resp.headers.get("etag"), resp.headers.get("last-modified"))
    except httpx.TimeoutException:
        status, error = "timeout", "timed out"
    except (httpx.HTTPError, ValueError) as exc:
        status, error = "network_error", f"{type(exc).__name__}: {exc}"[:200]
    except Exception as exc:  # one bad outlet must never stop the others
        status, error = "network_error", f"{type(exc).__name__}: {exc}"[:200]
    duration = int((time.monotonic() - started) * 1000)
    with conn:
        conn.execute(
            "INSERT INTO readings(outlet_id, read_at, status, http_status, entries, new_headlines,"
            " duration_ms, error) VALUES (?,?,?,?,?,?,?,?)",
            (outlet.id, _iso(now), status, http_status, entries, new, duration, error),
        )
        if new_state is not None:
            conn.execute(
                "INSERT INTO feed_state(outlet_id, etag, last_modified) VALUES (?,?,?)"
                " ON CONFLICT(outlet_id) DO UPDATE SET etag=excluded.etag,"
                " last_modified=excluded.last_modified",
                (outlet.id, *new_state),
            )
    return {"outlet": outlet.id, "status": status, "entries": entries, "new": new, "error": error}


def _store(
    conn: sqlite3.Connection, outlet_id: str, items: list[dict[str, str | None]], now: datetime
) -> int:
    stamp = _iso(now)
    new = 0
    with conn:
        for it in items:
            known = conn.execute(
                "SELECT 1 FROM headlines WHERE outlet_id=? AND url=?", (outlet_id, it["url"])
            ).fetchone()
            if known:
                conn.execute(
                    "UPDATE headlines SET last_seen=?, title=? WHERE outlet_id=? AND url=?",
                    (stamp, it["title"], outlet_id, it["url"]),
                )
            else:
                conn.execute(
                    "INSERT INTO headlines(outlet_id, url, title, published_at, first_seen,"
                    " last_seen) VALUES (?,?,?,?,?,?)",
                    (outlet_id, it["url"], it["title"], it["published_at"], stamp, stamp),
                )
                new += 1
    return new


# ---------------------------------------------------------------- a full collection

def collect(
    outlets: list[Outlet],
    db_path: Path = DEFAULT_DB,
    *,
    now: datetime | None = None,
    client: httpx.Client | None = None,
    pause: float = PAUSE_BETWEEN_OUTLETS,
) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    conn = connect(db_path)
    own_client = client is None
    if client is None:
        client = httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"},
            timeout=TIMEOUT,
            follow_redirects=True,
        )
    results: list[dict[str, Any]] = []
    try:
        for i, outlet in enumerate(outlets):
            if i and pause:
                time.sleep(pause)
            results.append(read_outlet(conn, client, outlet, now))
        prune(conn, now)
    finally:
        if own_client:
            client.close()
        conn.close()
    return results


def status_report(db_path: Path, outlets: list[Outlet], hours: int = 24) -> list[dict[str, Any]]:
    conn = connect(db_path)
    since = _iso(datetime.now(UTC) - timedelta(hours=hours))
    rows = []
    for o in outlets:
        n, ok = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(status IN ('ok','not_modified')),0) FROM readings"
            " WHERE outlet_id=? AND read_at>=?", (o.id, since),
        ).fetchone()
        last = conn.execute(
            "SELECT status, read_at FROM readings WHERE outlet_id=? ORDER BY read_at DESC LIMIT 1",
            (o.id,),
        ).fetchone()
        heads = conn.execute("SELECT COUNT(*) FROM headlines WHERE outlet_id=?", (o.id,)).fetchone()[0]
        rows.append({"outlet": o.id, "side": o.side, "readings": n, "ok": ok,
                     "last_status": last[0] if last else None, "headlines": heads})
    conn.close()
    return rows


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m harvester.reception")
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--outlets", type=Path, default=DEFAULT_OUTLETS)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="read every enabled outlet's feed once")
    c.add_argument("--ignore-quiet-hours", action="store_true",
                   help="manual test only; the scheduled task never passes this")
    sub.add_parser("status", help="readings in the last 24 hours, per outlet")
    sub.add_parser("prune", help="delete anything older than 14 days")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.cmd == "collect":
        if in_quiet_hours() and not args.ignore_quiet_hours:
            log.info("quiet hours (05:30-07:00 local): nothing to do")
            return 0
        outlets = load_outlets(args.outlets)
        results = collect(outlets, args.db)
        ok = sum(r["status"] in OK_STATUSES for r in results)
        log.info("%d of %d outlets answered", ok, len(results))
        for r in results:
            if r["status"] not in OK_STATUSES:
                log.warning("%s: %s (%s)", r["outlet"], r["status"], r["error"])
        return 0
    if args.cmd == "prune":
        conn = connect(args.db)
        print(prune(conn, datetime.now(UTC)))
        return 0
    for row in status_report(args.db, load_outlets(args.outlets)):
        print(f"{row['outlet']:<24}{row['side']:<10}{row['ok']}/{row['readings']} ok  "
              f"last={row['last_status']}  headlines={row['headlines']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
