"""Followed stories: one line a day about a subject, kept for as long as it is followed.

A followed story is not a follow: it changes no story's score. It is set by
"follow_story" and "unfollow_story" taps (harvester/personal.py replays them).

Old articles are deleted after a few weeks, so each private-site upload copies
the matching stories into <output root>/followed-stories.json, a file of its own
beside the database. If it is missing, the timelines are rebuilt from the stories
still stored. If it cannot be read, the previous copy (.bak) is used and the bad
file is kept aside. It is private: it never goes to GitHub or the public demo.

frontend/src/lib/stories.ts picks the lines by the same rule on the phone; both
are tested against tests/fixtures/story_cases.json. Change them together.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from harvester.follows import Follow, Matcher, normalise

log = logging.getLogger(__name__)

MAX_STORIES = 20
MAX_NAMES = 3
# Events kept for one day: the line, and what sits behind "N more".
MAX_PER_DAY = 8
STORE_NAME = "followed-stories.json"
# The day a story belongs to is the owner's day, on the PC and the phone alike.
ZONE = ZoneInfo("America/Los_Angeles")
_TIER_ORDER = {"T1": 0, "T2": 1, "T3": 2}

Item = dict[str, Any]


@dataclass(frozen=True)
class FollowedStory:
    id: str
    name: str
    also: tuple[str, ...] = ()
    # A second name the story must also mention: any one of these.
    needs: tuple[str, ...] = ()
    only: tuple[str, ...] = ()
    since: str = ""

    def rule(self) -> Follow:
        names = (self.name, *self.also)
        return Follow(
            id=self.id, label=self.name, only=self.only, needs=self.needs,
            names=() if self.needs else names, guarded=names if self.needs else (),
        )

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "also": list(self.also),
                "needs": list(self.needs), "only": list(self.only), "since": self.since}


def _names(value: Any, shortest: int) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    found = (normalise(v) for v in value if isinstance(v, str))
    return tuple(dict.fromkeys(n for n in found if len(n) >= shortest))[:MAX_NAMES]


def story_from_tap(value: str, created_at: str) -> FollowedStory | None:
    """{"id"?, "name", "also"?, "needs"?, "only"?}. None when damaged or too short."""
    try:
        data = json.loads(value)
        name = data["name"].strip()
        ident = data.get("id") or normalise(name).replace(" ", "-")
        only = data.get("only") or []
        if len(normalise(name)) < 3 or not isinstance(ident, str):
            return None
        return FollowedStory(
            id=ident, name=name, also=_names(data.get("also"), 3), needs=_names(data.get("needs"), 2),
            only=tuple(s for s in only if isinstance(s, str) and s), since=created_at,
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


# ── picking the lines ─────────────────────────────────────────────────────────

def _instant(when: str | None) -> datetime | None:
    try:
        made = datetime.fromisoformat((when or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return made if made.tzinfo else made.replace(tzinfo=UTC)


def day_of(published: str | None, fetched: str | None) -> str:
    """The day it happened: when it was published, unless that is missing or in the future."""
    made, got = _instant(published), _instant(fetched)
    if made is None or (got is not None and made > got + timedelta(days=1)):
        made = got
    return made.astimezone(ZONE).strftime("%Y-%m-%d") if made else ""


def item_of(article: Mapping[str, Any]) -> Item:
    """What is kept of one article."""
    feed = article.get("feed_name") or ""
    return {
        "id": article["id"],
        "day": day_of(article.get("published_at"), article.get("fetched_at")),
        "title": article.get("title") or "",
        "url": article.get("url") or "",
        "outlet": feed,
        "published": article.get("published_at") or article.get("fetched_at") or "",
        "tier": article.get("tier") or "T3",
        "cluster": article.get("cluster_id") or article["id"],
        "outlets": sorted({feed, *(article.get("cluster_sources") or [])} - {""}),
        "summary": article.get("enrich_summary") or "",
        "tags": list(article.get("tags") or []),
        "category": article.get("category") or "",
    }


def rank(item: Item) -> tuple[int, int, int, float, str]:
    """Best first: named in the headline, then outlets, then tier, then the earliest."""
    made = _instant(item.get("published"))
    return (
        0 if item.get("named") else 1,
        -len(item.get("outlets") or []),
        _TIER_ORDER.get(item.get("tier", ""), 3),
        made.timestamp() if made else 0.0,
        item["id"],
    )


def _events(items: Sequence[Item]) -> list[Item]:
    """One item per event, best first, with every outlet that carried it."""
    events: dict[str, Item] = {}
    for item in sorted(items, key=rank):
        held = events.get(item["cluster"])
        if held is None:
            events[item["cluster"]] = dict(item)
        else:
            held["outlets"] = sorted({*held["outlets"], *item["outlets"]})
    return sorted(events.values(), key=rank)


def pick(story: FollowedStory, items: Iterable[Item]) -> list[Item]:
    """The items that match the story's names, up to MAX_PER_DAY events a day, newest day first.

    `named` says the headline names the subject. A day whose first item is not
    named has no line, and isn't shown.
    """
    matcher = Matcher([story.rule()])
    days: dict[str, list[Item]] = {}
    for item in items:
        found = matcher.match(item["title"], item["summary"], item["tags"], item["category"] or None)
        if found and item["day"] and item.get("tier") != "NOISE":
            days.setdefault(item["day"], []).append({**item, "named": found[story.id] == "title"})
    return [e for day in sorted(days, reverse=True) for e in _events(days[day])[:MAX_PER_DAY]]


def lines(items: Sequence[Item]) -> list[tuple[str, Item, list[Item]]]:
    """(day, line, others) for each day that has a line, from `pick()`'s answer."""
    days: dict[str, list[Item]] = {}
    for item in items:
        days.setdefault(item["day"], []).append(item)
    return [(day, found[0], found[1:]) for day, found in days.items() if found[0]["named"]]


