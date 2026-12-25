"""A phone alert when the morning run doesn't start or doesn't finish.

ntfy can hold a message and send it later. Each good run leaves alerts with ntfy for the
next two mornings, and the next good run cancels them. So the alert comes from ntfy, and a
PC that is off, asleep or broken still causes one.

Every alert has a fixed name with its date in it (``sh-run-2026-12-28``). Sending the same
name again replaces the held message, so a rerun leaves the same alerts.

The topic is a secret and httpx puts the full address in its error messages, so nothing here
prints an exception's text. ``notify()`` can't be used: it can't hold or cancel a message.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as clock

import httpx

_NTFY_BASE = "https://ntfy.sh"
_REQUEST_SECS = 5.0

# Limits on the whole command. The run promises 5 and 30 seconds; the rest is for Python to start.
_LIMITS = {"started": 4.0, "finished": 28.0, "off": 60.0, "test": 60.0}

# ntfy.sh saves messages in batches. One sent under about a second ago can't be seen or cancelled.
_SAVE_SECS = 2.0
_RETRY_SECS = 12.0

_MORNINGS = 2  # ntfy holds a message for at most 3 days
_TEST_SECS = 120

# The not-started alert is only for the pilot week.
_PILOT_FIRST, _PILOT_LAST = date(2026, 12, 28), date(2027, 1, 3)

_SETTINGS = {"run": "SH_RUN_ALERT_AT", "start": "SH_START_ALERT_AT"}
_DAILY = ("sh-run-", "sh-start-")
_TEST = "sh-test"


@dataclass(frozen=True)
class Alert:
    name: str
    at: int  # Unix time
    title: str
    message: str
    priority: str


class _Ntfy:
    def __init__(self, topic: str) -> None:
        self._url = f"{_NTFY_BASE}/{topic}"

    def _send(self, what: str, method: str, path: str, **kwargs: object) -> httpx.Response | None:
        try:
            resp = httpx.request(method, self._url + path, timeout=_REQUEST_SECS, **kwargs)  # type: ignore[arg-type]
        except Exception as exc:  # its text holds the topic: print the kind of error only
            print(f"Could not {what}: {type(exc).__name__}")
            return None
        if not resp.is_success:
            print(f"Could not {what}: ntfy answered {resp.status_code}")
            return None
        return resp

    def hold(self, alert: Alert) -> None:
        self._send(f"set {alert.name}", "POST", f"/{alert.name}", content=alert.message.encode(), headers={
            "Title": alert.title, "Priority": alert.priority, "Tags": "warning", "At": str(alert.at),
        })

    def cancel(self, name: str) -> bool:
        return self._send(f"cancel {name}", "DELETE", f"/{name}") is not None

    def held(self, prefixes: tuple[str, ...]) -> list[tuple[str, int]] | None:
        """The name and time of each alert ntfy still holds. None if the list can't be read."""
        now = int(time.time())
        resp = self._send("read the held alerts", "GET", "/json", params={"poll": 1, "sched": 1, "since": now})
        if resp is None:
            return None
        try:
            rows = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
            return sorted(
                (row["sequence_id"], row["time"]) for row in rows
                if row["event"] == "message" and row["time"] > now
                and row.get("sequence_id", "").startswith(prefixes)
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            print("Could not read the held alerts: unexpected answer")
            return None


def _alert_time(kind: str) -> clock | None:
    value = os.environ.get(_SETTINGS[kind], "").strip()
    if not value:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        print(f"{_SETTINGS[kind]} is not a time like 07:15, so this alert is off")
        return None


def _applies(kind: str, day: date) -> bool:
    return kind == "run" or _PILOT_FIRST <= day <= _PILOT_LAST


def _daily_alert(kind: str, day: date, at: clock) -> Alert:
    # A date and time with no zone is read as this PC's time, by the clock rules of that day.
    when = int(datetime.combine(day, at).timestamp())
    shown = f"{at:%H:%M} on {day.isoformat()}"
    if kind == "start":
        return Alert(f"sh-start-{day}", when, "Morning run not started",
                     f"The run had not started by {shown}. Check that the PC is on.", "urgent")
    return Alert(f"sh-run-{day}", when, "Morning run not finished",
                 f"No finished run by {shown}. Check the PC and its logs.", "high")


def _settle(ntfy: _Ntfy, wanted: list[Alert], cancel: list[str], prefixes: tuple[str, ...]) -> bool:
    """Make ntfy hold exactly `wanted`. Read the list back, and repeat once what didn't work."""
    # Set before cancelling: if this stops halfway, the worst case is one alert too many.
    for alert in wanted:
        ntfy.hold(alert)
    for name in cancel:
        ntfy.cancel(name)
    time.sleep(_SAVE_SECS)
    target = sorted((a.name, a.at) for a in wanted)
    if ntfy.held(prefixes) == target:
        return True

    print(f"The held alerts are not right yet. Trying once more in {_RETRY_SECS:.0f} seconds.")
    time.sleep(_RETRY_SECS)
    held = ntfy.held(prefixes)
    if held == target:
        return True
    names = {a.name for a in wanted}
    for alert in wanted:
        if held is None or held.count((alert.name, alert.at)) != 1 or [n for n, _ in held].count(alert.name) != 1:
            ntfy.hold(alert)
    for name in cancel if held is None else sorted({n for n, _ in held} - names):
        ntfy.cancel(name)
    time.sleep(_SAVE_SECS)
    return ntfy.held(prefixes) == target


def _started(ntfy: _Ntfy) -> bool:
    today = datetime.now().date()
    if not _applies("start", today):
        print("No not-started alert today.")
        return True
    done = ntfy.cancel(f"sh-start-{today}")
    if done:
        print("Cancelled today's not-started alert.")
    return done


def _finished(ntfy: _Ntfy, finished_today: Callable[[], bool]) -> bool:
    today = datetime.now().date()
    if not finished_today():
        print("No finished run today, so the alerts stay as they are.")
        return False
    wanted: list[Alert] = []
    cancel: list[str] = []
    for kind in _SETTINGS:
        at = _alert_time(kind)
        if at is None:
            continue
        days = [today + timedelta(days=n) for n in range(1, _MORNINGS + 1)]
        wanted += [_daily_alert(kind, day, at) for day in days if _applies(kind, day)]
        if _applies(kind, today):
            cancel.append(f"sh-{kind}-{today}")
    # With both settings empty this only reads the list, and cancels what an earlier run left.
    ok = _settle(ntfy, wanted, cancel, _DAILY)
    names = ", ".join(a.name for a in wanted) or "none"
    print(f"Held alerts: {names}" if ok else f"The held alerts could not be confirmed. Wanted: {names}")
    return ok


def _off(ntfy: _Ntfy) -> bool:
    prefixes = (*_DAILY, _TEST)
    held = ntfy.held(prefixes)
    if held is None:  # cancel by name every alert there could be
        today = datetime.now().date()
        names = [f"{p}{today + timedelta(days=n)}" for p in _DAILY for n in range(_MORNINGS + 1)] + [_TEST]
    else:
        names = sorted({name for name, _ in held})
    ok = _settle(ntfy, [], names, prefixes)
    print("No alerts are held now." if ok else "Some alerts may still be held. Run this again.")
    return ok


def _test(ntfy: _Ntfy) -> bool:
    alert = Alert(_TEST, int(time.time()) + _TEST_SECS, "Test alert",
                  "The missed-run alert can reach this phone.", "high")
    ok = _settle(ntfy, [alert], [], (_TEST,))
    print("ntfy holds the test alert. It should arrive about 2 minutes after you ran this."
          if ok else "The test alert could not be confirmed.")
    return ok


def run(action: str, finished_today: Callable[[], bool]) -> int:
    """Returns the exit code. `started` and `finished` always return 0: they are part of the
    daily run and must never fail or hold it up. `off` and `test` are run by hand."""
    by_hand = action in ("off", "test")
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC is empty, so there are no phone alerts.")
        return int(by_hand)
    ntfy = _Ntfy(topic)
    work: dict[str, Callable[[], bool]] = {
        "started": lambda: _started(ntfy),
        "finished": lambda: _finished(ntfy, finished_today),
        "off": lambda: _off(ntfy),
        "test": lambda: _test(ntfy),
    }
    result: list[bool] = []

    def guarded() -> None:
        try:
            result.append(work[action]())
        except Exception as exc:
            print(f"Run alert problem: {type(exc).__name__}")
            result.append(False)

    # httpx's timeouts don't cover a stuck name lookup. A daemon thread can be left behind.
    thread = threading.Thread(target=guarded, daemon=True)
    thread.start()
    thread.join(_LIMITS[action])
    if not result:
        print(f"Gave up after {_LIMITS[action]:.0f} seconds.")
    return int(by_hand and result != [True])
