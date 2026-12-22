"""The owner's follows, mutes and weights, worked out from the profile and the stored taps.

Nothing here is stored: every tap is kept in `feedback`, so each export replays
them in time order. Undo is just another tap, naming the one it cancels. A tap
that is unknown or damaged is skipped. The result is private: it only ever goes
into the private site's export.

frontend/src/lib/personal.ts applies the taps the PC has not seen yet by the same
rules; tests/fixtures/follow_cases.json checks both.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from harvester.config import FollowConfig
from harvester.follows import Follow, Matcher, covers, normalise, tapped_follow
from harvester.saves import live_taps, saved_from
from harvester.store.db import Database
from harvester.stories import MAX_STORIES, FollowedStory, story_from_tap

MAX_ALSO = 3
TAG_STEP = FOLLOW_STEP = 0.25
SOURCE_STEP = 0.1
FADE_DAYS = 30
# Tiers from most to least important.
TIERS = ("T1", "T2", "T3", "NOISE")


def profile_follows(follows: Sequence[FollowConfig]) -> list[Follow]:
    return [
        Follow(
            id=f.id, label=f.label, kind=f.kind, names=tuple(f.names),
            guarded=tuple(f.guarded), needs=tuple(f.needs), ignore=tuple(f.ignore),
        )
        for f in follows
    ]


@dataclass
class State:
    # {id: follow}, the unfollowed ones included: `inactive` says which those are.
    follows: dict[str, Follow] = field(default_factory=dict)
    inactive: set[str] = field(default_factory=set)
    muted_tags: set[str] = field(default_factory=set)
    muted_sources: set[str] = field(default_factory=set)
    # Article ids.
    saved: set[str] = field(default_factory=set)
    tag_weights: dict[str, float] = field(default_factory=dict)
    follow_weights: dict[str, float] = field(default_factory=dict)
    source_weights: dict[str, float] = field(default_factory=dict)
    # Followed stories by id, and the ids the owner has stopped following.
    stories: dict[str, FollowedStory] = field(default_factory=dict)
    dropped_stories: set[str] = field(default_factory=set)
    # When the newest stored tap was pulled; the phone applies what it sent later.
    pulled_at: str | None = None

    def active(self) -> list[Follow]:
        return [f for i, f in self.follows.items() if i not in self.inactive]

    def adjustment(self, source: str, tags: Sequence[str], follow_ids: Iterable[str]) -> float:
        """How far More and Less taps move a story's score, from -1 to +1."""
        total = self.source_weights.get(source, 0.0)
        total += sum(self.tag_weights.get(t, 0.0) for t in {normalise(t) for t in tags})
        total += sum(self.follow_weights.get(i, 0.0) for i in follow_ids)
        return _clamp(total)

    def to_json(self) -> dict[str, Any]:
        return {
            "pulled_at": self.pulled_at,
            "follows": [
                {**f.as_dict(), "active": i not in self.inactive} for i, f in self.follows.items()
            ],
            "mutes": {"tags": sorted(self.muted_tags), "sources": sorted(self.muted_sources)},
            "saved": sorted(self.saved),
            "stories": [s.as_dict() for s in self.stories.values()],
            "weights": {
                "tags": self.tag_weights,
                "follows": self.follow_weights,
                "sources": self.source_weights,
            },
        }


def _clamp(x: float) -> float:
    return max(-1.0, min(1.0, x))


def _fade(created_at: str, now: datetime) -> float:
    """1 for a tap made now, falling to 0 over FADE_DAYS."""
    try:
        made = datetime.fromisoformat(created_at)
    except ValueError:
        return 0.0
    if made.tzinfo is None:
        made = made.replace(tzinfo=UTC)
    age = (now - made).total_seconds() / 86_400
    return max(0.0, min(1.0, 1 - age / FADE_DAYS))