def merge(story: FollowedStory, kept: Iterable[Item], current: Iterable[Item]) -> list[Item]:
    """What was kept, brought up to date with the stories stored now."""
    by_id = {i["id"]: i for i in kept}
    for item in current:
        old = by_id.get(item["id"])
        # Other outlets' copies may be gone by now: keep the count they gave.
        if old:
            item = {**item, "outlets": sorted({*old.get("outlets", []), *item["outlets"]})}
        by_id[item["id"]] = item
    return pick(story, by_id.values())


# ── the store ─────────────────────────────────────────────────────────────────

def _read(path: Path) -> dict[str, list[Item]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    stories = data["stories"]
    if not all(isinstance(items, list) and all(
        isinstance(i, dict) and {"id", "day", "title", "summary", "tags", "category", "cluster",
                                 "outlets"} <= i.keys() for i in items
    ) for items in stories.values()):
        raise ValueError("unexpected shape")
    return dict(stories)


def load_store(path: Path) -> dict[str, list[Item]]:
    """{story id: items}. Never raises for a missing or damaged file."""
    backup = path.with_suffix(".bak")
    if path.exists():
        try:
            return _read(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            aside = path.with_name(f"{path.stem}.corrupt-{datetime.now(UTC):%Y%m%d-%H%M%S}.json")
            log.warning("stories: %s cannot be read (%s); kept as %s", path, exc, aside.name)
            print(f"  (followed stories file is damaged; kept as {aside.name})")
            os.replace(path, aside)
    if backup.exists():
        try:
            return _read(backup)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("stories: the backup cannot be read either: %s", exc)
    return {}


def save_store(path: Path, store: Mapping[str, list[Item]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copyfile(path, path.with_suffix(".bak"))
    part = path.with_suffix(".tmp")
    part.write_text(json.dumps({"version": 1, "stories": store}, ensure_ascii=False), encoding="utf-8")
    os.replace(part, path)


def update_store(
    path: Path, stories: Sequence[FollowedStory], dropped: Iterable[str],
    articles: Sequence[Mapping[str, Any]],
) -> dict[str, list[Item]]:
    """Bring the store up to date and save it. Returns what each followed story shows.

    Only a story the owner stopped following is forgotten: one that is merely
    absent (an empty or restored database) keeps what was stored.
    """
    store = load_store(path)
    before = json.dumps(store, sort_keys=True)
    for ident in dropped:
        store.pop(ident, None)
    current = [item_of(a) for a in articles] if stories else []
    shown: dict[str, list[Item]] = {}
    for story in stories:
        kept = store.get(story.id, [])
        shown[story.id] = merge(story, kept, current)
        # Items the names no longer match stay in the file, unshown: a mistaken
        # edit must not lose days that can't be read again.
        ids = {i["id"] for i in shown[story.id]}
        store[story.id] = shown[story.id] + [i for i in kept if i["id"] not in ids]
    if json.dumps(store, sort_keys=True) != before:
        save_store(path, store)
    return shown
