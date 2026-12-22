"""Requests to the two sources that need a key: counted by the day, paced, and backed off.

The key only ever travels in a request header. Errors carry the path and the status, never
the headers or the address with its query, so a key can't reach a log or an exported file.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

_LONGEST_WAIT = 60  # seconds; a longer Retry-After means the source is closed until then


class SourceError(RuntimeError):
    """A request that failed and may work another night."""


class Stop(SourceError):
    """Send this source nothing more: our day's quota, their 429, or a rejected key."""


def read_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def write_state(path: Path, state: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("could not save %s: %s", path, exc)


class Api:
    """One keyed source. `state` keeps the day's count between runs (days end at midnight UTC)."""

    def __init__(self, *, name: str, base: str, headers: dict[str, str], daily_cap: int,
                 state: dict[str, Any], client: httpx.Client, gap: float = 1.1,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.name, self.base, self.cap, self.gap = name, base, daily_cap, gap
        self._headers, self._client, self._state = headers, client, state
        self._now, self._clock, self._sleep = now, clock, sleep
        self._last: float | None = None

    @property
    def used(self) -> int:
        usage = self._state.get("usage") or {}
        return int(usage.get("count", 0)) if usage.get("day") == self._day() else 0

    def _day(self) -> str:
        return self._now().astimezone(UTC).date().isoformat()

    def _spend(self) -> None:
        until = self._state.get("closed_until")
        if until and self._now() < datetime.fromisoformat(until):
            raise Stop(f"{self.name}: closed until {until}")
        if self.used >= self.cap:
            raise Stop(f"{self.name}: today's {self.cap} requests are used")
        self._state["usage"] = {"day": self._day(), "count": self.used + 1}
        if self._last is not None:
            left = self.gap - (self._clock() - self._last)
            if left > 0:
                self._sleep(left)
        self._last = self._clock()

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """The JSON reply. One more try for a dropped connection, a 5xx or a short 429."""
        for attempt in (1, 2):
            self._spend()
            try:
                res = self._client.get(self.base + path, params=params, headers=self._headers)
            except httpx.HTTPError as exc:
                if attempt == 1:
                    continue
                raise SourceError(f"{self.name}: {path}: {type(exc).__name__}") from None
            if res.status_code == 429:
                wait = _retry_after(res)
                if attempt == 1 and wait <= _LONGEST_WAIT:
                    self._sleep(wait)
                    continue
                self._state["closed_until"] = (self._now() + timedelta(seconds=wait)).isoformat()
                raise Stop(f"{self.name}: asked us to wait {wait:.0f} s")
            if res.status_code in (401, 402, 403):
                raise Stop(f"{self.name}: {path} refused with {res.status_code}")
            if res.status_code >= 500 and attempt == 1:
                continue
            if res.status_code != 200:
                raise SourceError(f"{self.name}: {path} gave {res.status_code}")
            try:
                return res.json()
            except ValueError:
                raise SourceError(f"{self.name}: {path} did not send data") from None
        raise SourceError(f"{self.name}: {path} failed")


def _retry_after(res: httpx.Response) -> float:
    try:
        return max(1.0, float(res.headers.get("retry-after", "")))
    except ValueError:
        return 3600.0
