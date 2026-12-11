"""Follows: the shared matching and replay cases, the score, and the profile block.

frontend/test/follows.test.ts runs the same cases against the phone's code.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from harvester.config import FollowConfig, load_profile
from harvester.follows import Follow, Matcher, interest_agrees, relevance
from harvester.personal import profile_follows, replay

_REPO = Path(__file__).parent.parent
_CASES = json.loads((_REPO / "tests/fixtures/follow_cases.json").read_text(encoding="utf-8"))
_PROFILE = load_profile(_REPO / "configs/profiles/daily-briefing.yaml")
_FOLLOWS = profile_follows(_PROFILE.follows)


def _limited(f: dict) -> Follow:
    lists = {k: tuple(f[k]) for k in ("names", "also", "only") if k in f}
    return Follow(id=f["id"], label=f["label"], tags_only=f.get("tags_only", False), **lists)


@pytest.mark.parametrize("case", _CASES["limits"]["matches"], ids=lambda c: c["name"])
def test_matching_with_the_owners_settings(case: dict) -> None:
    matcher = Matcher([_limited(f) for f in _CASES["limits"]["follows"]])
    found = matcher.match(case["title"], case["summary"], case["tags"], case["category"])
    assert found == case["expect"]


def test_the_cases_use_the_profiles_follows() -> None:
    assert [FollowConfig.model_validate(f) for f in _CASES["follows"]] == _PROFILE.follows


@pytest.mark.parametrize("case", _CASES["matches"], ids=lambda c: c["name"])
def test_matching(case: dict) -> None:
    found = Matcher(_FOLLOWS).match(case["title"], case["summary"], case["tags"])
    assert found == case["expect"]


@pytest.mark.parametrize("case", _CASES["replays"], ids=lambda c: c["name"])
def test_replay(case: dict) -> None:
    now = datetime.fromisoformat(case["now"]) if "now" in case else None
    state = replay(case["taps"], _FOLLOWS, now)
    assert sorted(state.inactive) == case["inactive"]
    assert sorted(set(state.follows) - {f.id for f in _FOLLOWS}) == case["added"]
    assert sorted(state.muted_tags) == case["muted_tags"]
    assert sorted(state.muted_sources) == case["muted_sources"]
    if "saved" in case:
        assert sorted(state.saved) == case["saved"]
    for follow_id, want in case.get("settings", {}).items():
        follow = state.follows[follow_id]
        assert {"also": list(follow.also), "only": list(follow.only)} == want
    if "weights" in case:
        assert state.to_json()["weights"] == case["weights"]
    # The same taps again, or each of them twice, change nothing.
    assert replay(case["taps"] * 2, _FOLLOWS, now).to_json() == state.to_json()


def test_a_short_tapped_name_only_matches_a_tag() -> None:
    tap = {"id": "1", "action": "follow", "value": "AI", "created_at": "2026-12-01T00:00:00Z"}
    matcher = Matcher(replay([tap], []).active())
    assert matcher.match("AI is everywhere", "More AI", []) == {}
    assert matcher.match("A title", "", ["ai"]) == {"ai": "tag"}


def test_weights_stay_between_minus_one_and_one() -> None:
    story = {"title": "t", "source": "s", "tags": ["x"]}
    taps = [{"id": str(i), "action": "more", "value": None, "story": story,
             "created_at": "2026-12-10T00:00:00Z"} for i in range(20)]
    state = replay(taps, [], datetime.fromisoformat("2026-12-10T00:00:00+00:00"))
    assert state.tag_weights == {"x": 1.0} and state.source_weights == {"s": 1.0}
    assert state.adjustment("s", ["x"], []) == 1.0


def test_relevance() -> None:
    assert relevance({"a": "tag", "b": "title"}, False) == 3
    assert relevance({"a": "summary"}, True) == 2
    assert relevance({}, True) == 1
    assert relevance({}, False) == 0
    niches = {"soccer": ["premier-league"], "ai": ["ai"]}
    # The model's flag alone is not enough: a tag of that interest has to agree.
    assert interest_agrees(["premier_league"], ["soccer"], niches)
    assert not interest_agrees(["transfer"], ["soccer"], niches)
    assert not interest_agrees(["premier_league"], ["ai"], niches)
    assert not interest_agrees(["premier_league"], [], niches)


def test_guarded_names_need_words_to_look_for() -> None:
    with pytest.raises(ValidationError):
        FollowConfig(id="x", label="X", names=["x club"], guarded=["x"])
