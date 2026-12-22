"""football-data.org: fixtures and results for followed football clubs.

Free plan: 10 calls a minute, scores are delayed, and the terms require the
credit "Football data provided by the Football-Data.org API".
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx

from harvester.scores.common import DAYS_AHEAD, DAYS_BACK, get_json, iso_utc, match

BASE = "https://api.football-data.org/v4"
_LIVE = {"IN_PLAY", "PAUSED", "LIVE", "EXTRA_TIME", "PENALTY_SHOOTOUT"}
_DETAIL = {"PAUSED": "Half time", "EXTRA_TIME": "Extra time", "PENALTY_SHOOTOUT": "Penalties",
           "POSTPONED": "Postponed", "CANCELLED": "Cancelled", "SUSPENDED": "Suspended"}
# The source's short names are used as they are, except these: clipped, or unclear alone.
_NAMES = {
    77: "Athletic Club", 78: "Atlético Madrid", 351: "Nottingham Forest", 397: "Brighton",
    1887: "Shakhtar Donetsk", 1899: "AEK Athens", 5335: "Racing Santander",
    7509: "Slovan Bratislava",
}


def team_name(team: dict[str, Any]) -> str:
    return _NAMES.get(team.get("id") or 0) or team.get("shortName") or team.get("name") or "TBD"


def status_of(raw: str) -> str:
    if raw in _LIVE:
        return "live"
    if raw in ("FINISHED", "AWARDED"):
        return "finished"
    return "off" if raw in ("POSTPONED", "CANCELLED", "SUSPENDED") else "scheduled"


def to_match(row: dict[str, Any], teams: dict[int, str]) -> dict[str, Any]:
    """`teams` maps football-data team ids to follow ids."""
    home, away = row["homeTeam"], row["awayTeam"]
    sides = {teams[t["id"]]: side for side, t in (("home", home), ("away", away))
             if t.get("id") in teams}
    full = (row.get("score") or {}).get("fullTime") or {}
    kickoff = iso_utc(row["utcDate"])
    return match(
        source="football-data", upstream_id=row["id"], kickoff=kickoff,
        # SCHEDULED means the day is set but the kick-off time isn't yet.
        time_known=row["status"] != "SCHEDULED",
        status=status_of(row["status"]), detail=_DETAIL.get(row["status"], ""),
        competition=(row.get("competition") or {}).get("name", ""),
        home=team_name(home),
        away=team_name(away),
        home_score=full.get("home"), away_score=full.get("away"), sides=sides,
        team_ids=[t["id"] for t in (home, away) if t.get("id") in teams], day=kickoff[:10],
    )


def fetch(client: httpx.Client, key: str, teams: dict[int, str], today: date) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for team_id in teams:
        body = get_json(
            client, f"{BASE}/teams/{team_id}/matches", headers={"X-Auth-Token": key},
            params={"dateFrom": (today - timedelta(days=DAYS_BACK)).isoformat(),
                    "dateTo": (today + timedelta(days=DAYS_AHEAD)).isoformat()},
        )
        for row in body["matches"]:
            m = to_match(row, teams)
            found[m["id"]] = m  # two followed clubs can play each other
    return list(found.values())
