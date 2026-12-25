"""Related stories (harvester/related.py), on made-up stories with a fake embedding server.

No model, no server process: a story's vector comes from the first word of its summary.
"""
from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harvester import private_site, related
from harvester.config import ProfileConfig, load_profile
from harvester.embed import normalize
from harvester.export import export_site
from harvester.publish import PublishError, publish_data
from harvester.store.db import Database

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
_NOW = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)

# "a" and "b" are close (0.8); "c" is near the floor from "a" (0.5); "d" is far from all.
_VECTORS = {
    "a": [1.0, 0.0, 0.0],
    "b": [0.8, 0.6, 0.0],
    "c": [0.5, -0.866, 0.0],
    "d": [0.0, 0.0, 1.0],
}


class FakeServer:
    """Stands in for EmbeddingServer. `starts` and `texts` record what was asked."""

    starts = 0
    texts: list[str] = []
    ok = True

    def __init__(self, cfg, log_dir="logs"):
        self.cfg = cfg

    # related.py gives the server its own client; the fake answers in its place.
    client = property(lambda self: self, lambda self, value: None)

    def start(self) -> bool:
        FakeServer.starts += 1
        return FakeServer.ok

    def stop(self) -> None:
        pass

    def embed(self, inputs: list[str]) -> list[list[float]]:
        FakeServer.texts += inputs
        return [normalize(_VECTORS[text.split("\n\n")[1].split()[0]]) for text in inputs]


@pytest.fixture(autouse=True)
def fake_server(monkeypatch):
    FakeServer.starts, FakeServer.texts, FakeServer.ok = 0, [], True
    monkeypatch.setattr(related, "EmbeddingServer", FakeServer)


def add(
    cfg: ProfileConfig, aid: str, kind: str, *, age: int = 0, cluster: str | None = None,
    source: str = "BBC World News", tier: str = "T2", tags: tuple[str, ...] = (), hours: int = 0,
) -> None:
    when = (_NOW - timedelta(days=age, hours=hours)).isoformat()
    with Database.from_config(cfg)._conn() as con:
        con.execute(
            "INSERT INTO articles (id, feed_name, url, title, fetched_at, published_at, status, cluster_id)"
            " VALUES (?,?,?,?,?,?,'enriched',?)",
            (aid, source, f"https://example.org/{aid}", f"Headline {aid}", when, when, cluster),
        )
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score,"
            " tags, model, prompt_version, raw_response, enriched_at)"
            " VALUES (?,?,?,'neutral',0,?,'m','v','{}',?)",
            (aid, f"{kind} summary of {aid}", tier, json.dumps(list(tags)), when),
        )


def tap(cfg: ProfileConfig, tap_id: str, article: str | None, action: str, *, value=None, age: int = 1) -> None:
    when = (_NOW - timedelta(days=age)).isoformat()
    with Database.from_config(cfg)._conn() as con:
        con.execute(
            "INSERT INTO feedback (id, article_id, action, value, created_at, pulled_at) VALUES (?,?,?,?,?,?)",
            (tap_id, article, action, value, when, when),
        )


@pytest.fixture
def cfg(tmp_path: Path) -> ProfileConfig:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    cfg.related.vectors = str(tmp_path / "related" / "vectors.db")
    Database.from_config(cfg).init_schema()
    return cfg


def lists(cfg: ProfileConfig, tmp_path: Path) -> dict:
    out = tmp_path / "data"
    out.mkdir(exist_ok=True)
    assert related.fill(cfg, now=_NOW) == 0
    related.write(cfg, out, now=_NOW)
    return json.loads((out / related.NAME).read_text(encoding="utf-8"))


def test_only_stories_at_the_floor_or_above_are_listed(cfg, tmp_path) -> None:
    add(cfg, "a1", "a")
    add(cfg, "b1", "b", hours=1)
    add(cfg, "c1", "c", hours=2)
    add(cfg, "d1", "d")
    found = lists(cfg, tmp_path)["stories"]
    assert found == {"a1": ["b1"], "b1": ["a1"]}  # c is at 0.5, under 0.55


