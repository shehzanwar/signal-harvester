"""The missed-run phone alert, against a fake ntfy with a fake clock. Nothing real is sent."""
from __future__ import annotations

import json
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from harvester import __main__ as cli
from harvester import run_alert

_TOPIC = "fake-topic"
_BASE = f"https://ntfy.sh/{_TOPIC}"


class FakeNtfy:
    """Holds messages as ntfy does: one is saved a moment after it is sent, and until then it
    can't be listed or cancelled."""

    def __init__(self, now: datetime) -> None:
        self.clock = now.timestamp()
        self.rows: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        self.sent: dict[str, dict] = {}
        self.save_secs = 1.0
        self.lose_first: set[str] = set()  # accepted, but never saved
        self.down = False
        self.status = 200
        self.slept: list[float] = []

    def sleep(self, secs: float) -> None:
        self.slept.append(secs)
        self.clock += secs

    def add(self, name: str, when: datetime) -> None:
        self.rows.append({"name": name, "at": int(when.timestamp()), "saved": 0.0})

    def _drop(self, name: str) -> None:
        self.rows = [r for r in self.rows if r["name"] != name or r["saved"] > self.clock]

    def request(self, method, url, *, timeout, params=None, content=None, headers=None):
        assert url.startswith(_BASE + "/")
        name = url.removeprefix(_BASE + "/")
        self.calls.append((method, name))
        request = httpx.Request(method, url)
        if self.down:
            raise httpx.ConnectError(f"no route to {url}", request=request)
        if self.status != 200:
            return httpx.Response(self.status, request=request, text=f"refused {url}")
        if method == "GET":
            assert name == "json" and params["poll"] == 1 and params["sched"] == 1
            lines = [
                {"id": "x", "event": "message", "topic": _TOPIC, "time": r["at"], "sequence_id": r["name"]}
                for r in self.rows if r["saved"] <= self.clock and r["at"] >= params["since"]
            ]
            lines.append({"id": "y", "event": "message", "topic": _TOPIC, "time": int(self.clock) + 9})
            return httpx.Response(200, request=request, text="\n".join(map(json.dumps, lines)))
        self._drop(name)
        if method == "POST":
            at = int(headers["At"])
            assert self.clock + 10 <= at <= self.clock + 3 * 86400, "ntfy refuses this delay"
            self.sent[name] = {"headers": headers, "body": content.decode()}
            if name in self.lose_first:
                self.lose_first.discard(name)
            else:
                self.rows.append({"name": name, "at": at, "saved": self.clock + self.save_secs})
        return httpx.Response(200, request=request, text="{}")

    @property
    def held(self) -> dict[str, datetime]:
        names = [r["name"] for r in self.rows]
        assert len(names) == len(set(names))
        return {r["name"]: datetime.fromtimestamp(r["at"]) for r in self.rows if r["at"] > self.clock}


@pytest.fixture
def at(monkeypatch):
    """Start a fake ntfy at a local time."""
    monkeypatch.setenv("NTFY_TOPIC", _TOPIC)
    monkeypatch.setenv("SH_RUN_ALERT_AT", "07:15")
    monkeypatch.setenv("SH_START_ALERT_AT", "06:12")

    def start(*when: int) -> FakeNtfy:
        fake = FakeNtfy(datetime(*when))

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(fake.clock, tz)

        monkeypatch.setattr(run_alert, "datetime", Clock)
        monkeypatch.setattr(run_alert, "time", SimpleNamespace(time=lambda: fake.clock, sleep=fake.sleep))
        monkeypatch.setattr(run_alert.httpx, "request", fake.request)
        return fake

    return start


