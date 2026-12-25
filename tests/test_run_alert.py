"""Tests for the missed-run alert. ntfy is faked: nothing here touches the network."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import venv
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import yaml

from harvester import __main__ as cli
from harvester import run_alert
from harvester.settings import load_config
from harvester.store.db import Database

REPO = Path(__file__).resolve().parent.parent
TOPIC = "not-a-real-topic-7f3a"
LA = ZoneInfo("America/Los_Angeles")


def _at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=LA)


class FakeNtfy:
    """Holds messages the way ntfy does: by sequence id, replaced or removed by id."""

    def __init__(self) -> None:
        self.held: dict[str, dict] = {}
        self.gone: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        self.fail = None  # request -> a response, an exception to raise, or None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        prefix, _, tail = request.url.path.lstrip("/").partition("/")
        assert prefix == TOPIC
        self.calls.append((request.method, tail))
        if self.fail:
            broken = self.fail(request)
            if broken is not None:
                return broken
        if request.method == "POST":
            self.held[tail] = {
                "sequence_id": tail,
                "time": int(request.headers["Delay"]),
                "title": request.headers["Title"],
                "priority": request.headers["Priority"],
                "message": request.content.decode(),
            }
            return httpx.Response(200, json={})
        if request.method == "DELETE":
            self.held.pop(tail, None)  # 200 even for an id that never existed
            self.gone.append({"event": "message_delete", "sequence_id": tail, "time": 4_000_000_000})
            return httpx.Response(200, json={})
        assert tail == "json"
        assert dict(request.url.params) == {"poll": "1", "since": "all", "scheduled": "1"}
        rows = [{"event": "message", **m} for m in self.held.values()] + self.gone
        return httpx.Response(200, text="".join(json.dumps(r) + "\n" for r in rows))


@pytest.fixture
def ntfy(monkeypatch):
    fake = FakeNtfy()
    monkeypatch.setattr(run_alert, "_TRANSPORT", httpx.MockTransport(fake))
    fake.waits = []
    monkeypatch.setattr(run_alert, "_sleep", fake.waits.append)
    monkeypatch.setattr(run_alert, "_ran_today", lambda profile: True)
    monkeypatch.setenv("NTFY_TOPIC", TOPIC)
    monkeypatch.setenv("SH_RUN_ALERT_AT", "07:15")
    monkeypatch.setenv("SH_START_ALERT_AT", "06:12")
    return fake


def _run(action: str, now: datetime | None = None) -> int:
    return run_alert.run(action, "unused.yaml", now=now)


def _held_at(ntfy: FakeNtfy) -> dict[str, datetime]:
    return {k: datetime.fromtimestamp(m["time"], LA) for k, m in ntfy.held.items()}


# ── finished ────────────────────────────────────────────────────────────────


def test_finished_holds_the_next_two_mornings_before_it_cancels_today(ntfy):
    assert _run("finished", _at(2026, 12, 28, 6, 30)) == 0

    assert ntfy.calls == [
        ("POST", "run-started-20261229"),
        ("POST", "run-started-20261230"),
        ("POST", "run-finished-20261229"),
        ("POST", "run-finished-20261230"),
        ("DELETE", "run-finished-20261228"),
        ("GET", "json"),
    ]
    assert _held_at(ntfy) == {
        "run-started-20261229": _at(2026, 12, 29, 6, 12),
        "run-started-20261230": _at(2026, 12, 30, 6, 12),
        "run-finished-20261229": _at(2026, 12, 29, 7, 15),
        "run-finished-20261230": _at(2026, 12, 30, 7, 15),
    }
    assert ntfy.waits == [3]


def test_the_two_alerts_say_what_happened(ntfy):
    _run("finished", _at(2026, 12, 28, 6, 30))

    start, finish = ntfy.held["run-started-20261229"], ntfy.held["run-finished-20261229"]
    assert (start["priority"], finish["priority"]) == ("urgent", "default")
    assert start["message"] == (
        "The morning run hasn't started. Turn the PC on and sign in before 6:29 to save today's pilot day."
    )
    assert finish["message"] == (
        "The morning run hasn't finished. The site may still show yesterday's news. "
        "Check that the PC is on and signed in."
    )


def test_running_finished_twice_changes_nothing(ntfy):
    _run("finished", _at(2026, 12, 28, 6, 30))
    first = dict(ntfy.held)
    _run("finished", _at(2026, 12, 28, 6, 31))

    assert ntfy.held == first


def test_times_are_local_on_their_own_date_across_a_clock_change(ntfy):
    _run("finished", _at(2026, 10, 31, 6, 30))  # clocks go back on Nov 1

    assert ntfy.held["run-finished-20261101"]["time"] == datetime(2026, 11, 1, 15, 15, tzinfo=UTC).timestamp()
    assert ntfy.held["run-finished-20261102"]["time"] == datetime(2026, 11, 2, 15, 15, tzinfo=UTC).timestamp()


def test_without_a_time_zone_the_pc_clock_is_used(ntfy):
    _run("finished", datetime(2026, 12, 28, 6, 30))

    assert ntfy.held["run-finished-20261229"]["time"] == datetime(2026, 12, 29, 7, 15).timestamp()


def test_dates_cross_a_year_end(ntfy):
    _run("finished", _at(2026, 12, 31, 6, 30))

    assert sorted(ntfy.held) == [
        "run-finished-20270101", "run-finished-20270102",
        "run-started-20270101", "run-started-20270102",
    ]


@pytest.mark.parametrize("now", [_at(2026, 12, 28, 9, 0), _at(2026, 12, 28, 20, 0)])
def test_a_late_or_evening_run_keeps_tomorrows_alert(ntfy, now):
    ntfy.held["run-finished-20261229"] = {"sequence_id": "run-finished-20261229", "time": 1}

    _run("finished", now)

    assert ("DELETE", "run-finished-20261229") not in ntfy.calls
    assert _held_at(ntfy)["run-finished-20261229"] == _at(2026, 12, 29, 7, 15)


def test_a_run_after_midnight_leaves_this_morning_armed(ntfy):
    _run("finished", _at(2026, 12, 28, 0, 30))

    assert [c for c in ntfy.calls if c[0] == "DELETE"] == []
    assert sorted(ntfy.held) == [
        "run-finished-20261228", "run-finished-20261229",
        "run-started-20261228", "run-started-20261229",
    ]


def test_an_alert_that_was_already_sent_is_not_a_problem(ntfy):
    ntfy.gone.append({"event": "message", "sequence_id": "run-finished-20261228", "time": 1})

    _run("finished", _at(2026, 12, 28, 9, 0))

    assert ntfy.waits == [3]
    assert [c for c in ntfy.calls if c[0] == "DELETE"] == []  # it stays on the phone


def test_only_the_alerts_that_have_a_time_are_held(ntfy, monkeypatch):
    monkeypatch.delenv("SH_START_ALERT_AT")

    _run("finished", _at(2026, 12, 28, 6, 30))

    assert sorted(ntfy.held) == ["run-finished-20261229", "run-finished-20261230"]
    assert ("DELETE", "run-started-20261228") in ntfy.calls


def test_a_mistyped_time_is_said_and_todays_alerts_stay(ntfy, monkeypatch, capsys):
    monkeypatch.setenv("SH_RUN_ALERT_AT", "7.15")

    assert _run("finished", _at(2026, 12, 28, 6, 30)) == 0

    assert "SH_RUN_ALERT_AT must be HH:MM" in capsys.readouterr().out
    assert [c for c in ntfy.calls if c[0] == "DELETE"] == []


def test_a_list_that_is_a_moment_behind_is_not_a_problem(ntfy, monkeypatch, capsys):
    """ntfy can take about a second to list a change, so the list is read after a short pause."""
    shown: dict[str, dict] = {}

    def behind(request):
        if request.method != "GET":
            return None
        rows = [{"event": "message", **m} for m in shown.values()]
        return httpx.Response(200, text="".join(json.dumps(r) + "\n" for r in rows))

    def wait(seconds):
        ntfy.waits.append(seconds)
        shown.update(ntfy.held)

    ntfy.fail = behind
    monkeypatch.setattr(run_alert, "_sleep", wait)

    assert _run("finished", _at(2026, 12, 28, 6, 30)) == 0

    assert ntfy.waits == [3]
    assert "Not right yet" not in capsys.readouterr().out


def test_finished_waits_and_tries_again_when_the_held_list_is_wrong(ntfy, capsys):
    reads = []

    def lost_once(request):
        if request.method == "GET" and not reads:
            reads.append(1)
            return httpx.Response(200, text="")
        return None

    ntfy.fail = lost_once

    assert _run("finished", _at(2026, 12, 28, 6, 30)) == 0

    assert ntfy.waits == [3, 12, 3]
    assert [c[0] for c in ntfy.calls].count("GET") == 2
    assert "failed" not in capsys.readouterr().out.lower()


def test_a_cancel_that_did_not_take_is_tried_again(ntfy, capsys):
    ntfy.held["run-finished-20261228"] = {
        "sequence_id": "run-finished-20261228", "time": int(_at(2026, 12, 28, 7, 15).timestamp()),
    }
    ntfy.fail = lambda r: httpx.Response(200, json={}) if r.method == "DELETE" else None

    assert _run("finished", _at(2026, 12, 28, 6, 30)) == 0

    assert ntfy.waits == [3, 12, 3]
    assert "still held: run-finished-20261228" in capsys.readouterr().out


def _down(request):
    raise httpx.ConnectError(f"cannot reach {request.url}", request=request)


def _refusing(request):
    return httpx.Response(429, text=f"slow down, {request.url}")


@pytest.mark.parametrize("fail,why", [(_down, "ConnectError"), (_refusing, "HTTP 429")])
def test_ntfy_failing_keeps_todays_alerts_and_never_shows_the_topic(ntfy, capsys, caplog, fail, why):
    caplog.set_level(logging.DEBUG)
    logging.getLogger("httpx").setLevel(logging.NOTSET)  # as before any setup_logging
    ntfy.fail = fail

    assert _run("finished", _at(2026, 12, 28, 6, 30)) == 0

    out = capsys.readouterr()
    assert why in out.out
    assert ntfy.waits == [12]
    assert [c for c in ntfy.calls if c[0] == "DELETE"] == []
    assert TOPIC not in out.out + out.err + caplog.text


def test_the_topic_stays_out_of_a_successful_runs_log(ntfy, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    logging.getLogger("httpx").setLevel(logging.NOTSET)

    for action in ("finished", "started", "off", "test"):
        _run(action, _at(2026, 12, 28, 6, 30))

    out = capsys.readouterr()
    assert TOPIC not in out.out + out.err + caplog.text


def test_the_budgets():
    assert run_alert._BUDGET == {"started": 5, "finished": 30, "off": 30, "test": 30}


@pytest.mark.parametrize("action,code", [("started", 0), ("finished", 0), ("off", 1), ("test", 1)])
def test_a_slow_ntfy_is_given_up_on(ntfy, monkeypatch, capsys, action, code):
    release = threading.Event()

    def stuck(request):
        release.wait(20)
        return None

    ntfy.fail = stuck
    monkeypatch.setitem(run_alert._BUDGET, action, 0.2)
    threads = set(threading.enumerate())
    began = time.monotonic()
    try:
        assert _run(action, _at(2026, 12, 28, 6, 0)) == code
        assert time.monotonic() - began < 5
    finally:
        release.set()
        for abandoned in set(threading.enumerate()) - threads:
            abandoned.join(10)  # or it prints into a later test
    assert "gave up" in capsys.readouterr().out


def test_finished_does_nothing_without_a_productive_run(monkeypatch, tmp_path, capsys):
    ntfy = FakeNtfy()
    monkeypatch.setattr(run_alert, "_TRANSPORT", httpx.MockTransport(ntfy))
    monkeypatch.setenv("NTFY_TOPIC", TOPIC)
    monkeypatch.setenv("SH_RUN_ALERT_AT", "07:15")
    monkeypatch.delenv("SH_START_ALERT_AT", raising=False)
    data = yaml.safe_load((REPO / "configs/profiles/daily-briefing.yaml").read_text(encoding="utf-8"))
    data["output"]["root"] = (tmp_path / "out").as_posix()
    profile = tmp_path / "p.yaml"
    profile.write_text(yaml.safe_dump(data), encoding="utf-8")
    name = load_config(profile).profile

    assert run_alert.run("finished", str(profile)) == 0  # no database yet
    db = Database(tmp_path / "out" / f"{name}.db")
    db.init_schema()
    now = datetime.now(UTC).isoformat()
    counts = {
        "fetched": 9, "new": 9, "enriched": 0, "failed": 9,
        "failed_extract": 0, "failed_llm": 9, "noise_prefiltered": 0,
    }
    db.record_run("r1", name, now, now, counts)
    assert run_alert.run("finished", str(profile)) == 0  # nothing was enriched
    assert ntfy.calls == []
    assert "No productive run" in capsys.readouterr().out

    db.record_run("r2", name, now, now, {**counts, "enriched": 9, "failed": 0})
    assert run_alert.run("finished", str(profile)) == 0
    assert [c[0] for c in ntfy.calls].count("POST") == 2


# ── started ─────────────────────────────────────────────────────────────────


def test_started_cancels_only_todays_start_alert(ntfy):
    assert _run("started", _at(2026, 12, 28, 6, 0)) == 0

    assert ntfy.calls == [("DELETE", "run-started-20261228")]


def test_started_cancels_after_its_setting_is_removed(ntfy, monkeypatch):
    monkeypatch.delenv("SH_START_ALERT_AT")

    _run("started", _at(2026, 12, 28, 6, 0))

    assert ntfy.calls == [("DELETE", "run-started-20261228")]


def test_a_late_start_leaves_the_alert_that_was_already_sent(ntfy):
    _run("started", _at(2026, 12, 28, 6, 40))

    assert ntfy.calls == []


def test_started_after_midnight_leaves_this_mornings_alert(ntfy):
    _run("started", _at(2026, 12, 28, 0, 30))

    assert ntfy.calls == []


# ── off and test ────────────────────────────────────────────────────────────


def test_off_cancels_everything_held_even_with_no_times_set(ntfy, monkeypatch):
    now = _at(2026, 12, 28, 6, 30)
    _run("test", now)
    _run("finished", _at(2026, 12, 27, 6, 30))  # holds the 28th and 29th
    _run("finished", now)  # holds the 29th and 30th
    monkeypatch.delenv("SH_RUN_ALERT_AT")
    monkeypatch.delenv("SH_START_ALERT_AT")

    assert _run("off", now) == 0

    assert ntfy.held == {}


def test_off_says_so_when_something_is_still_held(ntfy, capsys):
    now = _at(2026, 12, 28, 6, 30)
    _run("finished", now)
    ntfy.fail = lambda r: httpx.Response(200, json={}) if r.method == "DELETE" else None

    assert _run("off", now) == 1

    assert "still held" in capsys.readouterr().out


def test_test_sends_a_message_two_minutes_ahead(ntfy, monkeypatch):
    monkeypatch.delenv("SH_RUN_ALERT_AT")
    monkeypatch.delenv("SH_START_ALERT_AT")
    now = _at(2026, 12, 28, 14, 0)

    assert _run("test", now) == 0

    assert _held_at(ntfy) == {"run-alert-test": now + timedelta(minutes=2)}
    assert ("GET", "json") in ntfy.calls


def test_test_fails_when_ntfy_does(ntfy):
    ntfy.fail = _down

    assert _run("test", _at(2026, 12, 28, 14, 0)) == 1


# ── off by default ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("action", ["started", "finished", "off", "test"])
def test_no_topic_means_no_calls(ntfy, monkeypatch, action):
    monkeypatch.setenv("NTFY_TOPIC", "")

    _run(action, _at(2026, 12, 28, 6, 30))

    assert ntfy.calls == []


@pytest.mark.parametrize("value", [None, ""])
@pytest.mark.parametrize("action", ["started", "finished"])
def test_no_times_means_no_calls(ntfy, monkeypatch, action, value):
    for name in ("SH_RUN_ALERT_AT", "SH_START_ALERT_AT"):
        if value is None:
            monkeypatch.delenv(name)
        else:
            monkeypatch.setenv(name, value)

    assert _run(action, _at(2026, 12, 28, 6, 30)) == 0

    assert ntfy.calls == []


def test_the_command_is_wired(ntfy, monkeypatch):
    monkeypatch.setattr(cli, "_load_dotenv", lambda: None)
    monkeypatch.delenv("SH_START_ALERT_AT")
    monkeypatch.setattr(sys, "argv", ["harvester", "run-alert", "started"])

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 0
    assert ntfy.calls == [("DELETE", f"run-started-{date.today():%Y%m%d}")]


# ── scripts/publish.cmd, run by cmd.exe with a stand-in for harvester ───────

_STAND_IN = """\
import os, shutil, sys
args = [a for a in sys.argv[1:]]
if args[:1] == ["--profile"]:
    args = args[2:]