def test_one_per_event_and_never_the_storys_own_newest_first(cfg, tmp_path) -> None:
    add(cfg, "a1", "a", cluster="x")
    add(cfg, "a2", "a", cluster="x")
    add(cfg, "b1", "b", cluster="y", hours=5)
    add(cfg, "b2", "b", cluster="y", hours=1)
    add(cfg, "a3", "a", cluster="z", hours=9)
    found = lists(cfg, tmp_path)["stories"]
    # From a1: nothing of its own event x; one of y; newest first.
    assert found["a1"] == ["b2", "a3"]


def test_at_most_five(cfg, tmp_path) -> None:
    for n in range(8):
        add(cfg, f"a{n}", "a", hours=n)
    assert [len(v) for v in lists(cfg, tmp_path)["stories"].values()] == [5] * 8


def test_noise_old_and_muted_stories_are_left_out_but_critical_ones_stay(cfg, tmp_path) -> None:
    add(cfg, "a1", "a")
    add(cfg, "noise", "a", tier="NOISE")
    add(cfg, "old", "a", age=9)
    add(cfg, "src", "a", source="Muted Outlet")
    add(cfg, "tag", "a", tags=("Golf",))
    add(cfg, "crit", "a", source="Muted Outlet", tier="T1")
    tap(cfg, "m1", None, "mute_source", value="Muted Outlet")
    tap(cfg, "m2", None, "mute_topic", value="golf")
    assert lists(cfg, tmp_path)["stories"]["a1"] == ["crit"]


def test_taps_name_the_close_stories_and_undone_taps_do_not_count(cfg, tmp_path) -> None:
    add(cfg, "a1", "a", age=20)  # tapped, and older than the lists
    add(cfg, "a2", "a")
    add(cfg, "b1", "b")
    add(cfg, "d1", "d")
    add(cfg, "d2", "d")
    tap(cfg, "t1", "a1", "more", age=10)
    tap(cfg, "t2", "d1", "save")
    tap(cfg, "t3", None, "undo", value="t2")
    found = lists(cfg, tmp_path)["taps"]
    assert found == {s: {"id": "a1", "title": "Headline a1"} for s in ("a2", "b1")}


@pytest.mark.parametrize(
    ("taps", "expected"),
    [
        ([("1", "more", 1)], {"x"}),
        ([("1", "save", 1), ("2", "unsave", 0)], set()),
        ([("1", "more", 2), ("2", "less", 1)], set()),
        ([("1", "more", 40)], set()),  # too old
        ([("1", "less", 1)], set()),
    ],
)
def test_which_taps_count(cfg, taps, expected) -> None:
    for tap_id, action, age in taps:
        tap(cfg, tap_id, "x", action, age=age)
    from harvester.personal import stored_taps

    assert set(related.tapped(stored_taps(Database.from_config(cfg)), _NOW)) == expected


def test_only_new_or_changed_text_is_embedded(cfg, tmp_path) -> None:
    add(cfg, "a1", "a")
    add(cfg, "b1", "b")
    lists(cfg, tmp_path)
    assert len(FakeServer.texts) == 2
    FakeServer.starts, FakeServer.texts = 0, []
    lists(cfg, tmp_path)
    assert FakeServer.starts == 0 and FakeServer.texts == []
    with Database.from_config(cfg)._conn() as con:
        con.execute("UPDATE enrichments SET summary='d now' WHERE article_id='b1'")
    add(cfg, "a2", "a")
    found = lists(cfg, tmp_path)
    assert len(FakeServer.texts) == 2
    assert found["stories"] == {"a1": ["a2"], "a2": ["a1"]}


def test_vectors_are_kept_eight_days_and_tapped_ones_longer(cfg, tmp_path) -> None:
    add(cfg, "a1", "a", age=20)
    add(cfg, "b1", "b", age=20)
    add(cfg, "a2", "a")
    tap(cfg, "t1", "a1", "more", age=15)
    lists(cfg, tmp_path)
    store = related.Vectors(related.vectors_path(cfg))
    # A story that left the window: its vector is kept only while its tap counts.
    store.save([related.Story("gone", "", "", "h", "gone", "2026-12-01", 0, "", frozenset(), "T2")], [[1, 0, 0]])
    store.close()
    related.write(cfg, tmp_path / "data", now=_NOW)
    store = related.Vectors(related.vectors_path(cfg))
    assert set(store.hashes()) == {"a1", "a2"}
    store.close()


