"""Tests for the private site: export, upload safety, tap pull and the secret scan.

Nothing here talks to Cloudflare: the upload and every request are faked.
"""
from __future__ import annotations

import json
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harvester import previous, private_site
from harvester.cloudflare_api import CloudflareError, Settings
from harvester.config import FundName, LibraryConfig, ProfileConfig, load_profile
from harvester.export import export_site
from harvester.publish import PublishError, publish_data
from harvester.store.db import Database
from harvester.taps import pull_taps

_REPO = Path(__file__).parent.parent
_PROFILE = _REPO / "configs" / "profiles" / "daily-briefing.yaml"
_NOW = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
TEAM = "team.example.com"
SETTINGS = Settings(
    project="p", api_token="t", account_id="a", d1_id="d", team_domain=TEAM,
    access_aud="aud", client_id="id", client_secret="secret",
)


@pytest.fixture
def cfg(tmp_path: Path) -> ProfileConfig:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    # Every source read from the internet is off here, whatever the profile says: an
    # upload in a test must not reach a live site or the real output folder.
    for source in (cfg.scores, cfg.house_trades, cfg.senate_trades, cfg.oge_trades,
                   cfg.company_insiders, cfg.big_funds, cfg.story_trades, cfg.related, cfg.previous):
        source.enabled = False
    cfg.libraries = {"x": LibraryConfig(name="L", links={"nytimes.com": "https://lib.example.org"})}
    db = Database.from_config(cfg)
    db.init_schema()
    rows = [
        ("free", "BBC World News", "https://www.bbc.co.uk/1", 0),
        ("paid", "NYT Business", "https://www.nytimes.com/2", 0),
        ("old", "BBC World News", "https://www.bbc.co.uk/3", 45),
    ]
    with db._conn() as con:
        for aid, feed, url, age in rows:
            when = (_NOW - timedelta(days=age)).isoformat()
            con.execute(
                "INSERT INTO articles (id, feed_name, url, title, fetched_at, extracted_text,"
                " summary, status) VALUES (?,?,?,?,?,?,'teaser','enriched')",
                (aid, feed, url, aid, when, f"BODY {aid} " + "x" * 400),
            )
            con.execute(
                "INSERT INTO enrichments (article_id, summary, tier, sentiment_label,"
                " sentiment_score, tags, model, prompt_version, raw_response, enriched_at,"
                " taste_match) VALUES (?,'s','T2','neutral',0.0,'[]','m','v1','raw',?,?)",
                (aid, when, '{"title": "Film"}'),
            )
    return cfg


def _read(data: Path, name: str) -> dict:
    return json.loads((data / name).read_text(encoding="utf-8"))


def test_private_export(cfg: ProfileConfig, tmp_path: Path) -> None:
    export_site(cfg, out_dir=str(tmp_path / "out"), private=True)
    data = tmp_path / "out" / "data"
    cards = {a["id"]: a for a in _read(data, "index-today.json")["items"]}
    assert cards["paid"]["library"]["url"] == "https://lib.example.org"
    assert cards["free"]["taste_match"] == {"title": "Film"}

    day = _read(data, "detail/2026-12-10.json")
    text = _read(data, "text/2026-12-10.json")
    assert text["free"]["reader_text"].startswith("BODY free")
    assert "reader_text" not in day["free"] and "paid" not in text
    # Older days share one file per month, so the file count stays flat.
    assert "old" in _read(data, "detail/2026-10.json")
    meta = _read(data, "meta.json")
    assert meta["private"] and meta["detail_days"] == ["2026-12-10"]
    for path in data.rglob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert "teaser" not in text and "raw_response" not in text, path


def test_private_export_is_never_published(cfg: ProfileConfig, tmp_path: Path) -> None:
    export_site(cfg, out_dir=str(tmp_path / "out"), private=True)
    with pytest.raises(PublishError, match="private"):
        publish_data(tmp_path / "out", push=False)


# ── exposure check ────────────────────────────────────────────────────────────

LOGIN = httpx.Response(302, headers={"location": f"https://{TEAM}/cdn-cgi/access/login/p.pages.dev"})


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200),
        httpx.Response(403),
        httpx.Response(302, headers={"location": "https://evil.example.com/cdn-cgi/access/login"}),
        httpx.Response(302, headers={"location": f"https://{TEAM}/somewhere-else"}),
    ],
)
def test_anything_but_the_access_login_counts_as_exposed(response: httpx.Response) -> None:
    exposed, unreachable = private_site.check_addresses(
        ["p.pages.dev"], TEAM, delay=0, get=lambda url: response
    )
    assert len(exposed) == len(private_site._CHECK_PATHS) and unreachable == []


