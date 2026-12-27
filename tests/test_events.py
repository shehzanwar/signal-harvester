"""One event, one story (harvester/events.py), on made-up stories and vectors. No model."""
from __future__ import annotations

import json
import math
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest

from harvester import events, private_site, related
from harvester.config import EventsConfig, ProfileConfig, load_profile
from harvester.related import RelatedError, Story, TimeUp, Vectors, vectors_path
from harvester.store.db import Database
from tests.test_previous import add
from tests.test_related import FakeServer, tap

_REPO = Path(__file__).parent.parent
_PROFILE = _REPO / "configs" / "profiles" / "daily-briefing.yaml"
_NOW = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)

sys.path.insert(0, str(_REPO / "scripts"))
import event_pairs  # noqa: E402


def at(degrees: float) -> list[float]:
    """Two vectors made here are as similar as the cosine of the angle between them."""
    return [math.cos(math.radians(degrees)), math.sin(math.radians(degrees))]


def report(aid: str, *marks: str, hours: float = 0) -> events.Report:
    return events.Report(aid, _NOW.timestamp() - hours * 3600, frozenset(marks))


# These reports share no words, so their likeness is two thirds of the cosine.
def grouped(found: list[events.Report], angles: Sequence[float], floor: float = 0.43) -> set[str]:
    made = events.group(found, [at(a) for a in angles], floor)
    return {"".join(sorted(found[i].id for i in g)) for g in made}


def test_close_reports_that_share_a_name_are_one_event() -> None:
    assert grouped([report("a", "burnham"), report("b", "burnham"), report("c", "burnham")], [0, 20, 80]) == {"ab", "c"}


def test_close_in_meaning_is_not_enough_without_a_shared_name_or_number() -> None:
    # Protests in three countries read alike; nothing in them is the same.
    found = [report("a", "lagos"), report("b", "lima"), report("c", "tbilisi")]
    assert grouped(found, [0, 5, 10]) == {"a", "b", "c"}


def test_one_odd_headline_does_not_chain_two_events() -> None:
    # c is close to both pairs (cos 40 = 0.77), but the pairs are far apart (cos 80 = 0.17).
    found = [report(i, "trump") for i in "abcde"]
    made = grouped(found, [0, 1, 40, 80, 81])
    assert made in ({"abc", "de"}, {"ab", "cde"})


def test_most_pairs_must_share_a_name_not_just_one() -> None:
    # b and c share a name, but c shares nothing with a or d, which are with b already.
    found = [report("a", "x"), report("b", "x", "y"), report("d", "x"), report("c", "y")]
    assert grouped(found, [0, 1, 2, 10]) == {"abd", "c"}


def test_reports_more_than_36_hours_apart_are_not_compared() -> None:
    assert grouped([report("a", "x"), report("b", "x", hours=37)], [0, 0]) == {"a", "b"}
    assert grouped([report("a", "x"), report("b", "x", hours=35)], [0, 0]) == {"ab"}


def test_a_later_step_of_a_story_needs_to_be_more_alike() -> None:
    # A veto and, hours later, the vote that overrode it: as close in meaning as c and d.
    found = [report("a", "x", hours=12), report("b", "x"), report("c", "y"), report("d", "y")]
    assert grouped(found, [0, 45, 0, 45]) == {"a", "b", "cd"}


def test_shared_words_count_too() -> None:
    def said(*words: str) -> list[events.Report]:
        return [events.Report(i, _NOW.timestamp(), frozenset({"x"}), frozenset(w.split()))
                for i, w in zip("abc", words, strict=True)]

    angles = [0, 55, 110]
    assert grouped(said("", "", ""), angles) == {"a", "b", "c"}
    assert grouped(said("storm travel delays", "storm travel chaos", "budget vote passes"), angles) == {"ab", "c"}