def test_the_main_database_is_not_written(cfg, tmp_path) -> None:
    add(cfg, "a1", "a")
    db = Path(cfg.output.root) / f"{cfg.profile}.db"
    with Database.from_config(cfg)._conn() as con:
        before = list(con.iterdump())
    lists(cfg, tmp_path)
    with Database.from_config(cfg)._conn() as con:
        assert list(con.iterdump()) == before
    assert db.is_file()


def test_a_deploy_does_not_do_the_first_fill(cfg, tmp_path, capsys) -> None:
    add(cfg, "a1", "a")
    private_site._add_related(cfg, tmp_path)
    assert FakeServer.starts == 0 and not (tmp_path / related.NAME).exists()
    assert "related-fill" in capsys.readouterr().out


def test_no_server_leaves_the_site_without_lists(cfg, tmp_path, caplog) -> None:
    add(cfg, "a1", "a")
    lists(cfg, tmp_path)
    add(cfg, "b1", "b")
    FakeServer.ok = False
    private_site._add_related(cfg, tmp_path)  # does not raise
    assert not (tmp_path / related.NAME).exists()
    assert "embedding server did not start" in caplog.text
    FakeServer.ok = True
    assert related.fill(cfg, now=_NOW) == 0  # and a later run catches up


def test_the_time_limit_stops_it_and_keeps_what_was_done(cfg, tmp_path, monkeypatch) -> None:
    cfg.embeddings.batch_size = 1
    add(cfg, "d1", "d", age=1)
    lists(cfg, tmp_path)
    add(cfg, "a1", "a")
    add(cfg, "b1", "b", hours=1)
    clock = {"now": 0.0}
    monkeypatch.setattr(related.time, "monotonic", lambda: clock["now"])
    real = FakeServer.embed

    def slow(self, inputs):
        clock["now"] += cfg.related.budget_secs + 1
        return real(self, inputs)

    monkeypatch.setattr(FakeServer, "embed", slow)
    with pytest.raises(related.TimeUp):
        related.write(cfg, tmp_path, now=_NOW)
    assert not (tmp_path / related.NAME).exists()
    store = related.Vectors(related.vectors_path(cfg))
    assert set(store.hashes()) == {"d1", "a1"}  # the newest first
    store.close()


def test_matching_stops_at_the_deadline() -> None:
    with pytest.raises(related.TimeUp):
        related.close_pairs([[1.0]], 0.5, -math.inf)


def test_no_request_outlasts_the_deadline(cfg) -> None:
    client = related._Client(cfg.embeddings, 0.0)
    with pytest.raises(related.EmbeddingError, match="out of time"):
        client.embed(["x"])
    assert client.healthy() is False


def test_switched_off_does_nothing(cfg, tmp_path) -> None:
    add(cfg, "a1", "a")
    lists(cfg, tmp_path)
    (tmp_path / "data" / related.NAME).unlink()
    cfg.related.enabled = False
    private_site._add_related(cfg, tmp_path / "data")
    assert not (tmp_path / "data" / related.NAME).exists()


def test_the_public_export_has_none_of_it(cfg, tmp_path) -> None:
    add(cfg, "a1", "a")
    add(cfg, "b1", "b")
    lists(cfg, tmp_path)
    out = tmp_path / "public"
    export_site(cfg, out_dir=str(out))
    assert not list(out.rglob(related.NAME)) and not list(out.rglob("vectors.db"))
    (out / "data" / related.NAME).write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError, match="related.json"):
        publish_data(out, push=False)


def test_off_by_default_and_on_in_the_daily_profile() -> None:
    from harvester.config import RelatedConfig

    assert RelatedConfig().enabled is False
    assert load_profile(_PROFILE).related.enabled is True


def test_a_tapped_headline_is_decoded_but_the_embedded_text_is_not(cfg, tmp_path) -> None:
    add(cfg, "a1", "a", age=20)
    add(cfg, "a2", "a")
    with Database.from_config(cfg)._conn() as con:
        con.execute("UPDATE articles SET title='Pe&ntilde;a &amp;lt;3' WHERE id='a1'")
    tap(cfg, "t1", "a1", "more")
    assert lists(cfg, tmp_path)["taps"]["a2"]["title"] == "Peña &lt;3"
    # The same text is embedded as before, so no vector is made again.
    assert any("Pe&ntilde;a &amp;lt;3" in text for text in FakeServer.texts)
