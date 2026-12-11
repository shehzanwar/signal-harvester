"""Taps end to end: phone format, pull, replay, export. And what must stay private.

All stories and names here are made up. Nothing talks to Cloudflare.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harvester.cloudflare_api import Settings
from harvester.config import ProfileConfig, load_profile
from harvester.export import export_site
from harvester.personal import golden_candidates, load_state, profile_follows
from harvester.publish import PublishError, publish_data
from harvester.store.db import Database
from harvester.taps import pull_taps

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
_NOW = datetime.now(UTC)
SETTINGS = Settings(
    project="p", api_token="t", account_id="a", d1_id="d", team_domain="team.example.com",
    access_aud="aud", client_id="id", client_secret="secret",
)
# Names that only exist because the owner tapped them.
PRIVATE_FOLLOW = "Zorblat Wanderers"
PRIVATE_MUTE = "quuxball"


def _add(db: Database, aid: str, title: str, tags: list[str], tier: str = "T2",
         niches: list[str] | None = None) -> None:
    when = _NOW.isoformat()
    with db._conn() as con:
        con.execute(
            "INSERT INTO articles (id, feed_name, url, title, fetched_at, extracted_text,"
            " summary, status) VALUES (?, 'BBC Sport', ?, ?, ?, ?, 'teaser', 'enriched')",
            (aid, f"https://example.org/{aid}", title, when, f"full text of {aid}"),
        )
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score,"
            " tags, niches, model, prompt_version, enriched_at)"
            " VALUES (?, 'summary', ?, 'neutral', 0.0, ?, ?, 'm', 'v1', ?)",
            (aid, tier, json.dumps(tags), json.dumps(niches or []), when),
        )


@pytest.fixture
def cfg(tmp_path: Path) -> ProfileConfig:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    _add(db, "followed", "Lakers win a thriller", ["nba"])
    _add(db, "tagged", "A late winner", ["premier_league"])
    _add(db, "interest", "Cup fixtures announced", ["la-liga"], niches=["soccer"])
    _add(db, "flag-only", "A quiet transfer day", ["transfers"], niches=["soccer"])
    _add(db, "other", f"{PRIVATE_FOLLOW} sign a keeper", ["football"], tier="T3")
    return cfg


def _tap(i: int, action: str, article: str | None = None, value: str | None = None) -> dict:
    """A tap as the phone sends it."""
    return {
        "id": f"00000000-0000-4000-8000-{i:012d}", "article_id": article, "action": action,
        "value": value,
        # Dated a few hours ahead so that no tap has started to fade: weights stay exact.
        "created_at": (_NOW + timedelta(hours=1, minutes=i)).isoformat().replace("+00:00", "Z"),
    }


def _pull(cfg: ProfileConfig, taps: list[dict]) -> None:
    queue = list(taps)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"taps": list(queue)})
        queue.clear()
        return httpx.Response(200, json={})

    client = httpx.Client(base_url="https://p.pages.dev", transport=httpx.MockTransport(handle))
    assert pull_taps(cfg, SETTINGS, client) == 0


TAPS = [
    _tap(1, "follow", "other", PRIVATE_FOLLOW),
    _tap(2, "mute_topic", "other", PRIVATE_MUTE),
    _tap(3, "mute_source", "other", "Private Gazette"),
    _tap(4, "more", "tagged"),
    _tap(5, "less", "followed"),
    _tap(6, "wrong_tier", "other", "T1"),
    _tap(8, "save", "flag-only"),
    _tap(9, "follow_settings", None, json.dumps(
        {"name": PRIVATE_FOLLOW, "also": ["Quuxshire"], "only": ["sports"]})),
]


def _export(cfg: ProfileConfig, out: Path, private: bool = False) -> dict[str, str]:
    export_site(cfg, out_dir=str(out), private=private)
    files = {
        p.relative_to(out / "data").as_posix(): p.read_text(encoding="utf-8")
        for p in (out / "data").rglob("*.json")
    }
    meta = json.loads(files["meta.json"])
    del meta["exported_at"]
    files["meta.json"] = json.dumps(meta)
    return files


def _cards(files: dict[str, str]) -> dict[str, dict]:
    return {a["id"]: a for a in json.loads(files["index-today.json"])["items"]}


def test_demo_cards_use_the_profile_only(cfg: ProfileConfig, tmp_path: Path) -> None:
    cards = _cards(_export(cfg, tmp_path / "out"))
    scores = {i: (c.get("follows"), c.get("relevance")) for i, c in cards.items()}
    assert scores == {
        "followed": (["la-lakers"], 3),
        "tagged": (["premier-league"], 2),
        "interest": (None, 1),
        "flag-only": (None, None),  # the model's flag alone is not enough
        "other": (None, None),
    }


def test_taps_never_reach_a_public_file(cfg: ProfileConfig, tmp_path: Path) -> None:
    before = _export(cfg, tmp_path / "before")
    _pull(cfg, TAPS)
    after = _export(cfg, tmp_path / "after")
    # Follows, mutes and weights change nothing at all in the demo's data.
    assert after == before
    assert not {"personal.json", "saved.json", "names.json"} & set(after)
    everything = "".join(after.values()).lower()
    # The story's own title names the made-up club; its follow id must not appear.
    for secret in ("zorblat-wanderers", PRIVATE_MUTE, "private gazette", "quuxshire"):
        assert secret not in everything


def test_private_export_applies_taps(cfg: ProfileConfig, tmp_path: Path) -> None:
    _pull(cfg, TAPS)
    files = _export(cfg, tmp_path / "out", private=True)
    cards = _cards(files)
    assert cards["other"]["follows"] == ["zorblat-wanderers"]
    assert cards["other"]["relevance"] == 3  # named in the title, and nothing to take away
    # "More" on the tagged story: its tag, follow and source go up (and "Less" on the
    # other one took 0.1 off the same source).
    assert cards["tagged"]["relevance"] == 2.5
    assert cards["followed"]["relevance"] == 2.5
    assert cards["followed"]["tier"] == "T2"  # a score never moves a tier

    personal = json.loads(files["personal.json"])
    assert personal["pulled_at"]
    assert personal["mutes"] == {"tags": [PRIVATE_MUTE], "sources": ["Private Gazette"]}
    active = {f["id"] for f in personal["follows"] if f["active"]}
    assert {"zorblat-wanderers", "la-lakers"} <= active
    assert personal["weights"]["follows"] == {"la-lakers": -0.25, "premier-league": 0.25}

    # Replaying the same taps again gives the same result.
    assert _export(cfg, tmp_path / "again", private=True) == files


def test_private_export_lists_saved_stories_and_names(cfg: ProfileConfig, tmp_path: Path) -> None:
    db = Database.from_config(cfg)
    with db._conn() as con:
        con.execute("UPDATE enrichments SET entities = ? WHERE article_id = 'followed'",
                    (json.dumps(["LeBron James", "Lakers"]),))
    _pull(cfg, TAPS)
    files = _export(cfg, tmp_path / "out", private=True)
    saved = json.loads(files["saved.json"])["items"]
    assert [s["id"] for s in saved] == ["flag-only"]
    assert saved[0]["title"] == "A quiet transfer day" and "enriched_at" in saved[0]
    assert json.loads(files["personal.json"])["saved"] == ["flag-only"]
    assert sorted(json.loads(files["names.json"])["names"]) == [["Lakers", 1], ["LeBron James", 1]]

    _pull(cfg, [_tap(10, "undo", None, _tap(8, "save")["id"])])
    files = _export(cfg, tmp_path / "undone", private=True)
    assert json.loads(files["saved.json"])["items"] == []
    assert json.loads(files["personal.json"])["saved"] == []


def test_every_choice_can_be_undone(cfg: ProfileConfig, tmp_path: Path) -> None:
    """Follow, unfollow, mute, unmute, More, Less, Wrong tier and save: after the
    undo, the next private export is the one there would have been without it."""
    _pull(cfg, [_tap(1, "mute_topic", value="golf")])
    before = _export(cfg, tmp_path / "before", private=True)
    taps = [
        _tap(2, "follow", "other", "Ferndale Rovers"), _tap(3, "unfollow", None, "la-lakers"),
        _tap(4, "mute_source", "other", "BBC Sport"), _tap(5, "unmute_topic", None, "golf"),
        _tap(6, "more", "tagged"), _tap(7, "less", "followed"),
        _tap(8, "wrong_tier", "other", "T1"), _tap(9, "save", "other"),
    ]
    _pull(cfg, taps)
    assert _export(cfg, tmp_path / "tapped", private=True) != before
    _pull(cfg, [_tap(20 + i, "undo", None, t["id"]) for i, t in enumerate(taps)])
    after = _export(cfg, tmp_path / "after", private=True)
    for files in (before, after):
        personal = json.loads(files["personal.json"])
        del personal["pulled_at"]
        files["personal.json"] = json.dumps(personal)
    assert after == before
    assert golden_candidates(Database.from_config(cfg)) == []


def test_undo_restores_the_earlier_state(cfg: ProfileConfig) -> None:
    db = Database.from_config(cfg)
    base = profile_follows(cfg.follows)
    _pull(cfg, [_tap(1, "mute_topic", value="golf")])
    earlier = load_state(db, base, _NOW).to_json()
    _pull(cfg, [_tap(2, "mute_source", value="BBC Sport"), _tap(3, "unfollow", value="Lakers")])
    _pull(cfg, [_tap(4, "unmute_source", value="BBC Sport"), _tap(5, "follow", value="Lakers")])
    later = load_state(db, base, _NOW).to_json()
    del earlier["pulled_at"], later["pulled_at"]
    assert later == earlier


def test_a_pruned_story_keeps_its_weight_and_candidate(cfg: ProfileConfig) -> None:
    _pull(cfg, [_tap(4, "more", "tagged"), _tap(6, "wrong_tier", "other", "T1"),
                _tap(7, "wrong_tier", "followed", "NOISE")])
    db = Database.from_config(cfg)
    with db._conn() as con:
        con.execute("DELETE FROM enrichments")
        con.execute("DELETE FROM articles")
        texts = dict(con.execute("SELECT article_id, text FROM feedback_articles").fetchall())
    assert texts == {"tagged": None, "other": "full text of other",
                     "followed": "full text of followed"}
    assert load_state(db, profile_follows(cfg.follows)).source_weights["BBC Sport"] > 0
    found = {c.article_id: (c.tier, c.should_be, c.too_high) for c in golden_candidates(db)}
    assert found == {"other": ("T3", "T1", False), "followed": ("T2", "NOISE", True)}


def test_taps_stored_before_the_copies_get_one_at_the_next_pull(cfg: ProfileConfig) -> None:
    db = Database.from_config(cfg)
    with db._conn() as con:
        con.execute(
            "INSERT INTO feedback (id, article_id, action, value, created_at, pulled_at)"
            " VALUES ('old', 'tagged', 'more', NULL, ?, ?)", (_NOW.isoformat(),) * 2,
        )
    _pull(cfg, [])
    with db._conn() as con:
        assert [r[0] for r in con.execute("SELECT tap_id FROM feedback_articles")] == ["old"]


@pytest.mark.parametrize("name", ["personal.json", "saved.json", "names.json"])
def test_publish_refuses_the_owners_files(cfg: ProfileConfig, tmp_path: Path, name: str) -> None:
    out = tmp_path / "out"
    export_site(cfg, out_dir=str(out))
    # Even in an export that does not call itself private.
    (out / "data" / "detail" / name).write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError, match=name):
        publish_data(out, push=False)
