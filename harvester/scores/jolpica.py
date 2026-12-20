"""Jolpica F1: the race weekend, last result and standings. No key.

Non-commercial use only; the data is CC BY-NC-SA 4.0, so the card credits it.
Limits are 4 calls a second and 500 an hour; a morning uses five.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any

import httpx

from harvester.scores.common import DAYS_AHEAD, DAYS_BACK, get_json, iso_utc

BASE = "https://api.jolpi.ca/ergast/f1"
_SESSIONS = (
    ("FirstPractice", "Practice 1"), ("SecondPractice", "Practice 2"),
    ("ThirdPractice", "Practice 3"), ("SprintQualifying", "Sprint qualifying"),
    ("Sprint", "Sprint"), ("Qualifying", "Qualifying"),
)


def _session(name: str, at: dict[str, Any]) -> dict[str, Any]:
    clock = at.get("time")
    return {"name": name, "time_known": bool(clock),
            "start": iso_utc(f"{at['date']}T{clock or '12:00:00Z'}")}


def sessions(race: dict[str, Any]) -> list[dict[str, Any]]:
    found = [_session(label, race[key]) for key, label in _SESSIONS if key in race]
    found.append(_session("Race", race))
    return sorted(found, key=lambda s: s["start"])


def _driver(row: dict[str, Any]) -> str:
    return f"{row['Driver']['givenName']} {row['Driver']['familyName']}"


def _places(rows: list[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    return [{"position": int(r["position"]), "name": _driver(r),
             "team": (r.get("Constructor") or {}).get("name", "")} for r in rows[:limit]]


def _standings(body: dict[str, Any], key: str) -> list[dict[str, Any]]:
    lists = body["MRData"]["StandingsTable"]["StandingsLists"]
    rows = lists[0][key] if lists else []
    return [{"position": int(r.get("position") or n),
             "name": _driver(r) if "Driver" in r else r["Constructor"]["name"],
             "points": float(r["points"])} for n, r in enumerate(rows[:10], 1)]


def fetch(client: httpx.Client, now: datetime, pause: float = 0.5) -> dict[str, Any] | None:
    """The weekend worth a card, or None out of season.

    {next: a weekend starting within 14 days, last: a race of the past 7 days,
    drivers, constructors}
    """
    def ask(path: str) -> Any:
        time.sleep(pause)
        return get_json(client, f"{BASE}/{path}")

    today: date = now.date()
    races = ask("current/races/")["MRData"]["RaceTable"]["Races"]
    upcoming = [r for r in races if today <= date.fromisoformat(r["date"])]
    past = [r for r in races if date.fromisoformat(r["date"]) < today]

    nxt = None
    if upcoming:
        race = upcoming[0]
        plan = sessions(race)
        if date.fromisoformat(plan[0]["start"][:10]) <= today + timedelta(days=DAYS_AHEAD):
            nxt = {"name": race["raceName"], "round": int(race["round"]), "sessions": plan,
                   "qualifying": []}
            quali = next((s for s in plan if s["name"] == "Qualifying"), None)
            if quali and datetime.fromisoformat(quali["start"].replace("Z", "+00:00")) < now:
                found = ask(f"{race['season']}/{race['round']}/qualifying/")
                got = found["MRData"]["RaceTable"]["Races"]
                nxt["qualifying"] = _places(got[0]["QualifyingResults"]) if got else []

    last = None
    if past and date.fromisoformat(past[-1]["date"]) >= today - timedelta(days=DAYS_BACK):
        race = past[-1]
        got = ask(f"{race['season']}/{race['round']}/results/")["MRData"]["RaceTable"]["Races"]
        last = {"name": race["raceName"], "date": race["date"],
                "results": _places(got[0]["Results"]) if got else []}

    if not nxt and not last:
        return None
    season = races[0]["season"]
    return {
        "next": nxt, "last": last,
        "drivers": _standings(ask(f"{season}/driverstandings/"), "DriverStandings"),
        "constructors": _standings(ask(f"{season}/constructorstandings/"), "ConstructorStandings"),
    }
