"""The missed-run alert: ntfy holds a phone alert for the coming mornings, and a good run cancels it.

Every other alert is sent by the PC, so a PC that is off says nothing. These are written in
advance (docs/operations.md).

The topic is a secret and httpx puts the whole address in its error messages: never print an
exception's text, only its kind.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import NamedTuple

import httpx


class _Alert(NamedTuple):
    name: str
    setting: str
    title: str
    priority: str
    message: str


_START = _Alert(
    "run-started", "SH_START_ALERT_AT", "Morning run not started", "urgent",
    "The morning run hasn't started. Turn the PC on and sign in before 6:29 to save today's pilot day.",
)
_FINISH = _Alert(
    "run-finished", "SH_RUN_ALERT_AT", "Morning run not finished", "default",
    "The morning run hasn't finished. The site may still show yesterday's news. "
    "Check that the PC is on and signed in.",
)
_ALERTS = (_START, _FINISH)
_TEST = _Alert(
    "run-alert-test", "", "Missed-run alert test", "default",
    "This is a test of the morning-run alert. Nothing is wrong.",
)

_NTFY = "https://ntfy.sh"
# Seconds each command may take in all, so a slow or dead ntfy can't hold up the run.
_BUDGET = {"started": 5, "finished": 30, "off": 30, "test": 30}
_REQUEST_TIMEOUT = 5.0
# ntfy can be a second or so behind on a change: pause before reading the list back, and
# before a second try wait the 12 seconds that was always enough.
_SETTLE = 3
_RETRY_WAIT = 12
# A run this long before an alert's time is that morning's run. An earlier one, say just after
# midnight, leaves that morning's alert held.
_EARLY = timedelta(hours=3)

_TRANSPORT: httpx.BaseTransport | None = None  # tests put a fake ntfy here
_sleep = clock.sleep


def run(action: str, profile: str, now: datetime | None = None) -> int:
    """Run one `run-alert` command. `started` and `finished` always return 0: they are part of
    the daily run and must not fail it. `off` and `test` return 1 if they didn't work."""
    manual = action in ("off", "test")
    topic = os.environ.get("NTFY_TOPIC", "")
    if not topic:
        print("Missed-run alert is off: NTFY_TOPIC is not set.")
        return int(manual)
    if not manual and not any(os.environ.get(a.setting, "").strip() for a in _ALERTS):
        print("Missed-run alert is off: SH_RUN_ALERT_AT and SH_START_ALERT_AT are not set.")
        return 0
    for noisy in ("httpx", "httpcore"):  # their request logs hold the address
        logging.getLogger(noisy).setLevel(logging.WARNING)
    work = {"started": _started, "finished": _finished, "off": _off, "test": _test}[action]
    moment = now or datetime.now()
    done: list[bool] = []

    def guarded() -> None:
        try:
            done.append(work(topic, profile, moment))
        except Exception as exc:  # nothing here may stop the run
            print(f"Missed-run alert {action} failed: {_why(exc)}")

    # A thread, because a request timeout covers neither the name lookup nor a slow trickle.
    worker = threading.Thread(target=guarded, daemon=True)
    worker.start()
    worker.join(_BUDGET[action])
    if worker.is_alive():
        print(f"Missed-run alert {action} gave up after {_BUDGET[action]} seconds.")
    return int(manual and done != [True])


def _started(topic: str, profile: str, now: datetime) -> bool:
    # Cancels even with the setting removed, so turning it off leaves nothing behind.
    at = _clock(os.environ.get(_START.setting, "").strip())
    if at and not _answers(now, at):
        print("Too early to be this morning's run: today's 'not started' alert stays.")
        return True
    if at and _sent(now, at):
        print("Today's 'not started' alert was already sent: it stays on the phone.")
        return True
    held_id = _held_id(_START, now.date())
    with _client(topic) as ntfy:
        ntfy.delete(held_id).raise_for_status()
    print(f"Cancelled, if held: {held_id}")
    return True


def _finished(topic: str, profile: str, now: datetime) -> bool:
    if not _ran_today(profile):
        print("No productive run finished today: the held alerts stay.")
        return True
    today = now.date()
    holds: dict[str, tuple[_Alert, datetime]] = {}
    cancels: list[str] = []
    mistyped = False
    for alert in _ALERTS:
        raw = os.environ.get(alert.setting, "").strip()
        at = _clock(raw)
        if raw and at is None:
            print(f"{alert.setting} must be HH:MM, so no '{alert.title}' alert is held.")
            mistyped = True
        answered = at is None or _answers(now, at)
        if answered and not (at and _sent(now, at)):
            cancels.append(_held_id(alert, today))
        if at:
            first = today + timedelta(days=1) if answered else today
            for day in (first, first + timedelta(days=1)):
                holds[_held_id(alert, day)] = (alert, datetime.combine(day, at, now.tzinfo))
    # With a mistyped time the coming mornings aren't all covered: let today's alerts go off.
    return _apply(topic, holds, [] if mistyped else cancels, now)