def test_the_order_of_the_stories_changes_nothing() -> None:
    found = [report(i, "x") for i in "abcdef"]
    angles = [0, 25, 50, 75, 100, 125]
    assert grouped(found, angles) == grouped(found[::-1], angles[::-1])


def test_grouping_stops_at_the_deadline() -> None:
    with pytest.raises(TimeUp):
        events.group([report("a")], [at(0)], 0.65, -math.inf)


def test_names_countries_and_numbers_are_marks_but_a_year_is_not() -> None:
    card = {"id": "a", "title": "Quake in Turkey kills 340", "enrich_summary": "The worst since 1999, said Ankara."}
    (found,) = events.reports([card], {"a": ["turkey", "Kandilli Observatory"]})
    assert found.marks == {"340", "turkey", "kandilli observatory", "ankara"}


# ── the files ────────────────────────────────────────────────────────────────

def card(aid: str, *, days: int = 0, **more: object) -> dict:
    when = (_NOW - timedelta(days=days)).isoformat()
    return {"id": aid, "feed_name": f"Outlet {aid}", "url": f"https://example.org/{aid}", "title": f"Story {aid}",
            "published_at": when, "fetched_at": when, "tier": "T3", "tags": [], "cluster_id": aid, **more}


@pytest.fixture
def cfg(tmp_path: Path) -> ProfileConfig:
    cfg = load_profile(_PROFILE)
    cfg.related.vectors = str(tmp_path / "vectors.db")
    cfg.events = EventsConfig(enabled=True, floor=0.48)
    return cfg


def export(cfg: ProfileConfig, data: Path, cards: list[dict], angles: dict[str, float]) -> None:
    """A private export of `cards`, each naming "Ana Silva", and their vectors."""
    (data / "detail").mkdir(parents=True)
    latest = max(c["fetched_at"][:10] for c in cards)
    (data / "index-7d.json").write_text(json.dumps({"total": len(cards), "items": cards}))
    today = [c for c in cards if c["fetched_at"][:10] == latest]
    (data / "index-today.json").write_text(json.dumps({"total": len(today), "items": today}))
    for day in {c["fetched_at"][:10] for c in cards}:
        (data / "detail" / f"{day}.json").write_text(json.dumps({
            c["id"]: {"entities": ["Ana Silva"], "words": 5, "also": [{"outlet": "Wrong"}]}
            for c in cards if c["fetched_at"][:10] == day}))
    store = Vectors(vectors_path(cfg))
    store.save([Story(i, "", "", "h", i, latest, 0, "", frozenset(), "T3") for i in angles], [at(a) for a in angles.values()])
    store.close()


def read(data: Path, name: str) -> dict:
    return json.loads((data / name).read_text(encoding="utf-8"))


def test_the_cards_and_details_carry_the_event(cfg, tmp_path) -> None:
    data = tmp_path / "data"
    # The pipeline had put a and c together, and missed that a, b and old are one event.
    export(cfg, data, [
        card("a", access="paywalled", cluster_id="c", cluster_size=2, cluster_sources=["Outlet a", "Outlet c"]),
        card("b"),
        card("c", cluster_size=2, cluster_sources=["Outlet a", "Outlet c"]),
        card("old", days=1),
        card("noise", tier="NOISE", cluster_id="c"),
    ], {"a": 0, "b": 10, "c": 90, "old": 5})
    assert events.write(cfg, data) == {"stories": 4, "events": 2}

    week = {c["id"]: c for c in read(data, "index-7d.json")["items"]}
    assert {i: c["cluster_id"] for i, c in week.items()} == {"a": "old", "b": "old", "old": "old", "c": "c", "noise": "c"}
    assert week["a"]["cluster_size"] == 3
    assert set(week["b"]["cluster_sources"]) == {"Outlet a", "Outlet b", "Outlet old"}
    assert "cluster_size" not in week["c"] and "cluster_sources" not in week["c"]
    assert week["a"]["free_link"]["outlet"] in ("Outlet b", "Outlet old") and week["a"]["access"] == "paywalled"
    assert "access" not in week["b"] and "free_link" not in week["b"]
    assert "grouped" not in week["noise"] and all(c["grouped"] for i, c in week.items() if i != "noise")
    assert [c for c in read(data, "index-today.json")["items"]] == [week[i] for i in ("a", "b", "c", "noise")]

    detail = read(data, "detail/2026-12-20.json")
    assert {o["outlet"] for o in detail["b"]["also"]} == {"Outlet a", "Outlet old"}
    assert "also" not in detail["c"] and detail["c"]["words"] == 5


