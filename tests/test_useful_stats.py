"""Rising, Sources and the daily totals: the rules, and that the public export says
nothing about the owner. Every name and headline here is invented."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from harvester import export, history, outlets
from harvester.config import load_profile
from harvester.export import export_site
from harvester.names import Tidier
from harvester.publish import PublishError, _check_export
from harvester.rising import rising
from harvester.store.db import Database

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
_DAY = "2026-12-20"
_NOW = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)
_FEEDS = ("BBC World News", "France 24", "Al Jazeera", "Axios")


def _art(aid: str, days_ago: int = 0, feed: str = "Axios", names: tuple[str, ...] = (),
         event: str | None = None, **more: Any) -> dict[str, Any]:
    when = (_NOW - timedelta(days=days_ago)).isoformat()
    return {"id": aid, "cluster_id": event or aid, "feed_name": feed, "fetched_at": when,
            "published_at": when, "tier": "T2", "entities": list(names), "tags": [],
            "category": "world", **more}


def _wave(name: str, events: int, days_ago: int = 0, outlets_: int = 3, start: str = "") -> list[dict]:
    return [_art(f"{start}{name}{days_ago}-{i}", days_ago, _FEEDS[i % outlets_], (name,), title=f"{name} speaks")
            for i in range(events)]


def _names(found: dict) -> list[str]:
    return [n["name"] for n in found["names"]]


# A story in each of the seven days before, so each has something to compare with.
_WEEK = [_art(f"base{d}", d) for d in range(1, 8)]


def test_rising_needs_four_events_three_outlets_and_twice_the_usual() -> None:
    steady = [a for d in range(1, 8) for a in _wave("Steady Sam", 3, d)]
    articles = [
        *_WEEK, *steady,
        *_wave("Ada Example", 4),
        *_wave("Three Events", 3),
        *_wave("Two Outlets", 5, outlets_=2),
        *_wave("Steady Sam", 5),
    ]
    found = rising(articles, _DAY)
    assert _names(found) == ["Ada Example"]
    assert found["days_before"] == 7
    assert found["names"][0] == {
        "name": "Ada Example", "events": 4, "usual": 0.0,
        "outlets": ["Al Jazeera", "BBC", "France 24"], "ids": found["names"][0]["ids"],
    }
    assert len(found["names"][0]["ids"]) == 4
    # Twice 3 a day is 6.
    assert "Steady Sam" in _names(rising([*articles, *_wave("Steady Sam", 1, start="x")], _DAY))


def test_rising_counts_events_not_stories() -> None:
    one_event = [_art(f"s{i}", 0, _FEEDS[i % 4], ("Ada Example",), event="e") for i in range(9)]
    assert not _names(rising([*_WEEK, *one_event], _DAY))


def test_rising_needs_the_name_in_two_headlines() -> None:
    def titled(titles: list[str]) -> list[dict]:
        wave = _wave("Ada Example", 4)
        return [*_WEEK, *({**a, "title": t} for a, t in zip(wave, titles, strict=True))]

    passing = "Ministers meet again"
    assert not _names(rising(titled([passing] * 4), _DAY))
    assert not _names(rising(titled(["Ada Example resigns", passing, passing, passing]), _DAY))
    # The surname alone is enough.
    assert _names(rising(titled(["Ada Example resigns", "Example's rivals react", passing, passing]), _DAY))


def test_a_name_is_found_in_a_headline_by_its_other_spellings() -> None:
    tidy = Tidier(["United Nations", "South Africa"], {"United Nations": ["UN"]})
    assert tidy.in_headline(tidy.key("United Nations"), "UN races to replace its chief")
    # "Africa" is not South Africa, and part of a word is not the name.
    assert not tidy.in_headline("south africa", "Africa's biggest mine closes")
    assert not tidy.in_headline(tidy.key("United Nations"), "Unrest grows")


def test_rising_leaves_out_noise_and_muted_topics_and_says_when_it_cannot_compare() -> None:
    noise = [{**a, "tier": "NOISE"} for a in _wave("Noisy Ned", 6)]
    muted = [{**a, "tags": ["golf"]} for a in _wave("Golf Gail", 6)]
    assert _names(rising([*_WEEK, *noise, *muted], _DAY)) == ["Golf Gail"]
    assert not _names(rising([*_WEEK, *muted], _DAY, muted={"golf"}))
    assert rising(_wave("Ada Example", 6), _DAY) == {"day": _DAY, "days_before": 0, "names": []}


def test_rising_stops_at_ten() -> None:
    articles = [*_WEEK] + [a for i in range(12) for a in _wave(f"Person{chr(65 + i)} Example", 4)]
    assert len(rising(articles, _DAY)["names"]) == 10


def test_several_feeds_of_one_publisher_are_one_outlet() -> None:
    feeds = ["Guardian Man United", "Guardian Premier League", "The Guardian World", "Axios"]
    stories = [_art(f"g{i}", 0, f, ("Ada Example",)) for i, f in enumerate(feeds)]
    assert not _names(rising([*_WEEK, *stories], _DAY))


def test_names_are_tidied() -> None:
    joined = {"Donald Trump": ["Trump"], "United States": ["U.S.", "US"]}
    mentions = [
        "Ada Example", "Ada Example", "ada example", "President Ada Example", "Example",
        "Trump", "President Trump", "Donald Trump", "U.S.", "US", "United States",
        "Vice President Vale", "JD Vale", "JD Vale",
        "andy_sample", "Andy Sample", "President's Cup",
    ]
    tidy = Tidier(mentions, joined)
    assert {tidy.shown(tidy.key(m)) for m in mentions[:5]} == {"Ada Example"}
    assert {tidy.shown(tidy.key(m)) for m in mentions[5:8]} == {"Donald Trump"}
    assert {tidy.shown(tidy.key(m)) for m in mentions[8:11]} == {"United States"}
    assert tidy.shown(tidy.key("Vice President Vale")) == "JD Vale"
    assert tidy.shown(tidy.key("andy_sample")) == "Andy Sample"
    assert tidy.shown(tidy.key("President's Cup")) == "President's Cup"
    assert tidy.keys(["Trump", "Donald Trump"]) == {"donald trump"}


def test_a_lone_surname_joins_only_one_person() -> None:
    two = Tidier(["Ada Example", "Bo Example", "Example"])
    assert two.shown(two.key("Example")) == "Example"
    # Places, teams and a word far commoner on its own are not surnames.
    mentions = ["Ali France", "France", "Real Sample", "Sample", "Police Scotland", "Scotland",
                "Rare Widget", "Widget", "Widget", "Jo McWidget", "McWidget's"]
    tidy = Tidier(mentions)
    for word in ("France", "Sample", "Scotland", "Widget"):
        assert tidy.shown(tidy.key(word)) == word
    assert tidy.shown(tidy.key("McWidget's")) == "McWidget's"


def _event(times: dict[str, int], name: str = "e") -> list[dict]:
    """One event: {feed: minutes after noon it published}."""
    noon = _NOW.replace(hour=12)
    return [_art(f"{name}-{feed}", 0, feed, event=name,
                 published_at=(noon + timedelta(minutes=m)).isoformat())
            for feed, m in times.items()]


@pytest.mark.parametrize(("lead", "first"), [
    (9, None), (10, "Axios"), (24 * 60, "Axios"), (24 * 60 + 1, None),
])
def test_first_needs_a_lead_of_ten_minutes_to_a_day(lead: int, first: str | None) -> None:
    [(_, found)] = outlets.shared_events(_event({"Axios": 0, "France 24": lead, "Al Jazeera": lead + 5}))
    assert found == first


def test_first_is_not_against_the_same_publisher() -> None:
    assert outlets.shared_events(_event({"BBC World News": 0, "BBC Sport": 60})) == []


def test_first_is_shown_only_with_twenty_shared_events(monkeypatch: pytest.MonkeyPatch) -> None:
    # Off for now (outlets.py), so nothing about it is exported.
    monkeypatch.setattr(outlets, "SHOW_FIRST", True)
    articles = [a for i in range(20) for a in _event({"Axios": 0, "France 24": 30}, f"e{i}")]
    articles += [a for i in range(19) for a in _event({"Al Jazeera": 0, "Wired": 30}, f"f{i}")]
    feeds = ["Axios", "France 24", "Al Jazeera", "Wired"]
    found = outlets.report(articles, _DAY, feeds, {}, {"Axios": (20, 3)})
    lines = {line["name"]: line for line in found["outlets"]}
    assert (lines["Axios"]["shared"], lines["Axios"]["first"]) == (20, 20)
    assert lines["France 24"]["first"] == 0
    assert lines["Al Jazeera"]["shared"] == 19 and "first" not in lines["Al Jazeera"]
    assert (lines["Axios"]["count"], lines["Axios"]["notable"]) == (20, 3)
    assert set(lines["Axios"]) <= set(outlets.PUBLIC_FIELDS)


def _dump(path: Path) -> list[str]:
    con = sqlite3.connect(path)
    try:
        return list(con.iterdump())
    finally:
        con.close()


def test_totals_survive_repeats_and_deleted_stories(tmp_path: Path) -> None:
    path = tmp_path / "history" / "daily.db"
    day = [
        _art("a", 0, "Axios", ("Ada Example",), tier="T1", follows=["x"], interests=[]),
        _art("b", 0, "Axios", ("Ada Example",), event="a", follows=[], interests=["ai"]),
        _art("c", 0, "France 24", (), tier="T3"),
        _art("n", 0, "France 24", (), tier="NOISE"),
    ]
    history.update(path, "p", day)
    history.update_matched(path, "p", day)
    before = _dump(path)
    history.update(path, "p", day)
    history.update_matched(path, "p", day)
    assert _dump(path) == before
    assert history.totals(path, "p", _DAY, _DAY) == {"Axios": (2, 2), "France 24": (1, 0)}
    assert history.matched_totals(path, "p", _DAY, _DAY) == {"Axios": (1, 1), "France 24": (0, 0)}

    # Noise, then everything but one story, is deleted: the day keeps what it had.
    for held in (day[:3], day[:1]):
        history.update(path, "p", held)
        history.update_matched(path, "p", held)
        assert _dump(path) == before

    con = sqlite3.connect(path)
    assert con.execute("SELECT name, events FROM names").fetchall() == [("Ada Example", 1)]
    con.close()


def test_totals_leave_out_days_that_do_not_compare_or_are_already_thinned(tmp_path: Path) -> None:
    path = tmp_path / "daily.db"
    articles = [_art("new", 0), _art("before-the-prompt", 11), _art("thinned", 5)]
    history.update(path, "p", articles, keep_days=3)
    con = sqlite3.connect(path)
    assert con.execute("SELECT DISTINCT day FROM stories").fetchall() == [(_DAY,)]
    con.close()


# ── through the export ────────────────────────────────────────────────────────

def _add(db: Database, aid: str, days_ago: int, feed: str, tags: str = "[]") -> None:
    when = (_NOW - timedelta(days=days_ago)).isoformat()
    with db._conn() as con:
        con.execute(
            "INSERT INTO articles (id, feed_name, url, title, published_at, fetched_at, status,"
            " cluster_id) VALUES (?,?,?,?,?,?,'enriched',?)",
            (aid, feed, f"https://example.org/{aid}", f"Ada Example at the Lakers {aid}", when, when, aid),
        )
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score,"
            " tags, model, prompt_version, enriched_at, entities, niches)"
            " VALUES (?,'Invented.','T2','neutral',0.0,?,'m','v1',?,'[\"Ada Example\"]','[\"ai\"]')",
            (aid, tags, when),
        )


@pytest.fixture
def cfg(tmp_path: Path):
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    for i in range(4):
        _add(db, f"t{i}", 0, _FEEDS[i], '["ai"]')
    _add(db, "earlier", 1, "Axios")
    return cfg


def _read(out: Path, name: str) -> Any:
    return json.loads((out / "data" / name).read_text(encoding="utf-8"))


def test_the_public_export_says_nothing_about_the_owner(cfg, tmp_path: Path) -> None:
    public, private = tmp_path / "public", tmp_path / "private"
    export_site(cfg, out_dir=str(public))
    totals = _dump(history.history_path(cfg))
    assert history.history_path(cfg) == tmp_path / "history" / "daily.db"
    export_site(cfg, out_dir=str(private), private=True)

    for line in _read(public, "sources.json")["outlets"]:
        assert set(line) <= set(outlets.PUBLIC_FIELDS)
    axios = {x["name"]: x for x in _read(private, "sources.json")["outlets"]}["Axios"]
    assert (axios["count"], axios["follows"], axios["interests"]) == (2, 2, 1)
    assert _read(public, "rising.json") == _read(private, "rising.json")
    assert _names(_read(public, "rising.json")) == ["Ada Example"]
    assert _check_export(public / "data") == 5

    # The private export adds only the matches; the public one writes them never.
    after = _dump(history.history_path(cfg))
    assert [r for r in after if "matched" not in r] == [r for r in totals if "matched" not in r]
    assert not any(r.startswith('INSERT INTO "matched"') for r in totals)
    export_site(cfg, out_dir=str(public))
    export_site(cfg, out_dir=str(private), private=True)
    assert _dump(history.history_path(cfg)) == after


@pytest.mark.parametrize("field", ["follows", "interests", "anything_new"])
def test_publish_refuses_owner_columns_in_sources(tmp_path: Path, field: str) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "meta.json").write_text('{"total_articles": 1}', encoding="utf-8")
    (data / "index-today.json").write_text("{}", encoding="utf-8")
    (data / "sources.json").write_text(
        json.dumps({"outlets": [{"name": "Axios", field: 1}]}), encoding="utf-8")
    with pytest.raises(PublishError, match="never go to GitHub"):
        _check_export(data)


def test_a_failing_figure_does_not_stop_the_export(cfg, tmp_path: Path, monkeypatch,
                                                    caplog: pytest.LogCaptureFixture) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("broken on purpose")

    monkeypatch.setattr(history, "update", broken)
    monkeypatch.setattr(export, "rising", broken)
    export_site(cfg, out_dir=str(tmp_path / "out"))
    assert not (tmp_path / "out" / "data" / "rising.json").exists()
    assert (tmp_path / "out" / "data" / "meta.json").exists()
    assert "no Rising list this time" in caplog.text
