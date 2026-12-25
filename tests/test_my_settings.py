"""Topic packs, configs/my-settings.yaml, `run --first` and `doctor`."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from harvester import agent_briefing, doctor, first, settings
from harvester.api import build_app
from harvester.audit_schedule import plan_fingerprints
from harvester.config import ProfileConfig, load_profile
from harvester.pipeline import run_pipeline
from harvester.store.db import Database

ROOT = Path(__file__).resolve().parent.parent
PACKS = ["film-and-tv", "finance", "football", "formula-1", "games", "tech-and-ai",
         "us-politics", "us-sports", "world"]


def _mine(tmp_path: Path, **data: Any) -> ProfileConfig:
    cfg = settings.build({"packs": ["world"], **data})
    cfg.output.root = str(tmp_path / "data")
    cfg.agent_briefing.local = str(tmp_path / "briefing")
    return cfg


# ── Packs and the settings file ───────────────────────────────────────────────

def test_the_nine_packs_are_there() -> None:
    assert sorted(settings.available_packs()) == PACKS


@pytest.mark.parametrize("key", PACKS)
def test_each_pack_loads_alone(key: str) -> None:
    pack = settings.load_pack(key)
    cfg = settings.build({"packs": [key]})
    assert [f.name for f in cfg.feeds] == [f.name for f in pack.feeds]
    assert cfg.niches[key].label == pack.name and pack.about and pack.tags
    assert all(f.url.startswith("https://") for f in pack.feeds)


def test_all_packs_together_have_no_doubled_feed() -> None:
    cfg = settings.build({"packs": PACKS})
    assert len({f.url for f in cfg.feeds}) == len(cfg.feeds) >= 30
    assert len({f.name for f in cfg.feeds}) == len(cfg.feeds)


def test_the_same_feed_in_two_packs_is_read_once(tmp_path: Path, monkeypatch) -> None:
    for key, name, url in (("a", "One", "https://x.test/feed"), ("b", "Two", "https://X.test/feed/")):
        (tmp_path / f"{key}.yaml").write_text(yaml.safe_dump({
            "name": key, "about": "a", "section": "world", "tags": ["t"],
            "feeds": [{"name": name, "url": url}],
        }), encoding="utf-8")
    monkeypatch.setattr(settings, "PACKS_DIR", tmp_path)
    cfg = settings.build({"packs": ["a", "b", "a"], "extra_feeds": [{"url": "http://x.test/feed"}]})
    assert [f.name for f in cfg.feeds] == ["One"]


def test_the_example_file_loads_as_it_is() -> None:
    cfg = settings.load_config(ROOT / "configs" / "my-settings.example.yaml")
    assert cfg.personal and cfg.profile == "my-news" and not cfg.agent_briefing.enabled


@pytest.mark.parametrize(("data", "says"), [
    ({"packs": ["footbal"]}, 'no topic pack called "footbal". The packs are: film-and-tv'),
    ({"pack": ["world"]}, '"pack" is not a setting. The choices there are: title, packs'),
    ({"packs": ["world"], "follows": [{"name": "X", "knd": "team"}]},
     '"knd" is not a setting. The choices there are: name, kind, also'),
    ({"packs": ["world"], "mutes": {"sources": ["Nope"]}}, 'no feed is called "Nope"'),
    ({}, "choose at least one pack"),
])
def test_mistakes_are_explained_in_plain_words(data: dict, says: str) -> None:
    with pytest.raises(settings.SettingsError, match=re.escape(says)):
        settings.build(data)


def test_bad_yaml_names_the_line(tmp_path: Path) -> None:
    path = tmp_path / "my-settings.yaml"
    path.write_text("title: ok\npacks: [world\n", encoding="utf-8")
    with pytest.raises(settings.SettingsError, match="can't be read near line"):
        settings.load_config(path)


def test_my_settings_is_used_only_when_it_exists(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert settings.default_path() == settings.DEFAULT_PROFILE
    (tmp_path / "configs").mkdir()
    (tmp_path / settings.MY_SETTINGS).write_text("packs: [world]\n", encoding="utf-8")
    assert settings.default_path() == settings.MY_SETTINGS


def test_follows_and_mutes(tmp_path: Path) -> None:
    cfg = _mine(tmp_path, follows=[{"name": "Arsenal", "kind": "team", "also": ["Gunners"]}],
                mutes={"topics": ["Crypto"], "sources": ["un news"]})
    assert cfg.follows[0].id == "arsenal" and cfg.follows[0].names == ["Arsenal", "Gunners"]
    assert cfg.personal.muted_sources == ["UN News"]
    assert cfg.personal.muted_topics == ["crypto"]


def test_my_settings_is_not_committed() -> None:
    for name in (".gitignore", ".dockerignore"):
        assert "configs/my-settings.yaml" in (ROOT / name).read_text(encoding="utf-8").split()


def _story(db: Database, n: int, feed: str, tags: list[str], tier: str) -> None:
    now = datetime.now(UTC).isoformat()
    [article] = db.insert_new_articles([{
        "feed_name": feed, "url": f"https://x.test/{n}", "guid": str(n),
        "title": f"Story {n} about Arsenal", "published_at": now, "fetched_at": now,
    }])
    db.save_enrichment(article["id"], {
        "summary": "s", "tier": tier, "tags": tags, "tier_rationale": "r",
    })


def test_local_dashboard_shows_follows_and_hides_mutes(tmp_path: Path) -> None:
    cfg = _mine(tmp_path, follows=[{"name": "Arsenal"}],
                mutes={"topics": ["crypto"], "sources": ["UN News"]})
    db = Database.from_config(cfg)
    db.init_schema()
    _story(db, 1, "DW World", ["diplomacy"], "T3")
    _story(db, 2, "DW World", ["crypto"], "T3")
    _story(db, 3, "UN News", ["aid"], "T3")
    _story(db, 4, "UN News", ["aid"], "T1")   # critical stories are always shown
    client = TestClient(build_app(cfg))
    body = client.get("/api/articles").json()
    assert sorted(a["url"][-1] for a in body["items"]) == ["1", "4"] and body["total"] == 2
    assert body["items"][0]["follows"] == ["arsenal"]
    assert client.get("/api/profile").json()["follows"][0]["label"] == "Arsenal"
    state = agent_briefing._state(db, cfg, datetime.now(UTC))
    assert state.muted_sources >= {"UN News"} and "crypto" in state.muted_tags


def test_local_dashboard_headlines_have_no_html_codes(tmp_path: Path) -> None:
    cfg = _mine(tmp_path)
    db = Database.from_config(cfg)
    db.init_schema()
    _story(db, 1, "DW World", [], "T3")
    with db._conn() as con:
        con.execute("UPDATE articles SET title='Pe&ntilde;a wins'")
    [item] = TestClient(build_app(cfg)).get("/api/articles").json()["items"]
    assert item["title"] == "Peña wins"


@pytest.mark.parametrize("own", [True, False])
def test_the_folder_in_my_settings_wins_over_the_env(tmp_path: Path, monkeypatch, own: bool) -> None:
    mine, env = tmp_path / "mine", tmp_path / "env"
    mine.mkdir()
    env.mkdir()
    monkeypatch.setenv("SH_BRIEFING_DIR", str(env))
    cfg = _mine(tmp_path, morning_briefing={"enabled": True, "folder": str(mine) if own else ""})
    Database.from_config(cfg).init_schema()
    assert agent_briefing.run(cfg) == 0
    assert bool(list(mine.iterdir())) is own and bool(list(env.iterdir())) is not own


# ── run --first ───────────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, content: bytes = b"", payload: Any = None, status: int = 200) -> None:
        self.status_code, self.content, self.headers = status, content, {}
        self._payload = payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=None, response=self)  # type: ignore[arg-type]

    def json(self) -> Any:
        return self._payload


@pytest.fixture
def fake_world(monkeypatch) -> None:
    """Every feed has 40 fresh stories; the model says T3 to everything."""
    def get(url: str, **_: Any) -> _Resp:
        if url.endswith("/models"):
            return _Resp(payload={"data": []})
        if url.endswith((".xml", "/rss/world", "rss-en-world")):
            now = datetime.now(UTC)
            tag = hashlib.sha1(url.encode()).hexdigest()[:8]
            items = "".join(
                f"<item><title>Story {tag} {i}</title><link>https://s.test/{tag}/{i}</link>"
                f"<pubDate>{format_datetime(now - timedelta(minutes=i))}</pubDate>"
                f"<description>Words about story {tag} number {i}.</description></item>"
                for i in range(40)
            )
            return _Resp(f'<rss version="2.0"><channel>{items}</channel></rss>'.encode())
        return _Resp(status=404)

    def post(url: str, **_: Any) -> _Resp:
        answer = {
            "summary": "A short summary of the story for the reader of this briefing.",
            "tier": "T3", "tier_rationale": "A routine update with nothing to act on today.",
            "editorial_tone": {"label": "neutral", "score": 0.0, "rationale": "Plain reporting."},
            "predicted_reaction": {"label": "neutral", "score": 0.0, "rationale": "Mild interest."},
            "tags": ["news", "update"],
        }
        return _Resp(payload={"choices": [{"message": {"content": json.dumps(answer)}}]})

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr("trafilatura.fetch_url", lambda *a, **k: None)
    monkeypatch.setattr("time.sleep", lambda s: None)
    for name in ("DISCORD_BRIEFING_WEBHOOK_URL", "NTFY_TOPIC"):
        monkeypatch.setenv(name, "")


def test_first_edition_spreads_about_thirty_stories() -> None:
    for packs in (["world"], ["world", "games"], PACKS):
        small = first.first_edition(settings.build({"packs": packs}))
        stories, minutes = first.expected(small)
        assert stories == 30 and minutes == 4
        chosen = {small.personal.feed_packs[f.name] for f in small.feeds}
        assert chosen == set(packs)


def test_first_edition_leaves_the_rest_for_the_next_run(tmp_path: Path, fake_world, capsys) -> None:
    cfg = _mine(tmp_path)
    assert first.run_first(cfg) == 0
    out = capsys.readouterr().out
    assert out.index("Expect about") < out.index("python -m harvester serve")
    db = Database.from_config(cfg)
    db.init_schema()
    stored = len(db.get_enriched_articles())
    assert stored == 30
    run_pipeline(cfg)
    assert len(db.get_enriched_articles()) == 4 * 15 > stored


def test_first_needs_my_settings_and_a_model_server(tmp_path: Path, monkeypatch, capsys) -> None:
    other = settings.build({"packs": ["world"]})
    other._personal = None
    assert first.run_first(other) == 1
    monkeypatch.setattr(first.EnrichmentClient, "health_check", lambda self: False)
    assert first.run_first(_mine(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "my-settings.example.yaml" in out and "not answering" in out
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize(("works", "ready"), [(13, False), (15, True)])
def test_first_edition_says_when_most_stories_fail(
    tmp_path: Path, monkeypatch, capsys, works: int, ready: bool
) -> None:
    monkeypatch.setattr(first.EnrichmentClient, "health_check", lambda self: True)
    monkeypatch.setattr(first, "run_pipeline", lambda cfg: {"new": 30, "enriched": works})
    assert first.run_first(_mine(tmp_path)) == (0 if ready else 1)
    out = capsys.readouterr().out
    assert ("is ready" in out) is ready
    assert (f"Only {works} of 30 stories were summarized" in out and "doctor" in out) is not ready


def test_only_my_settings_sends_the_title_and_sections(tmp_path: Path) -> None:
    cfg = _mine(tmp_path, title="Home News", packs=["world", "games"])
    own = TestClient(build_app(cfg)).get("/api/profile").json()
    assert own["own_title"] == "Home News" and own["own_sections"] == ["games", "world"]
    cfg._personal = None   # as any profile loads
    other = TestClient(build_app(cfg)).get("/api/profile").json()
    assert set(other) == {
        "profile", "dashboard_title", "watch_topics", "feeds", "model", "niches",
    }


def test_the_socks_warning_is_silenced_and_no_other() -> None:
    code = (
        "import sys, warnings; sys.modules['socks'] = None\n"
        "import harvester.__main__\ntry:\n    import urllib3.contrib.socks\nexcept ImportError:\n    pass\n"
        "warnings.warn('something else')"
    )
    done = subprocess.run([sys.executable, "-W", "default", "-c", code], cwd=ROOT,
                          capture_output=True, text=True, check=True)
    assert "SOCKS support" not in done.stderr and "something else" in done.stderr


# ── doctor ────────────────────────────────────────────────────────────────────

def test_doctor_report_is_safe_to_post(tmp_path: Path, monkeypatch, capsys, fake_world) -> None:
    secrets = {
        "DISCORD_BRIEFING_WEBHOOK_URL": "https://discord.test/api/webhooks/SECRETHOOK",
        "NTFY_TOPIC": "SECRETTOPIC",
        "FOOTBALL_DATA_API_KEY": "SECRETKEY",
        "SH_BACKUP_DIR": str(Path.home() / "SECRETBACKUP"),
        "LLM_BASE_URL": "http://SECRETHOST.test:9/v1",
    }
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(ROOT)
    path = tmp_path / "my-settings.yaml"
    path.write_text(yaml.safe_dump({
        "title": "SECRETTITLE",
        "packs": ["world"],
        "extra_feeds": [{"name": "SECRETFEED", "url": "https://secret.test/SECRETPATH"}],
        "follows": [{"name": "SECRETFOLLOW"}],
        "morning_briefing": {"enabled": True, "folder": str(tmp_path / "SECRETFOLDER")},
    }), encoding="utf-8")
    assert doctor.run(str(path)) == 1   # the briefing folder is missing
    out = capsys.readouterr().out
    assert "SECRET" not in out.upper().replace("SECRET SCAN", "")
    for private in (str(Path.home()), Path.home().as_posix(), str(tmp_path), str(ROOT)):
        assert private.lower() not in out.lower()
    assert "Your extra feed number 1: error 404" in out
    assert "Morning briefing: the folder is not there." in out
    assert not (tmp_path / "SECRETFOLDER").exists()


def test_doctor_scrubs_the_home_folder() -> None:
    assert doctor.scrub(f"at {Path.home() / 'x'}") .startswith("at ~")


# ── The author's daily run is unchanged ───────────────────────────────────────

# Computed with the code on main (64575f8), before this change.
# _LOADED was made again when `events` was added to the settings: without it the value was the same.
_PROFILE_FILE = "832c990a11ed09b7d9bb7c7f9140c6aff1706b0f1c581037a519ae81c0c6d0fe"
_LOADED = "717611b8284e32926e19190f7160a82333aa7d55e7ded050574b0b1741b7c9e5"
_PINS = {
    "code_sha256": "bb21d52151a3d784b5b0735a93c685a6ec015efd997099083053ded341a075f2",
    "config_sha256": "a32c810ed984336823013483f865c9ed81f236c5d5991d5067bfad9f9b3857d4",
    "template_sha256": "7efefd13f1b290858d94681e6255448ae9a355f8c390e5ae7e3d1d71c8038412",
}


@pytest.mark.skipif(date.today() > date(2027, 1, 10), reason="the pilot is over")
def test_the_daily_profile_loads_as_it_did_on_main(tmp_path: Path, monkeypatch) -> None:
    source = (ROOT / settings.DEFAULT_PROFILE).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(source).hexdigest() != _PROFILE_FILE:
        pytest.skip("daily-briefing.yaml has changed since")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    copy = tmp_path / "configs" / "profiles" / "daily-briefing.yaml"  # away from library.local.yaml
    copy.parent.mkdir(parents=True)
    copy.write_bytes(source)
    for loader in (load_profile, settings.load_config):
        cfg = loader(copy)
        dumped = json.dumps(cfg.model_dump(mode="json"), sort_keys=True)
        assert hashlib.sha256(dumped.encode()).hexdigest() == _LOADED
        assert cfg.personal is None
    assert plan_fingerprints(cfg) == _PINS