@pytest.fixture
def zone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("Windows can't change the time zone for one test")

    def use(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield use
    monkeypatch.undo()
    time.tzset()


def _run(action: str, done: bool = True) -> int:
    return run_alert.run(action, lambda: done)


# ── finished ─────────────────────────────────────────────────────────────────


def test_finished_sets_two_mornings_then_cancels_today(at):
    ntfy = at(2026, 12, 29, 6, 50)
    ntfy.add("sh-run-2026-12-29", datetime(2026, 12, 29, 7, 15))
    ntfy.add("sh-start-2026-12-29", datetime(2026, 12, 29, 6, 12))
    assert _run("finished") == 0
    assert ntfy.calls == [
        ("POST", "sh-run-2026-12-30"), ("POST", "sh-run-2026-12-31"),
        ("POST", "sh-start-2026-12-30"), ("POST", "sh-start-2026-12-31"),
        ("DELETE", "sh-run-2026-12-29"), ("DELETE", "sh-start-2026-12-29"),
        ("GET", "json"),
    ]
    assert ntfy.held == {
        "sh-run-2026-12-30": datetime(2026, 12, 30, 7, 15), "sh-run-2026-12-31": datetime(2026, 12, 31, 7, 15),
        "sh-start-2026-12-30": datetime(2026, 12, 30, 6, 12), "sh-start-2026-12-31": datetime(2026, 12, 31, 6, 12),
    }
    assert ntfy.sent["sh-start-2026-12-30"]["headers"]["Priority"] == "urgent"
    assert ntfy.sent["sh-run-2026-12-30"]["body"] == (
        "No finished run by 07:15 on 2026-12-30. Check the PC and its logs.")


def test_a_rerun_leaves_the_same_alerts(at):
    ntfy = at(2026, 12, 29, 6, 50)
    _run("finished")
    before = ntfy.held
    ntfy.sleep(3600)
    _run("finished")
    assert ntfy.held == before and 12 not in ntfy.slept


def test_dates_cross_the_year_end(at):
    ntfy = at(2026, 12, 31, 6, 50)
    _run("finished")
    assert {n for n in ntfy.held if "run" in n} == {"sh-run-2027-01-01", "sh-run-2027-01-02"}


@pytest.mark.parametrize("today, starts", [
    ((2026, 12, 26), {"sh-start-2026-12-28"}),
    ((2027, 1, 2), {"sh-start-2027-01-03"}),
    ((2027, 1, 3), set()),
])
def test_the_start_alert_is_for_the_pilot_week_only(at, today, starts):
    ntfy = at(*today, 6, 50)
    _run("finished")
    assert {n for n in ntfy.held if "start" in n} == starts
    assert len([n for n in ntfy.held if "run" in n]) == 2


@pytest.mark.parametrize("today, utc", [
    (date(2027, 3, 13), [datetime(2027, 3, 14, 14, 15), datetime(2027, 3, 15, 14, 15)]),
    (date(2027, 11, 6), [datetime(2027, 11, 7, 15, 15), datetime(2027, 11, 8, 15, 15)]),
])
def test_alerts_keep_local_time_over_a_clock_change(at, zone, today, utc):
    zone("America/Los_Angeles")
    ntfy = at(today.year, today.month, today.day, 6, 50)
    _run("finished")
    assert sorted(r["at"] for r in ntfy.rows) == [int(t.replace(tzinfo=UTC).timestamp()) for t in utc]


def test_a_late_run_clears_todays_alert_and_sets_the_next_two(at):
    ntfy = at(2026, 12, 29, 21, 40)
    ntfy.add("sh-run-2026-12-30", datetime(2026, 12, 30, 7, 15))  # left by yesterday's run
    _run("finished")
    assert ("DELETE", "sh-run-2026-12-29") in ntfy.calls  # already on the phone: this clears it
    assert {n for n in ntfy.held if "run" in n} == {"sh-run-2026-12-30", "sh-run-2026-12-31"}


def test_a_run_that_ends_after_midnight_counts_for_the_new_day(at):
    ntfy = at(2026, 12, 30, 0, 20)
    ntfy.add("sh-run-2026-12-30", datetime(2026, 12, 30, 7, 15))
    _run("finished")
    assert {n for n in ntfy.held if "run" in n} == {"sh-run-2026-12-31", "sh-run-2027-01-01"}


def test_without_a_good_run_today_nothing_changes(at):
    ntfy = at(2026, 12, 29, 6, 50)
    assert _run("finished", done=False) == 0
    assert ntfy.calls == []


@pytest.mark.parametrize("name", ["sh-run-2026-12-31", "sh-start-2026-12-30"])
def test_a_lost_alert_is_sent_again_after_12_seconds(at, name, capsys):
    ntfy = at(2026, 12, 29, 6, 50)
    ntfy.lose_first = {name}
    _run("finished")
    assert name in ntfy.held and 12 in ntfy.slept
    assert ntfy.calls.count(("POST", name)) == 2
    assert len([c for c in ntfy.calls if c[0] == "POST"]) == 5  # only the lost one again
    assert "Held alerts:" in capsys.readouterr().out


def test_an_alert_that_should_be_gone_is_cancelled_on_the_retry(at):
    ntfy = at(2026, 12, 29, 6, 50)
    ntfy.add("sh-run-2026-12-29", datetime(2026, 12, 29, 7, 15))
    ntfy.rows[0]["saved"] = ntfy.clock + 1.5  # sent just now, so the first cancel misses it
    _run("finished")
    assert "sh-run-2026-12-29" not in ntfy.held
    assert ntfy.calls.count(("DELETE", "sh-run-2026-12-29")) == 2


def test_the_retry_happens_only_once(at, capsys):
    ntfy = at(2026, 12, 29, 6, 50)
    ntfy.save_secs = 9999
    assert _run("finished") == 0
    assert ntfy.slept.count(12) == 1 and sum(ntfy.slept) < run_alert._LIMITS["finished"]
    assert "could not be confirmed" in capsys.readouterr().out


def test_a_new_time_replaces_the_old_one(at, monkeypatch):
    ntfy = at(2026, 12, 29, 6, 50)
    _run("finished")
    ntfy.sleep(60)
    monkeypatch.setenv("SH_RUN_ALERT_AT", "8:30")
    _run("finished")
    assert ntfy.held["sh-run-2026-12-30"] == datetime(2026, 12, 30, 8, 30)


@pytest.mark.parametrize("value", ["", "7.15am"])
def test_an_empty_or_wrong_time_means_off(at, monkeypatch, value, capsys):
    ntfy = at(2026, 12, 29, 6, 50)
    ntfy.add("sh-run-2026-12-29", datetime(2026, 12, 29, 7, 15))
    ntfy.add("sh-run-2026-12-30", datetime(2026, 12, 30, 7, 15))
    monkeypatch.setenv("SH_RUN_ALERT_AT", value)
    monkeypatch.setenv("SH_START_ALERT_AT", "")
    _run("finished")
    assert ntfy.held == {} and not ntfy.sent  # what an earlier run left is cancelled
    assert ("SH_RUN_ALERT_AT is not a time" in capsys.readouterr().out) == bool(value)


# ── started, off, test ───────────────────────────────────────────────────────


def test_started_cancels_only_todays_start_alert(at):
    ntfy = at(2026, 12, 29, 6, 1)
    for name in ("sh-start-2026-12-29", "sh-start-2026-12-30", "sh-run-2026-12-29"):
        ntfy.add(name, datetime(2026, 12, 30, 6, 12))
    assert _run("started") == 0
    assert ntfy.calls == [("DELETE", "sh-start-2026-12-29")]
    assert set(ntfy.held) == {"sh-start-2026-12-30", "sh-run-2026-12-29"}


def test_started_does_nothing_outside_the_pilot_week(at):
    ntfy = at(2027, 1, 4, 6, 1)
    assert _run("started") == 0
    assert ntfy.calls == []


def test_off_cancels_every_held_alert_and_nothing_else(at):
    ntfy = at(2026, 12, 29, 9, 0)
    _run("finished")
    ntfy.sleep(60)
    ntfy.add("sh-test", datetime(2026, 12, 29, 12, 0))
    ntfy.add("someone-elses", datetime(2026, 12, 29, 12, 0))
    assert _run("off") == 0
    assert set(ntfy.held) == {"someone-elses"}


def test_off_without_the_list_cancels_by_name(at, monkeypatch):
    ntfy = at(2026, 12, 29, 9, 0)
    _run("finished")
    ntfy.sleep(60)
    real = ntfy.request
    monkeypatch.setattr(run_alert.httpx, "request", lambda method, url, **k: (
        httpx.Response(500, request=httpx.Request(method, url)) if method == "GET" else real(method, url, **k)))
    assert _run("off") == 1  # not confirmed, so it says so
    assert ntfy.held == {}


def test_test_holds_one_alert_for_two_minutes(at):
    ntfy = at(2026, 12, 26, 15, 0)
    ntfy.add("sh-run-2026-12-27", datetime(2026, 12, 27, 7, 15))
    assert _run("test") == 0
    assert ntfy.held["sh-test"] == datetime(2026, 12, 26, 15, 2)
    assert "sh-run-2026-12-27" in ntfy.held


# ── things that go wrong ─────────────────────────────────────────────────────


@pytest.mark.parametrize("action, code", [("started", 0), ("finished", 0), ("off", 1), ("test", 1)])
def test_no_topic_means_no_calls(at, monkeypatch, action, code):
    ntfy = at(2026, 12, 29, 6, 50)
    monkeypatch.setenv("NTFY_TOPIC", "")
    assert _run(action) == code
    assert ntfy.calls == []


@pytest.mark.parametrize("trouble", [{"down": True}, {"status": 429}])
@pytest.mark.parametrize("action, code", [("started", 0), ("finished", 0), ("off", 1), ("test", 1)])
def test_ntfy_trouble_never_fails_the_run_or_shows_the_topic(at, trouble, action, code, capsys, caplog):
    ntfy = at(2026, 12, 29, 6, 50)
    vars(ntfy).update(trouble)
    caplog.set_level("DEBUG")
    assert _run(action) == code
    out = capsys.readouterr()
    assert "Could not" in out.out
    assert _TOPIC not in out.out + out.err + caplog.text


@pytest.mark.parametrize("action", ["started", "finished"])
def test_a_hanging_ntfy_is_given_up_on(at, monkeypatch, action, capsys):
    at(2026, 12, 29, 6, 50)
    assert run_alert._LIMITS["started"] < 5 and run_alert._LIMITS["finished"] < 30
    monkeypatch.setitem(run_alert._LIMITS, action, 0.1)
    monkeypatch.setattr(run_alert.httpx, "request", lambda *a, **k: time.sleep(3))
    began = time.monotonic()
    assert _run(action) == 0
    assert time.monotonic() - began < 2
    assert "Gave up" in capsys.readouterr().out


def test_a_broken_database_or_answer_is_ignored(at, monkeypatch, capsys):
    ntfy = at(2026, 12, 29, 6, 50)
    assert run_alert.run("finished", Mock(side_effect=OSError(_TOPIC))) == 0
    monkeypatch.setattr(run_alert.httpx, "request", lambda method, url, **k: httpx.Response(200, text="[]"))
    assert _run("finished") == 0
    assert ntfy.calls == []
    assert _TOPIC not in capsys.readouterr().out


# ── the command and publish.cmd ──────────────────────────────────────────────


@pytest.mark.parametrize("enriched, expected", [(5, True), (0, False)])
def test_the_command_uses_the_briefing_exists_check(monkeypatch, tmp_path, enriched, expected):
    from harvester.store.db import Database

    cfg = SimpleNamespace(profile="p", output=SimpleNamespace(root=str(tmp_path)))
    db = Database(tmp_path / "p.db")
    db.init_schema()
    now = datetime.now(UTC)
    db.record_run("r", "p", (now - timedelta(minutes=1)).isoformat(), now.isoformat(), {
        "fetched": 9, "new": 9, "enriched": enriched, "failed": 0,
        "failed_extract": 0, "failed_llm": 0, "noise_prefiltered": 0,
    })
    seen = []
    monkeypatch.setattr("harvester.settings.load_config", lambda path: cfg)
    monkeypatch.setattr(Database, "from_config", lambda c: db)
    monkeypatch.setattr(run_alert, "run", lambda action, check: seen.append((action, check())) or 0)
    monkeypatch.setattr(cli, "_load_dotenv", lambda: None)
    monkeypatch.setattr(sys, "argv", ["harvester", "--profile", "x.yaml", "run-alert", "finished"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0 and seen == [("finished", expected)]


def test_publish_script_places_both_calls():
    text = (Path(__file__).parent.parent / "scripts/publish.cmd").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("REM")]

    def find(part: str) -> int:
        found = [i for i, line in enumerate(lines) if part in line]
        assert len(found) == 1, part
        return found[0]

    # After the restart line, so only the new copy of the script runs it.
    assert find("run-alert started") == find("IF ERRORLEVEL 10") + 1 < find(" pull-taps ")
    upload = find(" private-deploy >>")
    assert lines[upload + 1] == "IF ERRORLEVEL 1 ("
    assert lines[upload + 3] == ") ELSE ("
    assert find("run-alert finished") == upload + 4 and lines[upload + 5] == ")"
