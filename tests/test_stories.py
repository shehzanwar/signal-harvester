"""Followed stories: the line rule, the taps, the kept days, and what must stay private.

All stories and names here are made up. The line cases are shared with
frontend/test/stories.test.ts.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harvester import private_site
from harvester.config import ProfileConfig, load_profile
from harvester.export import export_site
from harvester.personal import replay
from harvester.publish import PublishError, publish_data
from harvester.store.db import Database
from harvester.stories import (
    MAX_STORIES,
    STORE_NAME,
    item_of,
    lines,
    load_store,
    pick,
    story_from_tap,
    update_store,
)
from harvester.story_export import store_path, write_stories
from harvester.taps import pull_taps
from tests.test_personal import SETTINGS

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
_CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "story_cases.json").read_text(encoding="utf-8")
)
_NOW = datetime.now(UTC)
SUBJECT = "Zorblat"


def _articles() -> list[dict]:
    return [{"fetched_at": a["published_at"], **a} for a in _CASES["articles"]]


@pytest.mark.parametrize("case", _CASES["cases"], ids=lambda c: c["name"])
def test_lines(case: dict) -> None:
    story = story_from_tap(json.dumps(case["tap"]), "2026-12-07T00:00:00Z")
    assert story
    got = [
        [day, line["id"], [o["id"] for o in others]]
        for day, line, others in lines(pick(story, [item_of(a) for a in _articles()]))
    ]
    assert got == case["expect"]


def _tap(n: int, action: str, value: str) -> dict:
    return {"id": str(n), "action": action, "value": value, "article_id": None,
            "created_at": f"2026-12-07T00:00:{n:02d}Z"}


def test_taps_follow_change_stop_and_undo() -> None:
    taps = [
        _tap(1, "follow_story", '{"name":"Vantor"}'),
        _tap(2, "follow_story", '{"id":"vantor","name":"Vantor","needs":["Zentrum"]}'),
    ]
    state = replay(taps, [])
    assert state.stories["vantor"].needs == ("zentrum",)
    assert state.stories["vantor"].since == "2026-12-07T00:00:01Z"
    assert not state.follows  # no story's score moves
    stopped = [*taps, _tap(3, "unfollow_story", "vantor")]
    assert not replay(stopped, []).stories
    assert replay(stopped, []).dropped_stories == {"vantor"}
    assert replay([*stopped, _tap(4, "undo", "3")], []).stories


def test_damaged_taps_and_the_limit() -> None:
    bad = [_tap(i, "follow_story", v) for i, v in enumerate(("nonsense", "[]", '{"name":"ab"}', "{}"))]
    assert not replay(bad, []).stories
    many = [_tap(i, "follow_story", f'{{"name":"Subject {i}"}}') for i in range(MAX_STORIES + 3)]
    assert len(replay(many, []).stories) == MAX_STORIES


# ── kept while followed ──────────────────────────────────────────────────────

def _add(db: Database, aid: str, title: str, days_ago: float, tier: str = "T3") -> None:
    when = (_NOW - timedelta(days=days_ago)).isoformat()
    with db._conn() as con:
        con.execute(
            "INSERT INTO articles (id, feed_name, url, title, published_at, fetched_at, status)"
            " VALUES (?, 'BBC World News', ?, ?, ?, ?, 'enriched')",
            (aid, f"https://example.org/{aid}", title, when, when),
        )
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score,"
            " tags, model, prompt_version, enriched_at)"
            " VALUES (?, 'summary', ?, 'neutral', 0.0, '[]', 'm', 'v1', ?)",
            (aid, tier, when),
        )


def _delete(db: Database, aid: str) -> None:
    with db._conn() as con:
        con.execute("DELETE FROM enrichments WHERE article_id = ?", (aid,))
        con.execute("DELETE FROM articles WHERE id = ?", (aid,))


@pytest.fixture
def cfg(tmp_path: Path) -> ProfileConfig:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    _add(db, "start", f"{SUBJECT} crisis begins", 30)
    _add(db, "now", f"{SUBJECT} crisis deepens", 1)
    return cfg


def _follow(cfg: ProfileConfig, tap_id: str = "t1", action: str = "follow_story",
            value: str = f'{{"name":"{SUBJECT}"}}') -> None:
    with Database.from_config(cfg)._conn() as con:
        con.execute(
            "INSERT INTO feedback (id, action, value, created_at, pulled_at) VALUES (?,?,?,?,?)",
            (tap_id, action, value, _NOW.isoformat(), _NOW.isoformat()),
        )


def _titles(folder: Path) -> list[str]:
    data = json.loads((folder / "stories.json").read_text(encoding="utf-8"))
    return [i["title"] for i in data["stories"][SUBJECT.lower()]["items"]]


def test_a_story_older_than_the_clean_up_keeps_its_beginning(cfg: ProfileConfig, tmp_path: Path) -> None:
    _follow(cfg)
    write_stories(cfg, tmp_path)
    db = Database.from_config(cfg)
    _delete(db, "start")  # T3 is deleted after 21 days
    write_stories(cfg, tmp_path)
    assert _titles(tmp_path) == [f"{SUBJECT} crisis deepens", f"{SUBJECT} crisis begins"]


def test_stopping_forgets_it_and_an_unknown_one_is_kept(cfg: ProfileConfig, tmp_path: Path) -> None:
    _follow(cfg)
    write_stories(cfg, tmp_path)
    path = store_path(cfg)
    # A database with no taps at all, as after a restore: nothing is thrown away.
    update_store(path, [], [], [])
    assert SUBJECT.lower() in load_store(path)
    _follow(cfg, "t2", "unfollow_story", SUBJECT.lower())
    write_stories(cfg, tmp_path)
    assert load_store(path) == {}


def test_a_mistaken_edit_loses_nothing(cfg: ProfileConfig, tmp_path: Path) -> None:
    _follow(cfg)
    write_stories(cfg, tmp_path)
    _delete(Database.from_config(cfg), "start")
    _follow(cfg, "t2", value=f'{{"id":"{SUBJECT.lower()}","name":"Elsewhere"}}')
    write_stories(cfg, tmp_path)
    assert _titles(tmp_path) == []
    _follow(cfg, "t3", value=f'{{"id":"{SUBJECT.lower()}","name":"{SUBJECT}"}}')
    write_stories(cfg, tmp_path)
    assert f"{SUBJECT} crisis begins" in _titles(tmp_path)


def test_missing_and_damaged_store(cfg: ProfileConfig, tmp_path: Path) -> None:
    _follow(cfg)
    write_stories(cfg, tmp_path)
    path = store_path(cfg)
    assert path.name == STORE_NAME
    _delete(Database.from_config(cfg), "start")
    _add(Database.from_config(cfg), "later", f"{SUBJECT} talks", 0)
    write_stories(cfg, tmp_path)  # this write leaves a .bak that has the beginning
    path.write_text("{ half a file", encoding="utf-8")
    write_stories(cfg, tmp_path)
    assert f"{SUBJECT} crisis begins" in _titles(tmp_path)
    assert list(path.parent.glob("followed-stories.corrupt-*.json"))
    # Both gone: rebuilt from what the database still holds.
    path.unlink()
    path.with_suffix(".bak").unlink()
    write_stories(cfg, tmp_path)
    assert f"{SUBJECT} crisis begins" not in _titles(tmp_path)


def test_a_failure_never_stops_the_upload(
    cfg: ProfileConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    def boom(*_: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(private_site, "write_stories", boom)
    private_site._add_stories(cfg, tmp_path)
    assert "no followed stories this time" in capsys.readouterr().out


def test_a_second_device_gets_the_same_stories_after_the_next_run(cfg: ProfileConfig, tmp_path: Path) -> None:
    sent = [{"id": "11111111-1111-1111-1111-111111111111", "article_id": "now", "action": "follow_story",
             "value": f'{{"name":"{SUBJECT}","needs":["crisis"]}}', "created_at": _NOW.isoformat()}]

    def site(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            sent.clear()
            return httpx.Response(200, json={"deleted": 1})
        return httpx.Response(200, json={"taps": sent})

    client = httpx.Client(transport=httpx.MockTransport(site), base_url="https://p.pages.dev")
    assert pull_taps(cfg, SETTINGS, client) == 0
    out = tmp_path / "out"
    export_site(cfg, out_dir=str(out), private=True)
    write_stories(cfg, out / "data")
    personal = json.loads((out / "data" / "personal.json").read_text(encoding="utf-8"))
    assert [(s["id"], s["needs"]) for s in personal["stories"]] == [(SUBJECT.lower(), ["crisis"])]
    assert len(_titles(out / "data")) == 2


def test_the_public_demo_never_has_them(cfg: ProfileConfig, tmp_path: Path) -> None:
    _follow(cfg, value=f'{{"name":"{SUBJECT}","also":["Quuxland"]}}')
    write_stories(cfg, tmp_path)  # the private store exists, beside the database
    out = tmp_path / "public"
    export_site(cfg, out_dir=str(out))
    data = out / "data"
    assert not list(data.rglob("stories.json"))
    assert not list(data.rglob(STORE_NAME))
    everything = "".join(p.read_text(encoding="utf-8") for p in data.rglob("*.json"))
    assert "Quuxland" not in everything and "quuxland" not in everything
    assert '"stories"' not in everything
    # And a folder that did hold the file is refused.
    (data / "stories.json").write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError, match="stories.json"):
        publish_data(out, push=False)


def test_timeline_headlines_are_shown_without_html_codes(cfg: ProfileConfig, tmp_path: Path) -> None:
    _add(Database.from_config(cfg), "coded", f"{SUBJECT} &amp;lt; Pe&ntilde;a", 2)
    _follow(cfg)
    write_stories(cfg, tmp_path)
    assert f"{SUBJECT} &lt; Peña" in _titles(tmp_path)
    # The kept copy stays as it came, so a later upload does not decode it twice.
    write_stories(cfg, tmp_path)
    assert f"{SUBJECT} &lt; Peña" in _titles(tmp_path)