@pytest.mark.parametrize("response", [None, httpx.Response(522)])
def test_an_address_that_serves_nothing_is_not_called_exposed(response) -> None:
    def get(url: str) -> httpx.Response:
        if response is None:
            raise httpx.ConnectError("certificate not ready")
        return response

    exposed, unreachable = private_site.check_addresses(["new.p.pages.dev"], TEAM, delay=0, get=get)
    assert exposed == [] and len(unreachable) == len(private_site._CHECK_PATHS)


def test_login_redirect_passes_and_a_slow_new_address_is_retried() -> None:
    answers = [httpx.Response(404), LOGIN, LOGIN, LOGIN]
    result = private_site.check_addresses(["p.pages.dev"], TEAM, delay=0, get=lambda u: answers.pop(0))
    assert result == ([], [])


class FakeApi:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.deleted: list[str] = []
        self.live = [{"id": str(i), "url": f"https://h{i}.p.pages.dev", "created_on": str(9 - i)}
                     for i in range(3)]

    def project(self):
        return {"subdomain": "p.pages.dev"}

    def deployments(self):
        return [d for d in self.live if d["id"] not in self.deleted]

    def delete_deployment(self, deployment_id: str) -> None:
        self.deleted.append(deployment_id)

    def d1_size(self):
        return 0

    def daily_usage(self, day: str):
        return {"requests": 90_000, "rows_read": 1, "rows_written": 1}


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Fake everything outside the PC; record uploads and alerts."""
    state: dict = {"uploads": [], "alerts": [], "checks": [], "exposed_after": 99, "fail": 0,
                   "unreachable": []}
    api = FakeApi(SETTINGS)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("app", encoding="utf-8")

    def upload_stage(s, stage):
        if state["fail"]:
            state["fail"] -= 1
            raise CloudflareError("network down")
        state["uploads"].append((stage / "dist" / "index.html").read_text(encoding="utf-8"))

    def exposed(hosts, team, **kwargs):
        state["checks"].append(hosts)
        bad = ["https://p.pages.dev/"] if len(state["checks"]) > state["exposed_after"] else []
        return bad, list(state["unreachable"])

    monkeypatch.setattr(private_site, "Api", lambda s: api)
    monkeypatch.setattr(private_site, "build_frontend", lambda: dist)
    monkeypatch.setattr(private_site, "upload_stage", upload_stage)
    monkeypatch.setattr(private_site, "check_addresses", exposed)
    monkeypatch.setattr(private_site, "notify", lambda title, msg, **kw: state["alerts"].append(msg))
    state["api"] = api
    return state


def _deploy(cfg: ProfileConfig, tmp_path: Path, **kwargs) -> int:
    return private_site.deploy(
        cfg, settings=kwargs.pop("settings", SETTINGS), work=tmp_path / "work", retry_delay=0, **kwargs
    )


def test_upload_prunes_old_deployments_and_warns_near_limits(cfg, cloud, tmp_path) -> None:
    assert _deploy(cfg, tmp_path) == 0
    assert cloud["uploads"] == ["app"]
    assert cloud["api"].deleted == ["2"]
    assert any("Functions requests per day" in a for a in cloud["alerts"])


def test_no_upload_when_the_site_has_no_login(cfg, cloud, tmp_path) -> None:
    cloud["exposed_after"] = 0
    assert _deploy(cfg, tmp_path) == 1
    assert cloud["uploads"] == []
    assert any("Not uploading" in a for a in cloud["alerts"])


def test_exposure_after_upload_takes_the_site_down(cfg, cloud, tmp_path) -> None:
    cloud["exposed_after"] = 1  # fine before the upload, open after it
    assert _deploy(cfg, tmp_path) == 1
    assert cloud["uploads"][0] == "app"
    assert "Nothing is published here" in cloud["uploads"][1]
    assert {"0", "1"} <= set(cloud["api"].deleted)
    assert any("EXPOSED" in a for a in cloud["alerts"])


def test_unreachable_deployment_address_alerts_but_takes_nothing_down(cfg, cloud, tmp_path) -> None:
    cloud["unreachable"] = ["https://h0.p.pages.dev/"]
    assert _deploy(cfg, tmp_path) == 1
    assert cloud["uploads"] == ["app"], "no empty page over a good upload"
    assert cloud["api"].deleted == ["2"], "only the usual pruning"
    assert any("could not check" in a for a in cloud["alerts"])


def test_no_upload_when_the_main_address_cannot_be_checked(cfg, cloud, tmp_path) -> None:
    cloud["unreachable"] = ["https://p.pages.dev/"]
    assert _deploy(cfg, tmp_path) == 1
    assert cloud["uploads"] == []


def test_upload_is_retried_once_then_alerts(cfg, cloud, tmp_path) -> None:
    cloud["fail"] = 1
    assert _deploy(cfg, tmp_path) == 0
    cloud["fail"] = 2
    assert _deploy(cfg, tmp_path) == 1
    assert any("previous data" in a for a in cloud["alerts"])


def test_unconfigured_does_nothing_and_missing_access_settings_blocks(cfg, cloud, tmp_path) -> None:
    assert _deploy(cfg, tmp_path, settings=Settings()) == 0
    half = Settings(project="p", api_token="t", account_id="a")
    assert _deploy(cfg, tmp_path, settings=half) == 1
    assert cloud["uploads"] == []
    # The empty bootstrap page needs none of the Access settings.
    assert _deploy(cfg, tmp_path, settings=half, placeholder=True) == 0
    assert "Nothing is published here" in cloud["uploads"][0]


def test_stage_has_functions_and_config_but_a_placeholder_has_no_data(cfg, cloud, tmp_path) -> None:
    stage = private_site.assemble(SETTINGS, tmp_path / "dist", None, tmp_path / "w")
    assert (stage / "functions" / "_middleware.js").is_file()
    assert not (stage / "dist" / "data").exists()
    config = (stage / "wrangler.toml").read_text(encoding="utf-8")
    assert 'ACCESS_AUD = "aud"' in config and 'database_id = "d"' in config
    assert "secret" not in config


# ── company insiders and big funds ────────────────────────────────────────────

_INSIDERS = {"generated_at": "2026-12-10T14:00:00Z", "as_of": "2026-12-09", "days": []}
_FUND_CARDS = {"generated_at": "2026-12-10T14:00:00Z", "funds": [{"name": "Alpha"}]}


def _sources(monkeypatch: pytest.MonkeyPatch, *, broken: bool = False) -> list:
    """Stand-ins for both readers. Returns what each was asked."""
    asked: list = []

    def insiders() -> dict:
        asked.append("insiders")
        if broken:
            raise RuntimeError("source down")
        return _INSIDERS

    def funds(*, funds) -> dict:
        asked.append([(f.name, f.cik, f.compact) for f in funds])
        return _FUND_CARDS

    monkeypatch.setattr(private_site.insiders, "collect", insiders)
    monkeypatch.setattr(private_site.funds, "collect", funds)
    return asked


def _switch_on(cfg: ProfileConfig) -> None:
    cfg.company_insiders.enabled = cfg.big_funds.enabled = True
    cfg.big_funds.funds = [FundName(name="Alpha", cik="1000001", compact=True)]


def test_insiders_and_funds_go_up_with_the_site(cfg, cloud, tmp_path, monkeypatch) -> None:
    asked = _sources(monkeypatch)
    _switch_on(cfg)
    assert _deploy(cfg, tmp_path) == 0
    data = tmp_path / "work" / "data"
    assert _read(data, "insiders.json") == _INSIDERS and _read(data, "funds.json") == _FUND_CARDS
    assert asked == ["insiders", [("Alpha", "1000001", True)]]


def test_a_failing_source_stops_neither_the_other_nor_the_upload(
    cfg, cloud, tmp_path, monkeypatch
) -> None:
    _sources(monkeypatch, broken=True)
    _switch_on(cfg)
    assert _deploy(cfg, tmp_path) == 0 and cloud["uploads"] == ["app"]
    data = tmp_path / "work" / "data"
    assert not (data / "insiders.json").exists() and (data / "funds.json").is_file()


def test_switched_off_neither_source_is_asked(cfg, cloud, tmp_path, monkeypatch) -> None:
    asked = _sources(monkeypatch)
    cfg.company_insiders.enabled = cfg.big_funds.enabled = False
    assert _deploy(cfg, tmp_path) == 0 and asked == []


def test_a_failure_matching_stories_stops_nothing(cfg, cloud, tmp_path, monkeypatch) -> None:
    def broken(data: Path) -> None:
        raise ValueError("bad input")

    monkeypatch.setattr(private_site.story_trades, "write", broken)
    cfg.story_trades.enabled = True
    assert _deploy(cfg, tmp_path) == 0 and cloud["uploads"] == ["app"]
    assert not (tmp_path / "work" / "data" / "story_trades.json").exists()


def test_trades_on_stories_are_matched_only_when_switched_on(cfg, cloud, tmp_path, monkeypatch) -> None:
    asked: list[Path] = []
    monkeypatch.setattr(private_site.story_trades, "write", asked.append)
    assert _deploy(cfg, tmp_path) == 0 and asked == []
    cfg.story_trades.enabled = True
    assert _deploy(cfg, tmp_path) == 0 and asked == [tmp_path / "work" / "data"]


def test_the_upload_takes_deleted_stories_and_goes_on_without_them(cfg, cloud, tmp_path, caplog) -> None:
    cfg.previous.enabled = True
    cfg.previous.archive = str(tmp_path / "archive.db")
    with closing(previous.Archive(Path(cfg.previous.archive))) as archive:
        archive.con.execute(
            "INSERT INTO stories (id, hash, model, day, published, title, outlet, url, summary, names, tags,"
            " tier, event, vec) VALUES ('gone','h','m','2026-08-01','2026-08-01T10:00:00Z','Gone','BBC',"
            "'https://example.org/gone','s','[]','[]','T2','gone',x'00')"
        )
        archive.con.commit()
    assert _deploy(cfg, tmp_path) == 0
    month = tmp_path / "work" / "stage" / "dist" / "data" / "older" / "2026-08.json"
    assert json.loads(month.read_text(encoding="utf-8"))["total"] == 1

    Path(cfg.previous.archive).write_text("not a database", encoding="utf-8")
    cloud["uploads"].clear()
    assert _deploy(cfg, tmp_path) == 0 and cloud["uploads"] == ["app"]
    assert "no deleted stories for search this time" in caplog.text
    assert not month.exists()


@pytest.mark.parametrize("name", ["insiders.json", "funds.json", "story_trades.json", "older"])
def test_insiders_and_funds_never_go_to_the_public_demo(tmp_path: Path, name: str) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / name).write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError, match=f"holds {name}"):
        publish_data(tmp_path, push=False)


# ── taps ──────────────────────────────────────────────────────────────────────

TAP = {"id": "1", "article_id": "free", "action": "more", "value": None, "created_at": "2026-12-10"}


def _server(queue: list[dict], fail_ack: bool = False):
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.method == "GET":
            return httpx.Response(200, json={"taps": list(queue)})
        if fail_ack:
            return httpx.Response(500)
        ids = json.loads(request.content)["ids"]
        queue[:] = [t for t in queue if t["id"] not in ids]
        return httpx.Response(200, json={"deleted": len(ids)})

    return httpx.Client(base_url="https://p.pages.dev", transport=httpx.MockTransport(handle)), calls


def _stored(cfg: ProfileConfig) -> list[str]:
    with Database.from_config(cfg)._conn() as con:
        return [r["id"] for r in con.execute("SELECT id FROM feedback")]


def test_taps_are_stored_once_and_deleted_only_after_saving(cfg: ProfileConfig) -> None:
    queue = [dict(TAP)]
    client, calls = _server(queue, fail_ack=True)
    assert pull_taps(cfg, SETTINGS, client) == 1
    assert _stored(cfg) == ["1"] and queue, "kept on the site when the ack fails"

    client, calls = _server(queue)
    assert pull_taps(cfg, SETTINGS, client) == 0
    assert _stored(cfg) == ["1"] and queue == []


def test_taps_login_page_changes_nothing(cfg: ProfileConfig) -> None:
    client = httpx.Client(
        base_url="https://p.pages.dev", transport=httpx.MockTransport(lambda r: LOGIN)
    )
    assert pull_taps(cfg, SETTINGS, client) == 1
    assert _stored(cfg) == []


# ── secret scan ───────────────────────────────────────────────────────────────

def test_secret_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(_REPO / "scripts"))
    sys.modules.pop("check_secrets", None)
    from check_secrets import find

    # Built at run time so this file does not trip the scan itself.
    value = "a1B2" * 10
    bad = [
        ("a", 1, f"CLOUDFLARE_API_TOKEN={value}"),
        ("a", 2, f'CF_ACCESS_CLIENT_SECRET: "{value}"'),
        ("a", 3, "id = " + "0f" * 16 + ".access"),
    ]
    ok = [
        ("a", 4, "CLOUDFLARE_API_TOKEN="),
        ("a", 5, "token = os.environ.get('CLOUDFLARE_API_TOKEN')"),
        ("a", 6, "          GH_TOKEN: ${{ github.token }}"),
    ]
    assert len(find(bad + ok)) == len(bad)
    assert value not in " ".join(find(bad)), "the value itself is never printed"