def test_a_missing_vector_or_no_time_leaves_the_files_alone(cfg, tmp_path, caplog, capsys) -> None:
    data = tmp_path / "data"
    export(cfg, data, [card("a"), card("b")], {"a": 0})
    before = {p: p.read_bytes() for p in data.rglob("*.json")}
    with pytest.raises(RelatedError, match="1 of 2 stories have no vector"):
        events.write(cfg, data)
    private_site._add_events(cfg, data)  # does not raise
    assert "no event list this time" in caplog.text and "groups the stories itself" in capsys.readouterr().out
    store = Vectors(vectors_path(cfg))
    store.save([Story("b", "", "", "h", "b", "2026-12-20", 0, "", frozenset(), "T3")], [at(0)])
    store.close()
    cfg.events.budget_secs = 0
    with pytest.raises(TimeUp):
        events.write(cfg, data)
    assert {p: p.read_bytes() for p in data.rglob("*.json")} == before


def test_off_unless_switched_on(cfg, tmp_path, monkeypatch) -> None:
    assert EventsConfig().enabled is False
    asked: list[Path] = []
    monkeypatch.setattr(events, "write", lambda cfg, data: asked.append(data))
    cfg.events.enabled = False
    private_site._add_events(cfg, tmp_path)
    assert asked == []
    cfg.events.enabled = True
    private_site._add_events(cfg, tmp_path)
    assert asked == [tmp_path]


# ── with Related stories, as a deploy runs them ──────────────────────────────

@pytest.fixture
def site(cfg, tmp_path, monkeypatch):
    """Three close reports. The pipeline grouped "mate" with "one" and left "two" apart.
    By meaning "one" and "two" are one event, and "mate", which names nothing, is its own."""
    cfg.output.root = str(tmp_path / "db")
    cfg.previous.archive = str(tmp_path / "archive.db")
    Database.from_config(cfg).init_schema()
    monkeypatch.setattr(related, "EmbeddingServer", FakeServer)
    FakeServer.ok = True
    add(cfg, "one", "a")
    add(cfg, "two", "a")
    add(cfg, "mate", "a", names=(), cluster="one")
    add(cfg, "past", "a", age=20)
    tap(cfg, "t1", "two", "more")
    assert related.fill(cfg, now=_NOW) == 0
    monkeypatch.setattr(related, "write", partial(related.write, now=_NOW))
    for step in ("scores", "stories", "house_trades", "disclosures", "top_traders", "insiders",
                 "story_trades", "funds"):
        monkeypatch.setattr(private_site, f"_add_{step}", lambda cfg, data: None)
    monkeypatch.setattr(private_site, "build_frontend", lambda: tmp_path)
    monkeypatch.setattr(private_site, "assemble", lambda s, dist, data, work: data)
    work = tmp_path / "work" / "data"

    def deploy() -> tuple[dict | None, dict]:
        """(related.json, {id: card}) of one deploy that uploads nothing."""
        assert private_site.deploy(cfg, send=False, work=work.parent) == 0
        week = {c["id"]: c for c in read(work, "index-7d.json")["items"]}
        return read(work, related.NAME) if (work / related.NAME).exists() else None, week

    return deploy


def mates(found: dict) -> dict[str, set[str]]:
    return {i: set(others) for i, others in found["stories"].items()}


