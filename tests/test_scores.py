"""Fixtures, scores and race weekends: the adapters, the morning fetch and the switch.

Nothing here talks to a source: every response is made up.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harvester import private_site
from harvester.config import ProfileConfig, ScoreTeam, load_profile
from harvester.publish import PublishError, publish_data
from harvester.scores import balldontlie, footballdata, jolpica
from harvester.scores.common import iso_utc
from harvester.scores.fetch import check, collect, write_scores

_REPO = Path(__file__).parent.parent
_FIXTURES = Path(__file__).parent / "fixtures" / "scores"
UPSTREAM = json.loads((_FIXTURES / "upstream.json").read_text(encoding="utf-8"))
CASES = json.loads((_FIXTURES / "live_cases.json").read_text(encoding="utf-8"))
NOW = datetime(2027, 1, 8, 14, 0, tzinfo=UTC)
FOLLOWED = {"manchester-united", "fc-barcelona", "real-madrid", "la-lakers",
            "san-francisco-49ers", "formula-1"}
KEYS = {"FOOTBALL_DATA_API_KEY": "fd-sentinel-key", "BALLDONTLIE_API_KEY": "bdl-sentinel-key"}


def _race(name: str, day: str, round_: int) -> dict:
    friday = (date.fromisoformat(day) - timedelta(days=2)).isoformat()
    saturday = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    return {"season": "2027", "round": str(round_), "raceName": name, "date": day, "time": "15:00:00Z",
            "FirstPractice": {"date": friday, "time": "11:30:00Z"},
            "Qualifying": {"date": saturday, "time": "15:00:00Z"}}


def _driver(position: int) -> dict:
    return {"position": str(position), "points": "25",
            "Driver": {"givenName": "Test", "familyName": f"Driver{position}"},
            "Constructor": {"name": "Test Team"}}


def _jolpica(path: str, races: list[dict]) -> dict:
    if path.endswith("races/"):
        return {"MRData": {"RaceTable": {"Races": races}}}
    if path.endswith("qualifying/"):
        return {"MRData": {"RaceTable": {"Races": [{"QualifyingResults": [_driver(1), _driver(2)]}]}}}
    if path.endswith("results/"):
        return {"MRData": {"RaceTable": {"Races": [{"Results": [_driver(1), _driver(2)]}]}}}
    key = "DriverStandings" if "driver" in path else "ConstructorStandings"
    rows = [_driver(1)] if key == "DriverStandings" else [
        {"position": "1", "points": "40", "Constructor": {"name": "Test Team"}}]
    return {"MRData": {"StandingsTable": {"StandingsLists": [{key: rows}]}}}


RACES = [_race("Past Grand Prix", "2027-01-03", 1), _race("Next Grand Prix", "2027-01-10", 2)]


def _client(broken: str = "", races: list[dict] = RACES, seen: list | None = None) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(request)
        host, path = request.url.host, request.url.path
        if host == "api.football-data.org":
            source, body = "football-data", UPSTREAM["football-data"]
        elif host == "api.balldontlie.io":
            source = "nfl" if path.startswith("/nfl/") else "nba"
            body = UPSTREAM[f"{source}-{path.rsplit('/', 1)[1]}"]
        else:
            source, body = "f1", _jolpica(path, races)
        if source == broken:
            return httpx.Response(500, text=f"broken {url}")
        return httpx.Response(200, json=body)
    return httpx.Client(transport=httpx.MockTransport(answer))


@pytest.fixture
def cfg(monkeypatch: pytest.MonkeyPatch) -> ProfileConfig:
    monkeypatch.setattr(jolpica.time, "sleep", lambda _: None)
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)
    cfg = load_profile(_REPO / "configs" / "profiles" / "daily-briefing.yaml")
    cfg.scores.enabled = True
    return cfg


def test_clipped_football_names_are_spelled_out() -> None:
    assert footballdata.team_name({"id": 351, "shortName": "Nottingham"}) == "Nottingham Forest"
    assert footballdata.team_name({"id": 66, "shortName": "Man United"}) == "Man United"
    assert footballdata.team_name({"id": 1, "shortName": None, "name": "Some FC"}) == "Some FC"
    assert footballdata.team_name({"id": None, "name": None}) == "TBD"  # a cup tie not drawn yet


def test_nothing_is_written_when_the_switch_is_off(tmp_path: Path) -> None:
    cfg = load_profile(_REPO / "configs" / "profiles" / "daily-briefing.yaml")
    cfg.scores.enabled = False
    write_scores(cfg, tmp_path, FOLLOWED, client=_client())
    private_site._add_scores(cfg, tmp_path)
    assert not list(tmp_path.iterdir())


def test_every_followed_team_in_the_profile_exists() -> None:
    cfg = load_profile(_REPO / "configs" / "profiles" / "daily-briefing.yaml")
    ids = {f.id for f in cfg.follows}
    assert set(cfg.scores.teams) <= ids and set(cfg.scores.f1_follows) <= ids
    with pytest.raises(ValueError):
        ScoreTeam(source="football-data")
    with pytest.raises(ValueError):
        ScoreTeam(source="nfl")


def test_each_source_is_turned_into_the_same_shape(cfg: ProfileConfig, tmp_path: Path) -> None:
    found = collect(cfg, FOLLOWED, now=NOW, client=_client(), cache=tmp_path / "c.json")
    data = {name: s["data"] for name, s in found["sources"].items()}
    assert all(s["ok"] for s in found["sources"].values())

    clasico = next(m for m in data["football-data"] if m["upstream_id"] == 102)
    assert clasico["sides"] == {"real-madrid": "home", "fc-barcelona": "away"}
    assert (clasico["status"], clasico["home_score"]) == ("finished", 2)
    assert len(data["football-data"]) == 2  # three teams asked, each match once

    [lakers] = data["nba"]
    assert lakers["kickoff"] == "2027-01-10T03:30:00Z" and lakers["day"] == "2027-01-09"
    assert lakers["home_score"] is None and lakers["team_ids"] == [14]

    [niners] = data["nfl"]  # the September game is outside the window
    assert niners["sides"] == {"san-francisco-49ers": "home"} and niners["season"] == 2026

    f1 = data["f1"]
    assert f1["next"]["name"] == "Next Grand Prix" and f1["last"]["name"] == "Past Grand Prix"
    assert [s["name"] for s in f1["next"]["sessions"]] == ["Practice 1", "Qualifying", "Race"]
    assert f1["next"]["qualifying"] == []  # not run yet
    assert f1["drivers"][0]["name"] == "Test Driver1"
    assert f1["constructors"][0]["points"] == 40


def test_only_followed_teams_are_asked_about(cfg: ProfileConfig, tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    found = collect(cfg, {"la-lakers"}, now=NOW, client=_client(seen=seen), cache=tmp_path / "c.json")
    assert list(found["sources"]) == ["nba"]
    assert {r.url.path for r in seen} == {"/v1/teams", "/v1/games"}


@pytest.mark.parametrize("broken", ["football-data", "nba", "nfl", "f1"])
def test_a_failing_source_keeps_its_last_answer_for_three_days(
    cfg: ProfileConfig, tmp_path: Path, broken: str,
) -> None:
    cache = tmp_path / "c.json"
    first = collect(cfg, FOLLOWED, now=NOW, client=_client(), cache=cache)

    later = collect(cfg, FOLLOWED, now=NOW + timedelta(days=1), client=_client(broken), cache=cache)
    old = later["sources"][broken]
    assert old["ok"] is False and old["fetched_at"] == first["sources"][broken]["fetched_at"]
    assert old["data"] == first["sources"][broken]["data"]
    assert all(s["ok"] for name, s in later["sources"].items() if name != broken)

    gone = collect(cfg, FOLLOWED, now=NOW + timedelta(days=5), client=_client(broken), cache=cache)
    assert broken not in gone["sources"]


def test_a_source_with_no_key_is_left_out(
    cfg: ProfileConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in KEYS:
        monkeypatch.delenv(name)
    found = collect(cfg, FOLLOWED, now=NOW, client=_client(), cache=tmp_path / "c.json")
    assert list(found["sources"]) == ["f1"]


def test_keys_are_sent_as_headers_and_written_nowhere(
    cfg: ProfileConfig, tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    seen: list[httpx.Request] = []
    write_scores(cfg, tmp_path, FOLLOWED, now=NOW, client=_client("nba", seen=seen),
                 cache=tmp_path / "c.json")
    for request in seen:
        assert not any(k in str(request.url) for k in KEYS.values())
    written = "".join(p.read_text(encoding="utf-8") for p in tmp_path.iterdir()) + caplog.text
    assert not any(k in written for k in KEYS.values())


def test_no_key_reaches_the_app_source() -> None:
    frontend = _REPO / "frontend" / "src"
    text = "".join(p.read_text(encoding="utf-8") for p in frontend.rglob("*.ts*"))
    for name in KEYS:
        assert name not in text


def test_off_season_has_no_race_card() -> None:
    races = [_race("Old Grand Prix", "2026-12-06", 24)]
    assert jolpica.fetch(_client(races=races), NOW, pause=0) is None


def test_qualifying_is_asked_for_once_it_has_run() -> None:
    saturday_night = datetime(2027, 1, 9, 20, 0, tzinfo=UTC)
    found = jolpica.fetch(_client(), saturday_night, pause=0)
    assert found is not None
    assert [r["position"] for r in found["next"]["qualifying"]] == [1, 2]


def test_kickoffs_are_instants_across_a_clock_change() -> None:
    # The same 8 pm UK kick-off either side of the clocks going forward on 28 March 2027.
    assert iso_utc("2027-03-27T20:00:00+00:00") == "2027-03-27T20:00:00Z"
    assert iso_utc("2027-03-29T20:00:00+01:00") == "2027-03-29T19:00:00Z"


def test_the_live_rules_agree_with_the_function() -> None:
    for case in CASES["football"]:
        row, want = case["row"], case["want"]
        assert footballdata.status_of(row["status"]) == want["status"]
    for case in CASES["ball"]:
        row, want = case["row"], case["want"]
        assert balldontlie.status_of(row.get("status_state", ""), row["status"]) == want["status"]


def test_scores_never_go_to_the_public_demo(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "scores.json").write_text("{}", encoding="utf-8")
    with pytest.raises(PublishError):
        publish_data(tmp_path, push=False)


def test_the_check_command_lists_matches_and_names_what_failed(
    cfg: ProfileConfig, capsys: pytest.CaptureFixture[str],
) -> None:
    assert check(cfg, now=NOW, client=_client()) == 0
    assert "nba: ok, 1 match(es)" in capsys.readouterr().out
    assert check(cfg, now=NOW, client=_client("nfl")) == 1
    out = capsys.readouterr().out
    assert "No answer from: nfl" in out and not any(k in out for k in KEYS.values())