with open("calls.txt", "a", encoding="utf-8") as f:
    f.write(" ".join(args[:2] if args[0] == "run-alert" else args[:1]) + "\\n")
print("stand-in", args[0])
if args[0] == "update-code" and os.path.exists("new-publish.cmd"):
    shutil.move("new-publish.cmd", "scripts/publish.cmd")
    sys.exit(10)
sys.exit(int(os.environ.get("RC_" + args[0].replace("-", "_").upper(), "0")))
"""


@pytest.fixture
def publish(tmp_path):
    """A copy of publish.cmd in a folder where `python -m harvester` only writes its name down."""
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO / "scripts/publish.cmd", tmp_path / "scripts/publish.cmd")
    venv.EnvBuilder(with_pip=False).create(tmp_path / ".venv")
    (tmp_path / "harvester").mkdir()
    (tmp_path / "harvester/__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "harvester/__main__.py").write_text(_STAND_IN, encoding="utf-8")

    def run(**codes: str) -> tuple[int, list[str]]:
        env = {k: v for k, v in os.environ.items() if k not in ("HARVESTER_FORCE", "SH_RELAUNCHED")}
        env |= {"LOCALAPPDATA": str(tmp_path), **codes}
        done = subprocess.run(
            ["cmd", "/c", str(tmp_path / "scripts/publish.cmd")],
            cwd=tmp_path, env=env, capture_output=True, timeout=60,
        )
        return done.returncode, (tmp_path / "calls.txt").read_text(encoding="utf-8").splitlines()

    run.folder = tmp_path
    return run


windows = pytest.mark.skipif(sys.platform != "win32", reason="publish.cmd needs cmd.exe")

_WHOLE_RUN = [
    "update-code", "run-alert started", "pull-taps", "briefing-exists", "export", "publish-data",
    "private-deploy", "run-alert finished", "agent-briefing", "backup",
]


@windows
def test_publish_calls_both_in_their_places_each_with_its_own_log(publish):
    code, calls = publish()

    assert (code, calls) == (0, _WHOLE_RUN)
    logs = publish.folder / "logs"
    for step in ("started", "finished"):
        [log] = logs.glob(f"run-alert-{step}-*.log")
        assert "stand-in run-alert" in log.read_text(encoding="utf-8")


@windows
@pytest.mark.parametrize("upload", ["1", "-1073741819"])
def test_publish_skips_finished_when_the_upload_failed(publish, upload):
    code, calls = publish(RC_PRIVATE_DEPLOY=upload)

    assert code == 0
    assert calls == [c for c in _WHOLE_RUN if c != "run-alert finished"]


@windows
def test_publish_carries_on_when_the_alert_commands_fail(publish):
    assert publish(RC_RUN_ALERT="1") == (0, _WHOLE_RUN)


@windows
def test_publish_still_reports_a_failed_push(publish):
    assert publish(RC_PUBLISH_DATA="1") == (1, _WHOLE_RUN)


@windows
def test_publish_restarts_as_the_new_file_when_it_changed(publish):
    old = (publish.folder / "scripts/publish.cmd").read_bytes()
    (publish.folder / "new-publish.cmd").write_bytes(old + b"REM a newer copy\r\n")

    code, calls = publish()

    assert (code, calls) == (0, ["update-code", *_WHOLE_RUN])
