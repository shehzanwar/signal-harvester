"""People, teams, companies and places in the news much more than the week before.

Counted in events, not stories: many reports of one thing count once. An event is
a cluster (harvester/cluster.py). A day is the day the stories were fetched.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from harvester.follows import normalise
from harvester.names import Tidier

MIN_EVENTS = 4
MIN_OUTLETS = 3
# Events with the name in a headline. Without this, someone only mentioned in passing
# in several stories looked like the news of the day.
MIN_HEADLINES = 2
FACTOR = 2.0
# The least a name's daily average counts as, so one quiet week can't make any name soar.
MIN_USUAL = 0.5
DAYS_BEFORE = 7
MAX_NAMES = 10

_TIER_ORDER = {"T1": 0, "T2": 1, "T3": 2}


def publisher(feed: str) -> str:
    """The Guardian's and the BBC's several feeds are one outlet each."""
    for start, name in (("Guardian ", "The Guardian"), ("The Guardian ", "The Guardian"), ("BBC ", "BBC")):
        if feed.startswith(start):
            return name
    return feed


def day_of(article: Mapping[str, Any]) -> str:
    return (article.get("fetched_at") or "")[:10]


def week_before(day: str) -> list[str]:
    return [(date.fromisoformat(day) - timedelta(days=n)).isoformat() for n in range(1, DAYS_BEFORE + 1)]


def counted(article: Mapping[str, Any], muted: Collection[str] = ()) -> bool:
    """Noise and muted topics are left out."""
    if article.get("tier") == "NOISE":
        return False
    return not muted or not any(normalise(t) in muted for t in article.get("tags") or [])


def rising(
    articles: Sequence[Mapping[str, Any]],
    day: str,
    joined: Mapping[str, Sequence[str]] | None = None,
    muted: Collection[str] = (),
) -> dict[str, Any]:
    """The names rising on `day`, at most ten, the furthest above usual first.

    `days_before` says how many of the seven days before had any stories. With
    none there is nothing to compare with, and no names.
    """
    before = set(week_before(day))
    window = [a for a in articles if (day_of(a) == day or day_of(a) in before) and counted(a)]
    tidy = Tidier((n for a in window for n in a.get("entities") or []), joined)

    # {name: {day: {event}}}, and the stories of `day` that name it.
    events: dict[str, dict[str, set[str]]] = {}
    today: dict[str, list[Mapping[str, Any]]] = {}
    held: set[str] = set()
    for a in window:
        when = day_of(a)
        held.add(when)
        if not counted(a, muted):
            continue
        for key in tidy.keys(a.get("entities") or []):
            events.setdefault(key, {}).setdefault(when, set()).add(a.get("cluster_id") or a["id"])
            if when == day:
                today.setdefault(key, []).append(a)

    days_before = len(held & before)
    found: list[tuple[float, float, str, dict[str, Any]]] = []
    for key, stories in today.items() if days_before else ():
        now = len(events[key][day])
        outlets = sorted({publisher(a.get("feed_name", "")) for a in stories})
        usual = sum(len(v) for d, v in events[key].items() if d != day) / days_before
        floor = max(usual, MIN_USUAL)
        if now < MIN_EVENTS or len(outlets) < MIN_OUTLETS or now < FACTOR * floor:
            continue
        told = {a.get("cluster_id") or a["id"] for a in stories if tidy.in_headline(key, a.get("title") or "")}
        if len(told) < MIN_HEADLINES:
            continue
        # One story for each event, to open: the most important, then the first out.
        lead: dict[str, Mapping[str, Any]] = {}
        for a in sorted(stories, key=lambda a: (_TIER_ORDER.get(a.get("tier", ""), 3),
                                                a.get("published_at") or "", a["id"])):
            lead.setdefault(a.get("cluster_id") or a["id"], a)
        found.append((now - usual, now / floor, key, {
            "name": tidy.shown(key), "events": now, "usual": round(usual, 1),
            "outlets": outlets, "ids": [a["id"] for a in lead.values()],
        }))
    found.sort(key=lambda f: (-f[0], -f[1], f[2]))
    return {"day": day, "days_before": days_before, "names": [f[3] for f in found[:MAX_NAMES]]}