def replay(
    taps: Iterable[Mapping[str, Any]],
    base: Sequence[Follow],
    now: datetime | None = None,
) -> State:
    """Apply taps in time order. Each has id, action, value, created_at, article_id,
    and `story` (the tapped story's title, source and tags) when it is known."""
    now = now or datetime.now(UTC)
    state = State(follows={f.id: f for f in base})
    live = live_taps(taps)
    state.saved = saved_from(live)
    votes: list[tuple[int, Mapping[str, Any]]] = []
    settings: list[str] = []

    for tap in live:
        action, value = tap["action"], (tap.get("value") or "").strip()
        if action in ("follow", "unfollow"):
            _apply_follow(state, action, value)
        elif action == "follow_story":
            _follow_story(state, value, tap["created_at"])
        elif action == "unfollow_story":
            if state.stories.pop(value, None) or value:
                state.dropped_stories.add(value)
        elif action == "follow_settings":
            settings.append(value)
        elif action in ("more", "less"):
            votes.append((1 if action == "more" else -1, tap))
        elif action == "mute_topic" and "," in value:
            # Muting used to send every tag on the story: that is a "less", not a mute.
            votes.append((-1, tap))
        elif action == "mute_topic" and normalise(value):
            state.muted_tags.add(normalise(value))
        elif action == "unmute_topic":
            state.muted_tags.discard(normalise(value))
        elif action == "mute_source" and value:
            state.muted_sources.add(value)
        elif action == "unmute_source":
            state.muted_sources.discard(value)

    # Settings and votes come after the follows are settled: a follow and its
    # settings are tapped in the same instant, and a vote counts for what is
    # followed now.
    for value in settings:
        _apply_settings(state, value)
    matcher = Matcher(state.active())
    for sign, tap in votes:
        story = tap.get("story")
        weight = sign * _fade(tap["created_at"], now)
        if not story or not weight:
            continue
        tags = {n for t in story.get("tags") or [] if (n := normalise(t))}
        for tag in tags:
            state.tag_weights[tag] = state.tag_weights.get(tag, 0.0) + weight * TAG_STEP
        named = matcher.match(story.get("title") or "", "", story.get("tags") or [])
        for follow_id in named:
            state.follow_weights[follow_id] = (
                state.follow_weights.get(follow_id, 0.0) + weight * FOLLOW_STEP
            )
        if source := story.get("source"):
            state.source_weights[source] = (
                state.source_weights.get(source, 0.0) + weight * SOURCE_STEP
            )

    for weights in (state.tag_weights, state.follow_weights, state.source_weights):
        for key in sorted(weights):
            value_ = round(_clamp(weights.pop(key)), 4)
            if value_:
                weights[key] = value_
    return state


def _apply_follow(state: State, action: str, value: str) -> None:
    hit = [i for i, f in state.follows.items() if covers(f, value)]
    if action == "unfollow":
        state.inactive.update(hit)
        return
    if hit:
        state.inactive.difference_update(hit)
    elif new := tapped_follow(value):
        state.follows[new.id] = new
        state.inactive.discard(new.id)


def _follow_story(state: State, value: str, created_at: str) -> None:
    """Start following a story, or change the names of one already followed."""
    story = story_from_tap(value, created_at)
    if story is None:
        return
    held = state.stories.get(story.id)
    if held is None and len(state.stories) >= MAX_STORIES:
        return
    state.stories[story.id] = replace(story, since=held.since) if held else story
    state.dropped_stories.discard(story.id)


def _strings(value: Any) -> list[str]:
    return [v.strip() for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _apply_settings(state: State, value: str) -> None:
    """{"name": follow, "also": [other names], "only": [sections]}, replacing the last."""
    try:
        data = json.loads(value)
        name = data["name"]
    except (ValueError, TypeError, KeyError):
        return
    if not isinstance(name, str):
        return
    also = [n for a in _strings(data.get("also")) if len(n := normalise(a)) >= 3]
    only = [s for s in _strings(data.get("only")) if s]
    # Its own id first: another follow may count `name` among its other names.
    # Then a follow with that name of its own, before one that was only given it.
    hit = [name] if name in state.follows else (
        [i for i, f in state.follows.items() if covers(f, name, with_also=False)]
        or [i for i, f in state.follows.items() if covers(f, name)]
    )
    for i in hit:
        state.follows[i] = replace(
            state.follows[i], also=tuple(dict.fromkeys(also))[:MAX_ALSO], only=tuple(only)
        )


# ── the database ──────────────────────────────────────────────────────────────

_TAPS_SQL = """
SELECT f.id, f.article_id, f.action, f.value, f.created_at, f.pulled_at,
       s.title, s.source, s.tags, s.tier
FROM feedback f LEFT JOIN feedback_articles s ON s.tap_id = f.id
ORDER BY f.created_at, f.id
"""


def stored_taps(db: Database) -> list[dict[str, Any]]:
    with db._conn() as con:
        rows = [dict(r) for r in con.execute(_TAPS_SQL)]
    for row in rows:
        title, source = row.pop("title"), row.pop("source")
        tags, tier = row.pop("tags"), row.pop("tier")
        row["story"] = None if title is None else {
            "title": title, "source": source, "tags": json.loads(tags or "[]"), "tier": tier,
        }
    return rows


def load_state(db: Database, base: Sequence[Follow], now: datetime | None = None) -> State:
    taps = stored_taps(db)
    state = replay(taps, base, now)
    state.pulled_at = max((t["pulled_at"] for t in taps), default=None)
    return state


# ── golden-set candidates ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class Candidate:
    article_id: str
    title: str
    source: str
    tier: str
    should_be: str

    @property
    def too_high(self) -> bool:
        return TIERS.index(self.should_be) > TIERS.index(self.tier)


def golden_candidates(db: Database) -> list[Candidate]:
    """Stories tapped "Wrong tier", the latest tap for each. Private: these must never
    go into tests/golden/, which is public."""
    latest: dict[str, Candidate] = {}
    for tap in live_taps(stored_taps(db)):
        story, should_be = tap["story"], tap["value"]
        if tap["action"] != "wrong_tier" or not story or should_be not in TIERS:
            continue
        if story["tier"] not in TIERS or story["tier"] == should_be:
            continue
        latest[tap["article_id"]] = Candidate(
            tap["article_id"], story["title"], story["source"], story["tier"], should_be,
        )
    return list(latest.values())