def _off(topic: str, profile: str, now: datetime) -> bool:
    # Nothing is ever held further ahead than the day after tomorrow.
    ids = [_held_id(a, now.date() + timedelta(days=d)) for a in _ALERTS for d in range(3)]
    return _apply(topic, {}, [*ids, _TEST.name], now)


def _test(topic: str, profile: str, now: datetime) -> bool:
    return _apply(topic, {_TEST.name: (_TEST, now + timedelta(minutes=2))}, [], now)


def _apply(topic: str, holds: dict[str, tuple[_Alert, datetime]], cancels: list[str], now: datetime) -> bool:
    """Hold, then cancel, then read ntfy's list back; all of it once more if anything is off.
    Holding comes first, so a connection lost halfway ends in a false alarm, never in silence."""
    problem = ""
    with _client(topic) as ntfy:
        for attempt in (1, 2):
            try:
                for held_id, (alert, at) in holds.items():
                    ntfy.post(
                        held_id,
                        content=alert.message.encode("utf-8"),
                        headers={"Title": alert.title, "Priority": alert.priority, "Delay": str(int(at.timestamp()))},
                    ).raise_for_status()
                for held_id in cancels:  # only reached if every alert above was accepted
                    ntfy.delete(held_id).raise_for_status()
                _sleep(_SETTLE)
                problem = _check(ntfy, holds, cancels, now)
            except Exception as exc:
                problem = _why(exc)
            if not problem:
                for held_id, (_, at) in holds.items():
                    print(f"Held: {held_id}, to be sent {at:%a %d %b %H:%M}")
                if cancels:
                    print(f"Cancelled, if held: {', '.join(cancels)}")
                return True
            if attempt == 1:
                print(f"Not right yet ({problem}); trying again in {_RETRY_WAIT} seconds.")
                _sleep(_RETRY_WAIT)
    print(f"Missed-run alert failed: {problem}")
    return False


def _check(ntfy: httpx.Client, holds: dict[str, tuple[_Alert, datetime]], cancels: list[str], now: datetime) -> str:
    """What ntfy's list of held messages gets wrong, or "". A cancel returns 200 even when it
    did nothing, so only the list says what is held."""
    reply = ntfy.get("json", params={"poll": 1, "since": "all", "scheduled": 1}).raise_for_status()
    rows = [json.loads(line) for line in reply.text.splitlines() if line.strip()]
    held = {
        (row.get("sequence_id"), row["time"])
        for row in rows
        if row.get("event") == "message" and row["time"] > now.timestamp()
    }
    missing = [i for i, (_, at) in holds.items() if (i, int(at.timestamp())) not in held]
    extra = [i for i in cancels if any(i == other for other, _ in held)]
    found = (("not held", missing), ("still held", extra))
    return "; ".join(f"{label}: {', '.join(ids)}" for label, ids in found if ids)


def _ran_today(profile: str) -> bool:
    """The same check as `briefing-exists`."""
    from harvester.settings import load_config
    from harvester.store.db import Database

    cfg = load_config(profile)
    db_file = Path(cfg.output.root) / f"{cfg.profile}.db"
    return db_file.exists() and Database.from_config(cfg).has_briefing_today(cfg.profile)


def _client(topic: str) -> httpx.Client:
    return httpx.Client(base_url=f"{_NTFY}/{topic}/", timeout=_REQUEST_TIMEOUT, transport=_TRANSPORT)


def _clock(raw: str) -> time | None:
    try:
        return datetime.strptime(raw, "%H:%M").time()
    except ValueError:
        return None


def _answers(now: datetime, at: time) -> bool:
    """Whether a run at `now` is the one that today's alert at `at` waits for."""
    return now >= datetime.combine(now.date(), at, now.tzinfo) - _EARLY


def _sent(now: datetime, at: time) -> bool:
    """Whether today's alert at `at` is already out. Cancelling it then can only wipe it off the
    phone, perhaps before it was seen."""
    return now >= datetime.combine(now.date(), at, now.tzinfo)


def _held_id(alert: _Alert, day: date) -> str:
    return f"{alert.name}-{day:%Y%m%d}"


def _why(exc: Exception) -> str:
    """What went wrong, without the exception's text: that can hold the address."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__
