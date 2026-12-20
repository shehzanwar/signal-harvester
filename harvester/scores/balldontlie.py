"""BALLDONTLIE: NBA and NFL games for followed teams. Free plan: 5 calls a minute."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx

from harvester.scores.common import (
    DAYS_AHEAD,
    DAYS_BACK,
    get_json,
    iso_utc,
    match,
    season_start_year,
)

BASE = "https://api.balldontlie.io"
_PATHS = {"nba": "/v1", "nfl": "/nfl/v1"}
_OFF = {"postponed", "canceled", "suspended", "abandoned"}
# The month each league's new season can be assumed to have begun.
_SEASON_MONTH = {"nba": 9, "nfl": 3}


def status_of(state: str, text: str) -> str:
    if state == "in_progress":
        return "live"
    if state == "final" or (not state and text.startswith("Final")):
        return "finished"
    return "off" if state in _OFF else "scheduled"


def to_match(league: str, row: dict[str, Any], teams: dict[int, str]) -> dict[str, Any]:
    """`teams` maps this league's BALLDONTLIE team ids to follow ids."""
    home, away = row["home_team"], row["visitor_team"]
    sides = {teams[t["id"]]: side for side, t in (("home", home), ("away", away))
             if t["id"] in teams}
    # NBA games carry `datetime` and a plain `date`; NFL games put the time in `date`.
    when = row.get("datetime") or (row["date"] if "T" in row["date"] else "")
    state, text = row.get("status_state") or "", row.get("status") or ""
    status = status_of(state, text)
    played = status in ("live", "finished")
    detail = text if status == "live" else (state.title() if status == "off" else "")
    return match(
        source=league, upstream_id=row["id"],
        kickoff=iso_utc(when) if when else f"{row['date'][:10]}T12:00:00Z",
        time_known=bool(when), status=status, detail=detail, competition=league.upper(),
        home=home.get("full_name") or home.get("name") or "TBD",
        away=away.get("full_name") or away.get("name") or "TBD",
        # Unplayed games report 0-0.
        home_score=row.get("home_team_score") if played else None,
        away_score=row.get("visitor_team_score") if played else None,
        sides=sides, team_ids=[t["id"] for t in (home, away) if t["id"] in teams],
        day=row["date"][:10], season=row.get("season"),
    )


def fetch(client: httpx.Client, key: str, league: str, abbreviations: dict[str, str],
          today: date) -> list[dict[str, Any]]:
    """`abbreviations` maps team abbreviations ("LAL", "SF") to follow ids."""
    base, auth = BASE + _PATHS[league], {"Authorization": key}
    listed = get_json(client, f"{base}/teams", headers=auth)["data"]
    teams = {t["id"]: abbreviations[t["abbreviation"]] for t in listed
             if t.get("abbreviation") in abbreviations}
    missing = set(abbreviations.values()) - set(teams.values())
    if missing:
        raise ValueError(f"{league}: no team found for {', '.join(sorted(missing))}")
    params: list[tuple[str, Any]] = [("team_ids[]", i) for i in teams] + [("per_page", 100)]
    start, end = today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD)
    if league == "nba":
        params += [("start_date", start.isoformat()), ("end_date", end.isoformat())]
    else:
        # The NFL endpoint has no date range: ask for the season and cut it here.
        params.append(("seasons[]", season_start_year(today, _SEASON_MONTH[league])))
    rows = get_json(client, f"{base}/games", headers=auth, params=params)["data"]
    games = [to_match(league, r, teams) for r in rows]
    return [g for g in games if start.isoformat() <= g["kickoff"][:10] <= end.isoformat()]
