"""Previous coverage (harvester/previous.py), on made-up stories with a fake embedding server.

No model, no server process: a story's vector comes from the first word of its summary.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest

from harvester import backup, previous, private_site, related
from harvester.config import PreviousConfig, ProfileConfig, load_profile
from harvester.export import export_site
from harvester.publish import PublishError, publish_data
from harvester.store.db import Database
from tests.test_related import _NOW, _PROFILE, _VECTORS, FakeServer, tap

# Against "a": "b" 0.8, "e" 0.65, "c" 0.5, "d" 0.
_EXTRA = {"e": [0.65, 0.76, 0.0]}


@pytest.fixture(autouse=True)
def fake_server(monkeypatch):
    FakeServer.starts, FakeServer.texts, FakeServer.ok = 0, [], True
    monkeypatch.setattr(related, "EmbeddingServer", FakeServer)
    monkeypatch.setattr("tests.test_related._VECTORS", {**_VECTORS, **_EXTRA})


@pytest.fixture
def cfg(tmp_path: Path) -> ProfileConfig:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    cfg.related.vectors = str(tmp_path / "related" / "vectors.db")
    cfg.previous.archive = str(tmp_path / "related" / "archive.db")
    Database.from_config(cfg).init_schema()
    return cfg


def add(
    cfg: ProfileConfig, aid: str, kind: str, *, age: int = 0, names: tuple[str, ...] = ("Acme Corp",),
    cluster: str | None = None, source: str = "BBC World News", tier: str = "T2", tags: tuple[str, ...] = (),
) -> None:
    when = (_NOW - timedelta(days=age)).isoformat()
    with Database.from_config(cfg)._conn() as con:
        con.execute(
            "INSERT INTO articles (id, feed_name, url, title, fetched_at, published_at, status, cluster_id)"
            " VALUES (?,?,?,?,?,?,'enriched',?)",
            (aid, source, f"https://example.org/{aid}", f"Headline {aid}", when, when, cluster),
        )
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score,"
            " tags, entities, model, prompt_version, raw_response, enriched_at)"
            " VALUES (?,?,?,'neutral',0,?,?,'m','v','{}',?)",
            (aid, f"{kind} summary of {aid}", tier, json.dumps(list(tags)), json.dumps(list(names)), when),
        )


def run(cfg: ProfileConfig, tmp_path: Path) -> dict:
    out = tmp_path / "data"
    out.mkdir(exist_ok=True)
    assert previous.fill(cfg, now=_NOW) == 0
    previous.write(cfg, out, now=_NOW)
    return json.loads((out / previous.NAME).read_text(encoding="utf-8"))


def test_only_older_critical_and_notable_stories_with_what_is_shown(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "old", "a", age=30)
    add(cfg, "lesser", "a", age=30, tier="T3")
    add(cfg, "week", "a", age=6)  # still in the week, so Related stories has it
    found = run(cfg, tmp_path)
    assert found["stories"]["new"] == ["old"]
    item = found["items"]["old"]
    assert item["title"] == "Headline old" and item["outlet"] == "BBC World News"
    assert item["url"] == "https://example.org/old" and item["summary"] == "a summary of old"
    assert item["date"].startswith("2026-11-20")


def test_the_similarity_line(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "at065", "e", age=20)
    add(cfg, "at050", "c", age=40)
    assert run(cfg, tmp_path)["stories"]["new"] == ["at065"]


def test_a_shared_name_is_needed_and_a_surname_counts(cfg, tmp_path) -> None:
    add(cfg, "new", "a", names=("Donald Trump", "Golf"))
    add(cfg, "other", "a", age=20, names=("Jane Doe",))
    add(cfg, "none", "a", age=30, names=())
    add(cfg, "surname", "a", age=40, names=("Trump",))
    assert run(cfg, tmp_path)["stories"]["new"] == ["surname"]


def test_a_broad_name_alone_needs_more(cfg, tmp_path) -> None:
    names = ("Canada", "US government")
    add(cfg, "new", "a", names=names)
    add(cfg, "near", "e", age=20, names=names)  # 0.65: not enough on a country
    add(cfg, "close", "b", age=30, names=names)  # 0.8
    add(cfg, "specific", "e", age=40, names=("Canada", "Acme Corp"))
    add(cfg, "new2", "a", names=("Canada", "Acme Corp"), cluster="n2")
    found = run(cfg, tmp_path)["stories"]
    assert found["new"] == ["close"]
    assert "specific" in found["new2"]
    assert previous.is_broad("united states") and previous.is_broad("u s military")
    assert not previous.is_broad("acme corp")


def test_three_at_most_one_per_event_and_never_the_storys_own(cfg, tmp_path) -> None:
    add(cfg, "new", "a", cluster="x")
    add(cfg, "own", "a", age=20, cluster="x")
    for n in range(2):
        add(cfg, f"y{n}", "a", age=30 + n, cluster="y")
    for n in range(5):
        add(cfg, f"z{n}", "a", age=50 + 10 * n)
    found = run(cfg, tmp_path)["stories"]["new"]
    assert len(found) == 3 and "own" not in found
    assert len({i for i in found if i.startswith("y")}) <= 1


def test_different_weeks_come_before_one_week() -> None:
    close = [(0.9, "2026-11-10", "a"), (0.89, "2026-11-11", "b"), (0.88, "2026-11-12", "c"),
             (0.7, "2026-09-01", "d"), (0.65, "2026-08-01", "e")]
    assert previous.pick(close) == ["a", "d", "e"]
    assert previous.pick(close[:3]) == ["c", "b", "a"]  # one week, when nothing else fits; newest first


def test_newest_first_by_the_date_shown(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "first", "a", age=20)
    add(cfg, "second", "a", age=30)
    with Database.from_config(cfg)._conn() as con:  # fetched later than it was published
        con.execute("UPDATE articles SET published_at='2026-10-01T00:00:00+00:00' WHERE id='first'")
    assert run(cfg, tmp_path)["stories"]["new"] == ["second", "first"]


def test_nothing_related_stories_lists_is_repeated(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "old", "a", age=30, cluster="e1")
    add(cfg, "older", "a", age=60, cluster="e2")
    run(cfg, tmp_path)
    out = tmp_path / "data"
    # Related stories naming a story of the same event as "old".
    add(cfg, "shown", "a", cluster="e1")
    (out / related.NAME).write_text(json.dumps({"stories": {"new": ["shown"]}, "taps": {}}), encoding="utf-8")
    assert previous.write(cfg, out, now=_NOW)["stories"]["new"] == ["older"]


def test_mutes_are_respected_and_critical_stories_stay(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "src", "a", age=20, source="Muted Outlet")
    add(cfg, "tag", "a", age=30, tags=("Golf",))
    add(cfg, "crit", "a", age=40, source="Muted Outlet", tier="T1")
    add(cfg, "plain", "a", age=50)
    tap(cfg, "m1", None, "mute_source", value="Muted Outlet")
    tap(cfg, "m2", None, "mute_topic", value="golf")
    assert run(cfg, tmp_path)["stories"]["new"] == ["crit", "plain"]


def test_a_mute_made_after_the_list_applies(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "old", "a", age=20, source="Muted Outlet")
    assert run(cfg, tmp_path)["stories"]["new"] == ["old"]
    tap(cfg, "m1", None, "mute_source", value="Muted Outlet")
    assert previous.write(cfg, tmp_path / "data", now=_NOW)["stories"] == {}


def test_a_story_the_main_database_deleted_is_still_listed(cfg, tmp_path) -> None:
    add(cfg, "old", "a", age=100)
    add(cfg, "stale", "a", age=500)
    add(cfg, "new", "a")
    run(cfg, tmp_path)
    with Database.from_config(cfg)._conn() as con:
        con.execute("DELETE FROM enrichments WHERE article_id IN ('old', 'stale')")
        con.execute("DELETE FROM articles WHERE id IN ('old', 'stale')")
    add(cfg, "newer", "a")
    found = run(cfg, tmp_path)
    assert found["stories"] == {"new": ["old"], "newer": ["old"]}  # "stale" is over a year old
    assert found["items"]["old"]["summary"] == "a summary of old"


def test_only_new_or_changed_stories_are_compared_and_earlier_lists_kept(cfg, tmp_path) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    run(cfg, tmp_path)
    with closing(sqlite3.connect(cfg.previous.archive)) as con:
        con.execute("UPDATE lists SET matches='[]' WHERE id='new'")
        con.commit()
    add(cfg, "newer", "a", cluster="n")
    assert run(cfg, tmp_path)["stories"] == {"newer": ["old"]}  # "new" was left as it was


def test_the_weeks_vectors_are_reused(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "old", "a", age=20)
    assert related.fill(cfg, now=_NOW) == 0
    FakeServer.starts, FakeServer.texts = 0, []
    assert previous.fill(cfg, now=_NOW) == 0
    assert [t.split("summary of ")[1] for t in FakeServer.texts] == ["old"]


def test_a_stopped_fill_carries_on(cfg, tmp_path, monkeypatch) -> None:
    cfg.embeddings.batch_size = 1
    add(cfg, "new", "a")
    add(cfg, "o1", "a", age=20)
    add(cfg, "o2", "a", age=30)
    real, calls = FakeServer.embed, []

    def fails_third(self, inputs):
        calls.append(inputs)
        if len(calls) == 3:
            raise related.EmbeddingError("gone")
        return real(self, inputs)

    monkeypatch.setattr(FakeServer, "embed", fails_third)
    assert previous.fill(cfg, now=_NOW) == 1
    assert previous.filled(cfg) is False
    private_site._add_previous(cfg, tmp_path)  # the daily run never finishes a first fill
    assert not (tmp_path / previous.NAME).exists()
    monkeypatch.setattr(FakeServer, "embed", real)
    FakeServer.texts = []
    assert previous.fill(cfg, now=_NOW) == 0
    assert len(FakeServer.texts) == 1  # only what was left
    assert previous.filled(cfg) is True


def test_the_time_limit_leaves_no_file_and_the_next_run_catches_up(cfg, tmp_path, monkeypatch) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    run(cfg, tmp_path)
    (tmp_path / "data" / previous.NAME).unlink()
    add(cfg, "newer", "a", cluster="n")
    add(cfg, "older", "a", age=40)
    clock = {"now": 0.0}
    monkeypatch.setattr(related.time, "monotonic", lambda: clock["now"])
    real = FakeServer.embed

    def slow(self, inputs):
        clock["now"] += cfg.previous.budget_secs + 1
        return real(self, inputs)

    monkeypatch.setattr(FakeServer, "embed", slow)
    with pytest.raises(related.TimeUp):
        previous.write(cfg, tmp_path / "data", now=_NOW)
    assert not (tmp_path / "data" / previous.NAME).exists()
    monkeypatch.undo()
    monkeypatch.setattr(related, "EmbeddingServer", FakeServer)
    assert previous.write(cfg, tmp_path / "data", now=_NOW)["stories"]["newer"] == ["old", "older"]


def test_a_failure_in_one_does_not_lose_the_other(cfg, tmp_path, monkeypatch, caplog) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    add(cfg, "new2", "a", cluster="n")
    run(cfg, tmp_path)
    assert related.fill(cfg, now=_NOW) == 0

    def broken(*args, **kwargs):
        raise RuntimeError("broken")

    for module, other in ((related, previous), (previous, related)):
        out = tmp_path / module.__name__
        out.mkdir()
        with monkeypatch.context() as m:
            m.setattr(module, "write", broken)
            private_site._add_related(cfg, out)
            private_site._add_previous(cfg, out)
        assert (out / other.NAME).exists() and not (out / module.NAME).exists()
    assert "no related stories this time" in caplog.text
    assert "no previous coverage this time" in caplog.text


def test_the_main_database_is_not_written(cfg, tmp_path) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    with Database.from_config(cfg)._conn() as con:
        before = list(con.iterdump())
    run(cfg, tmp_path)
    with Database.from_config(cfg)._conn() as con:
        assert list(con.iterdump()) == before


def test_the_public_export_has_none_of_it(cfg, tmp_path) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    run(cfg, tmp_path)
    out = tmp_path / "public"
    export_site(cfg, out_dir=str(out))
    assert not list(out.rglob(previous.NAME)) and not list(out.rglob("*.db"))
    (out / "data" / previous.NAME).write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError, match="previous.json"):
        publish_data(out, push=False)


def test_the_archive_is_in_the_backup(cfg, tmp_path) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    cfg.output.root = "db"
    cfg.previous.archive = "related/archive.db"
    root = tmp_path / "checkout"
    (root / "db").mkdir(parents=True)
    (root / "related").mkdir()
    shutil.copy(tmp_path / "db" / f"{cfg.profile}.db", root / "db")
    with closing(previous.Archive(root / "related" / "archive.db")) as archive:
        archive.mark_filled()
    work = tmp_path / "work"
    work.mkdir()
    _, manifest = backup._build(cfg, root, work, None)
    assert "related/archive.db" in manifest["files"]


# ── Background stories about follows ─────────────────────────────────────────

def add_t3(
    cfg: ProfileConfig, aid: str, title: str = "Man Utd win", *, summary: str = "", tier: str = "T3", age: int = 0,
) -> None:
    add(cfg, aid, "a", tier=tier, age=age)
    change(cfg, "UPDATE articles SET title=? WHERE id=?", title, aid)
    if summary:
        change(cfg, "UPDATE enrichments SET summary=? WHERE article_id=?", summary, aid)


def change(cfg: ProfileConfig, sql: str, *values: object) -> None:
    with Database.from_config(cfg)._conn() as con:
        con.execute(sql, values)


def followed(cfg: ProfileConfig) -> dict[str, bool]:
    """{story id: does it have a vector yet} in the followed table."""
    with closing(sqlite3.connect(cfg.previous.archive)) as con:
        return {i: vec is not None for i, vec in con.execute("SELECT id, vec FROM followed")}


def test_a_background_story_about_a_follow_is_kept(cfg, tmp_path) -> None:
    add_t3(cfg, "kept", "Man Utd win")
    add_t3(cfg, "nobody", "Rain expected")
    add_t3(cfg, "passing", "Leeds fall", summary="a heavy loss to Manchester United")
    add_t3(cfg, "noise", tier="NOISE")
    add_t3(cfg, "notable", tier="T2")
    add_t3(cfg, "site", "Zebra Racing takes pole")
    tap(cfg, "f1", None, "follow", value="Zebra Racing")
    run(cfg, tmp_path)
    assert followed(cfg) == {"kept": True, "site": True}
    with closing(sqlite3.connect(cfg.previous.archive)) as con:
        row = con.execute("SELECT title, outlet, published, url, summary, names, tags, vec FROM followed"
                          " WHERE id='kept'").fetchone()
        assert row[:5] == ("Man Utd win", "BBC World News", _NOW.isoformat(),
                           "https://example.org/kept", "a summary of kept")
        assert json.loads(row[5]) == ["Acme Corp"] and json.loads(row[6]) == [] and len(row[7]) == 12
        assert not con.execute("SELECT 1 FROM stories WHERE id IN ('kept', 'site')").fetchone()


def test_previous_json_is_the_same_with_and_without_them(cfg, tmp_path, monkeypatch) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    add_t3(cfg, "background", age=20)
    add_t3(cfg, "today")
    with_them = run(cfg, tmp_path)
    assert followed(cfg) == {"background": True, "today": True}
    assert "background" not in json.dumps(with_them["items"])
    Path(cfg.previous.archive).unlink()
    monkeypatch.setattr(previous, "_keep_followed", lambda *a, **k: None)
    monkeypatch.setattr(previous, "_followed_vectors", lambda *a, **k: None)
    assert run(cfg, tmp_path) == with_them
    assert followed(cfg) == {}


def test_a_failure_leaves_previous_coverage_and_is_logged(cfg, tmp_path, monkeypatch, caplog) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    found = run(cfg, tmp_path)
    (tmp_path / "data" / previous.NAME).unlink()

    def broken(*args):
        raise RuntimeError("broken")

    monkeypatch.setattr(previous, "_keep_followed", broken)
    assert previous.write(cfg, tmp_path / "data", now=_NOW) == found
    assert (tmp_path / "data" / previous.NAME).exists()
    assert "followed stories not finished: broken" in caplog.text


def test_the_text_is_saved_when_the_model_fails(cfg, tmp_path, monkeypatch) -> None:
    add(cfg, "old", "a", age=20)
    add(cfg, "new", "a")
    run(cfg, tmp_path)
    cfg.embeddings.batch_size = 1
    add_t3(cfg, "later", age=1)
    add_t3(cfg, "earlier", age=3)
    FakeServer.ok = False
    with pytest.raises(related.RelatedError):  # previous coverage itself fails as before
        previous.write(cfg, tmp_path / "data", now=_NOW)
    assert followed(cfg) == {"later": False, "earlier": False}
    # The main database has deleted them since: the stored text is enough for the vector.
    change(cfg, "DELETE FROM enrichments WHERE article_id IN ('later', 'earlier')")
    change(cfg, "DELETE FROM articles WHERE id IN ('later', 'earlier')")
    FakeServer.ok, FakeServer.texts = True, []
    previous.write(cfg, tmp_path / "data", now=_NOW)
    assert followed(cfg) == {"later": True, "earlier": True}
    assert [t.split("summary of ")[1] for t in FakeServer.texts] == ["earlier", "later"]  # oldest first


def test_the_weeks_vectors_are_reused_and_a_second_fill_redoes_nothing(cfg, tmp_path) -> None:
    add_t3(cfg, "week")
    add_t3(cfg, "older", age=15)
    assert related.fill(cfg, now=_NOW) == 0  # embeds only the week
    FakeServer.texts = []
    assert previous.fill(cfg, now=_NOW) == 0
    assert [t.split("summary of ")[1] for t in FakeServer.texts] == ["older"]
    FakeServer.texts = []
    assert previous.fill(cfg, now=_NOW) == 0
    assert FakeServer.texts == [] and followed(cfg) == {"week": True, "older": True}


def test_a_changed_story_gets_a_new_vector(cfg, tmp_path) -> None:
    add_t3(cfg, "kept", age=15)
    add(cfg, "today", "a")
    run(cfg, tmp_path)
    change(cfg, "UPDATE enrichments SET summary='a new summary of changed' WHERE article_id='kept'")
    FakeServer.texts = []
    run(cfg, tmp_path)
    assert [t.split("summary of ")[1] for t in FakeServer.texts] == ["changed"]


@pytest.mark.parametrize("tier", ["T1", "T2", "NOISE"])
def test_a_story_that_changes_tier_leaves(cfg, tmp_path, tier) -> None:
    add_t3(cfg, "moved")
    run(cfg, tmp_path)
    change(cfg, "UPDATE enrichments SET tier=? WHERE article_id='moved'", tier)
    run(cfg, tmp_path)
    assert followed(cfg) == {}


def test_unfollowing_keeps_and_a_year_old_story_is_dropped(cfg, tmp_path) -> None:
    tap(cfg, "f1", None, "follow", value="Zebra Racing", age=5)
    add_t3(cfg, "kept", "Zebra Racing takes pole")
    add_t3(cfg, "stale", age=500)
    run(cfg, tmp_path)
    assert followed(cfg) == {"kept": True}
    tap(cfg, "f2", None, "unfollow", value="Zebra Racing")
    run(cfg, tmp_path)
    assert followed(cfg) == {"kept": True}
    with closing(sqlite3.connect(cfg.previous.archive)) as con, con:
        con.execute("UPDATE followed SET day='2025-12-01'")
    change(cfg, "DELETE FROM enrichments")
    change(cfg, "DELETE FROM articles")
    add(cfg, "today", "a")
    run(cfg, tmp_path)
    assert followed(cfg) == {}


def test_off_by_default_and_on_in_the_daily_profile(cfg, tmp_path) -> None:
    assert PreviousConfig().enabled is False
    assert load_profile(_PROFILE).previous.enabled is True
    cfg.previous.enabled = False
    private_site._add_previous(cfg, tmp_path)
    assert not (tmp_path / previous.NAME).exists()


def test_an_older_headline_is_shown_without_html_codes(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "old", "a", age=30)
    with Database.from_config(cfg)._conn() as con:
        con.execute("UPDATE articles SET title='Pe&ntilde;a wins' WHERE id='old'")
    assert run(cfg, tmp_path)["items"]["old"]["title"] == "Peña wins"
    assert any("Pe&ntilde;a wins" in text for text in FakeServer.texts)  # no vector is made again


# ── deleted stories, for the site's search ───────────────────────────────────

def delete(cfg: ProfileConfig, *ids: str) -> None:
    for aid in ids:
        change(cfg, "DELETE FROM enrichments WHERE article_id=?", aid)
        change(cfg, "DELETE FROM articles WHERE id=?", aid)


def files(data: Path) -> dict[str, bytes]:
    return {p.relative_to(data).as_posix(): p.read_bytes() for p in data.rglob("*") if p.is_file()}


def export(cfg: ProfileConfig, tmp_path: Path) -> Path:
    export_site(cfg, out_dir=str(tmp_path / "site"), private=True)
    return tmp_path / "site" / "data"


def test_search_also_gets_what_the_database_deleted(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "kept", "a", age=20)
    add(cfg, "gone", "a", age=100, tags=("chips",), cluster="event")
    add_t3(cfg, "background", "Man Utd &amp; co", age=100)
    run(cfg, tmp_path)
    delete(cfg, "gone", "background")
    data = export(cfg, tmp_path)
    before = files(data)
    assert previous.write_older(cfg, data) == 2

    found = {
        a["id"]: a
        for p in (data / "older").glob("*.json")
        for a in json.loads(p.read_text(encoding="utf-8"))["items"]
    }
    when = (_NOW - timedelta(days=100)).isoformat()
    assert found["gone"] == {
        "id": "gone", "feed_name": "BBC World News", "url": "https://example.org/gone",
        "title": "Headline gone", "published_at": when, "fetched_at": when[:10], "tier": "T2",
        "enrich_summary": "a summary of gone", "tags": ["chips"], "cluster_id": "event", "archived": True,
    }
    assert found["background"]["title"] == "Man Utd & co" and "cluster_id" not in found["background"]
    meta = json.loads((data / "meta.json").read_text(encoding="utf-8"))
    assert meta.pop("older") == {"months": [when[:7]], "stories": 2}
    assert meta == json.loads(before["meta.json"])
    # No other file the screens read has changed.
    after = files(data)
    assert {name for name in after if after[name] != before.get(name)} == {"meta.json", f"older/{when[:7]}.json"}


def test_search_leaves_out_muted_deleted_stories_and_keeps_saved_ones(cfg, tmp_path) -> None:
    add(cfg, "new", "a")
    add(cfg, "crit", "a", age=100, source="Muted Outlet", tier="T1")
    add(cfg, "src", "a", age=100, source="Muted Outlet")
    add_t3(cfg, "topic", age=100)
    change(cfg, "UPDATE enrichments SET tags=? WHERE article_id='topic'", '["Golf"]')
    add(cfg, "saved", "a", age=100, source="Muted Outlet")
    run(cfg, tmp_path)
    delete(cfg, "crit", "src", "topic", "saved")
    tap(cfg, "m1", None, "mute_source", value="Muted Outlet")
    tap(cfg, "m2", None, "mute_topic", value="golf")
    tap(cfg, "s1", "saved", "save")
    data = export(cfg, tmp_path)
    assert previous.write_older(cfg, data) == 1
    [month] = (data / "older").glob("*.json")
    assert [a["id"] for a in json.loads(month.read_text(encoding="utf-8"))["items"]] == ["crit"]
    saved = json.loads((data / "saved.json").read_text(encoding="utf-8"))
    assert saved["total"] == 1 and saved["items"][0]["id"] == "saved"


def test_search_gets_nothing_extra_when_nothing_is_deleted_or_it_is_switched_off(cfg, tmp_path) -> None:
    add(cfg, "old", "a", age=100)
    data = export(cfg, tmp_path)
    before = files(data)
    assert previous.write_older(cfg, data) == 0  # no archive yet
    assert not Path(cfg.previous.archive).exists()
    run(cfg, tmp_path)
    assert previous.write_older(cfg, data) == 0
    assert files(data) == before
    delete(cfg, "old")
    cfg.previous.enabled = False
    assert previous.write_older(cfg, export(cfg, tmp_path)) == 0
