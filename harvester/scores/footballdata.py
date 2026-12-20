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
        home=home.get("shortName") or home.get("name") or "TBD",
        away=away.get("shortName") or away.get("name") or "TBD",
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
