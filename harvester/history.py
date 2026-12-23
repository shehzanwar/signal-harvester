"""Daily totals kept for good, in output/history/daily.db. Counts only, no text.

Background stories are deleted after three weeks, so without this long-term
figures are lost. Every export writes it, the public one and the private one the
same morning, so writing the same stories twice changes nothing, and a day whose
stories have since been deleted keeps the totals it had.

`matched` (stories matching the owner's follows and interests) is written and
read by the private export only.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from harvester.config import ProfileConfig
from harvester.names import Tidier
from harvester.rising import counted, day_of, week_before

# The prompt changed on this day, so earlier days don't compare.
SINCE = "2026-12-10"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS stories (
    profile TEXT NOT NULL, day TEXT NOT NULL, outlet TEXT NOT NULL, section TEXT NOT NULL,
    tier TEXT NOT NULL, stories INTEGER NOT NULL,
    PRIMARY KEY (profile, day, outlet, section, tier)
);
CREATE TABLE IF NOT EXISTS names (
    profile TEXT NOT NULL, day TEXT NOT NULL, name TEXT NOT NULL, events INTEGER NOT NULL,
    PRIMARY KEY (profile, day, name)
);
CREATE TABLE IF NOT EXISTS matched (
    profile TEXT NOT NULL, day TEXT NOT NULL, outlet TEXT NOT NULL,
    follows INTEGER NOT NULL, interests INTEGER NOT NULL,
    PRIMARY KEY (profile, day, outlet)
);
"""


def history_path(cfg: ProfileConfig) -> Path:
    """Beside the profile's own output folder: output/history/daily.db."""
    return Path(cfg.output.root).parent / "history" / "daily.db"


@contextmanager
def _open(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    try:
        con.executescript(_SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def _by_day(articles: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    days: dict[str, list[Mapping[str, Any]]] = {}
    for a in articles:
        days.setdefault(day_of(a), []).append(a)
    return days


def _replace(
    con: sqlite3.Connection, table: str, profile: str, day: str, rows: set[tuple[Any, ...]]
) -> None:
    """Put `rows` in place of the day's, unless they are what is there already."""
    columns = [r[1] for r in con.execute(f"PRAGMA table_info({table})")][2:]
    held = set(con.execute(
        f"SELECT {', '.join(columns)} FROM {table} WHERE profile=? AND day=?", (profile, day)
    ))
    if held == rows:
        return
    con.execute(f"DELETE FROM {table} WHERE profile=? AND day=?", (profile, day))
    marks = ",".join("?" * (len(columns) + 2))
    con.executemany(
        f"INSERT INTO {table} VALUES ({marks})", [(profile, day, *row) for row in sorted(rows)]
    )


def _held(con: sqlite3.Connection, profile: str, day: str) -> int | None:
    """The day's stories on file, noise not counted. None when the day isn't there."""
    rows, total = con.execute(
        "SELECT COUNT(*), SUM(CASE WHEN tier='NOISE' THEN 0 ELSE stories END)"
        " FROM stories WHERE profile=? AND day=?", (profile, day)
    ).fetchone()
    return total if rows else None


def update(
    path: Path,
    profile: str,
    articles: Sequence[Mapping[str, Any]],
    joined: Mapping[str, Sequence[str]] | None = None,
    keep_days: int = 0,
) -> None:
    """Write each day's totals from `articles`, which each carry their `category`.

    A day is rewritten only while none of its stories are missing. Noise is
    deleted after three days, so its count never goes down. `keep_days`: how long
    background stories last; an older day not yet on file is already incomplete,
    and is left out.
    """
    days = _by_day(articles)
    latest = max(days, default="")
    with _open(path) as con:
        oldest = ""
        if keep_days and latest:
            oldest = (date.fromisoformat(latest) - timedelta(days=keep_days - 1)).isoformat()
        for day in sorted(d for d in days if d >= SINCE):
            here = [a for a in days[day] if a.get("tier") != "NOISE"]
            held = _held(con, profile, day)
            if (held is None and day < oldest) or (held is not None and len(here) < held):
                continue
            totals: dict[tuple[str, str, str], int] = {}
            for a in days[day]:
                key = (a.get("feed_name", ""), a.get("category") or "general", a.get("tier") or "")
                totals[key] = totals.get(key, 0) + 1
            for outlet, section, tier, n in con.execute(
                "SELECT outlet, section, tier, stories FROM stories"
                " WHERE profile=? AND day=? AND tier='NOISE'", (profile, day)
            ):
                key = (outlet, section, tier)
                totals[key] = max(n, totals.get(key, 0))

            # The week up to the day decides which spellings are one name.
            week = {day, *week_before(day)}
            tidy = Tidier(
                (n for d in sorted(week & days.keys()) for a in days[d] if counted(a)
                 for n in a.get("entities") or []),
                joined,
            )
            events: dict[str, set[str]] = {}
            for a in here:
                for named in tidy.keys(a.get("entities") or []):
                    events.setdefault(tidy.shown(named), set()).add(a.get("cluster_id") or a["id"])

            _replace(con, "stories", profile, day, {(*k, n) for k, n in totals.items()})
            _replace(con, "names", profile, day, {(name, len(v)) for name, v in events.items()})


def update_matched(path: Path, profile: str, articles: Sequence[Mapping[str, Any]]) -> None:
    """Private export only, after `update`: stories by outlet matching follows and interests.

    A day whose stories are all still here follows the current follows; after
    that it keeps what it had.
    """
    with _open(path) as con:
        for day, stories in sorted(_by_day(articles).items()):
            here = [a for a in stories if a.get("tier") != "NOISE"]
            held = _held(con, profile, day)
            if held is None or len(here) < held:
                continue
            found: dict[str, list[int]] = {}
            for a in here:
                counts = found.setdefault(a.get("feed_name", ""), [0, 0])
                counts[0] += bool(a.get("follows"))
                counts[1] += bool(a.get("interests"))
            _replace(con, "matched", profile, day,
                     {(outlet, f, i) for outlet, (f, i) in found.items()})


def totals(path: Path, profile: str, first: str, last: str) -> dict[str, tuple[int, int]]:
    """{outlet: (stories, Notable or Critical)} from `first` to `last`, noise not counted."""
    with _open(path) as con:
        return {
            outlet: (stories, notable)
            for outlet, stories, notable in con.execute(
                "SELECT outlet, SUM(stories), SUM(CASE WHEN tier IN ('T1','T2') THEN stories ELSE 0 END)"
                " FROM stories WHERE profile=? AND day BETWEEN ? AND ? AND tier!='NOISE'"
                " GROUP BY outlet", (profile, first, last)
            )
        }


def matched_totals(path: Path, profile: str, first: str, last: str) -> dict[str, tuple[int, int]]:
    """{outlet: (matched follows, matched interests)}. Private export only."""
    with _open(path) as con:
        return {
            outlet: (follows, interests)
            for outlet, follows, interests in con.execute(
                "SELECT outlet, SUM(follows), SUM(interests) FROM matched"
                " WHERE profile=? AND day BETWEEN ? AND ? GROUP BY outlet", (profile, first, last)
            )
        }
