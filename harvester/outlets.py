"""One line for each outlet over the last 30 days, for the Sources screen.

It only counts. Nothing here suggests or drops a feed.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from harvester import history
from harvester.rising import counted, day_of, publisher

DAYS = 30
# An outlet had an event first when it was out at least this long before every
# other outlet, and no longer than a day: a bigger gap is usually a follow-up.
LEAD_MIN = timedelta(minutes=10)
LEAD_MAX = timedelta(hours=24)
# Under this many shared events, how often an outlet was first says nothing.
MIN_SHARED = 20
# False leaves "first" out of the export, and so off the screen. Off since the check of
# 30 events on 2026-12-23: at least 6 grouped different news, so "first" meant little.
SHOW_FIRST = False

# The only keys a public line may have (publish.py refuses anything else).
PUBLIC_FIELDS = ("name", "category", "count", "notable", "shared", "first")
PRIVATE_FIELDS = ("follows", "interests")


def _when(article: Mapping[str, Any]) -> datetime | None:
    try:
        when = datetime.fromisoformat((article.get("published_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else None


def shared_events(
    articles: Sequence[Mapping[str, Any]],
) -> list[tuple[list[tuple[datetime, Mapping[str, Any]]], str | None]]:
    """Each event two or more outlets reported: their earliest stories in time
    order, and the feed that had it first (None when none did)."""
    events: dict[str, dict[str, tuple[datetime, Mapping[str, Any]]]] = {}
    for a in articles:
        when = _when(a)
        if when is None or not counted(a):
            continue
        outlets = events.setdefault(a.get("cluster_id") or a["id"], {})
        outlet = publisher(a.get("feed_name", ""))
        if outlet not in outlets or (when, a["id"]) < (outlets[outlet][0], outlets[outlet][1]["id"]):
            outlets[outlet] = (when, a)
    found = []
    for outlets in events.values():
        if len(outlets) < 2:
            continue
        timed = sorted(outlets.values(), key=lambda t: (t[0], t[1].get("feed_name", "")))
        lead = timed[1][0] - timed[0][0]
        first = timed[0][1].get("feed_name", "") if LEAD_MIN <= lead <= LEAD_MAX else None
        found.append((timed, first))
    return found


def window(latest: str) -> tuple[str, str]:
    """The last 30 days up to `latest`, starting no earlier than the totals do."""
    start = (date.fromisoformat(latest) - timedelta(days=DAYS - 1)).isoformat()
    return max(start, history.SINCE), latest


def report(
    articles: Sequence[Mapping[str, Any]],
    latest: str,
    feeds: Sequence[str],
    categories: Mapping[str, str],
    stories: Mapping[str, tuple[int, int]],
    matched: Mapping[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """`stories` and `matched` are daily totals (history.py); `feeds` the configured
    ones, listed even with nothing. `matched` is given by the private export only."""
    first_day, last_day = window(latest)
    shared: dict[str, int] = {}
    led: dict[str, int] = {}
    for timed, first in shared_events([a for a in articles if first_day <= day_of(a) <= last_day]):
        for _, a in timed:
            feed = a.get("feed_name", "")
            shared[feed] = shared.get(feed, 0) + 1
        if first:
            led[first] = led.get(first, 0) + 1

    lines = []
    # A retired feed is no longer anything to decide about.
    for name in feeds:
        total, notable = stories.get(name, (0, 0))
        line: dict[str, Any] = {
            "name": name, "category": categories.get(name, "general"),
            "count": total, "notable": notable,
        }
        if SHOW_FIRST:
            line["shared"] = shared.get(name, 0)
            if line["shared"] >= MIN_SHARED:
                line["first"] = led.get(name, 0)
        if matched is not None:
            line["follows"], line["interests"] = matched.get(name, (0, 0))
        lines.append(line)
    lines.sort(key=lambda line: (-line["count"], line["name"]))
    return {"from": first_day, "to": last_day, "min_shared": MIN_SHARED, "outlets": lines}
