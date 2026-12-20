"""What the score adapters share: one shape for a match, and one way to ask."""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx

# Jolpica asks callers to name themselves. No personal details belong here.
USER_AGENT = "SignalHarvester/1.0"
_TIMEOUT = 20.0

# The window the morning fetch covers: the last 7 days and the next 14.
DAYS_BACK = 7
DAYS_AHEAD = 14


def get_json(client: httpx.Client, url: str, *, params: Any = None,
             headers: dict[str, str] | None = None) -> Any:
    """One request. Errors carry the address and status, never the headers."""
    res = client.get(url, params=params, headers=headers or {})
    res.raise_for_status()
    return res.json()


def new_client() -> httpx.Client:
    return httpx.Client(timeout=_TIMEOUT, headers={"User-Agent": USER_AGENT})


def iso_utc(value: str) -> str:
    """Any ISO timestamp as UTC with a Z, so the phone can show it in its own zone."""
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def season_start_year(today: date, first_month: int) -> int:
    """The year a season that runs over New Year is named after."""
    return today.year if today.month >= first_month else today.year - 1


def match(*, source: str, upstream_id: int, kickoff: str, time_known: bool, status: str,
          detail: str, competition: str, home: str, away: str, home_score: int | None,
          away_score: int | None, sides: dict[str, str], team_ids: list[int],
          day: str, season: int | None = None) -> dict[str, Any]:
    """The one shape every source is turned into. status: scheduled, live, finished or off."""
    return {
        "id": f"{source}:{upstream_id}", "source": source, "upstream_id": upstream_id,
        "kickoff": kickoff, "time_known": time_known, "status": status, "detail": detail,
        "competition": competition, "home": home, "away": away,
        "home_score": home_score, "away_score": away_score,
        # {follow id: "home" | "away"}
        "sides": sides, "team_ids": team_ids, "day": day, "season": season,
    }