def test_no_story_lists_a_report_of_its_own_new_event(site) -> None:
    found, week = site()
    assert week["one"]["cluster_id"] == week["two"]["cluster_id"] != week["mate"]["cluster_id"]
    for story, others in found["stories"].items():
        assert week[story]["cluster_id"] not in {week[i]["cluster_id"] for i in others}
    assert "mate" in mates(found)["one"]  # a former group-mate, separated, can be listed
    assert "one" not in found["taps"] and found["taps"]["mate"]["id"] == "two"


def test_when_grouping_fails_the_old_groups_are_used(cfg, site) -> None:
    cfg.events.budget_secs = 0
    found, week = site()
    assert not any("grouped" in c for c in week.values())
    assert mates(found) == {"one": {"two"}, "two": {"mate"}, "mate": {"two"}}
    assert found["taps"]["one"]["id"] == "two"


def test_with_events_off_the_old_groups_are_used(cfg, site, monkeypatch) -> None:
    cfg.events.enabled = False
    monkeypatch.setattr(events, "write", lambda cfg, data: pytest.fail("events are off"))
    found, _ = site()
    assert mates(found) == {"one": {"two"}, "two": {"mate"}, "mate": {"two"}}
    assert found["taps"]["one"]["id"] == "two"


@pytest.mark.parametrize("broken", ["_embed", "build"])
def test_a_failure_in_related_stories_does_not_stop_grouping(site, monkeypatch, broken) -> None:
    def fail(*args, **kwargs):
        raise RelatedError("broken")

    monkeypatch.setattr(related, broken, fail)
    found, week = site()
    assert found is None and all(c["grouped"] for c in week.values() if c["id"] != "past")


def test_the_time_grouping_takes_is_not_taken_from_related_stories(cfg, site, monkeypatch) -> None:
    clock = {"now": 0.0}
    monkeypatch.setattr(related.time, "monotonic", lambda: clock["now"])
    real = events.write

    def slow(profile, data):
        real(profile, data)
        clock["now"] += cfg.related.budget_secs + 1

    monkeypatch.setattr(events, "write", slow)
    assert "mate" in mates(site()[0])["one"]


# ── the test of real stories (scripts/event_pairs.py) ────────────────────────

def test_the_labeller_sees_nothing_of_the_methods(cfg, tmp_path, monkeypatch) -> None:
    data = tmp_path / "data"
    export(cfg, data, [card(i) for i in "abcd"], {"a": 0, "b": 10, "c": 80, "d": 90})
    monkeypatch.setattr(event_pairs.Week, "app", lambda self: {("a", "c")})
    week = event_pairs.Week(data, vectors_path(cfg), str(_PROFILE))
    event_pairs.pool(week, tmp_path / "out", 150)
    rows = [json.loads(x) for x in (tmp_path / "out" / "pairs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows
    assert {k for r in rows for k in r} == {"pair", "a", "b"}
    assert {k for r in rows for s in "ab" for k in r[s]} == {"title", "enrich_summary", "feed_name", "published_at"}


def test_the_halves_share_no_story() -> None:
    chosen = [("a", "b"), ("b", "c"), ("d", "e"), ("f", "g")]
    half = event_pairs.halves(chosen, event_pairs.random.Random(1))
    sides = {s: {i for p in chosen if half[p] == s for i in p} for s in ("tune", "final")}
    assert set(half) == set(chosen) and not sides["tune"] & sides["final"]
    assert len({half[p] for p in chosen}) == 2


def test_the_floor_finds_the_most_with_at_most_one_in_twenty_wrong() -> None:
    def c(tp: int, fp: int) -> dict[str, float]:
        return {"tp": tp, "fp": fp, "precision": tp / (tp + fp)}

    assert event_pairs.pick_floor({0.5: c(30, 5), 0.6: c(20, 1), 0.65: c(20, 0), 0.7: c(9, 0)}) == 0.65
    assert event_pairs.pick_floor({0.5: c(8, 2), 0.6: c(8, 1)}) == 0.6
