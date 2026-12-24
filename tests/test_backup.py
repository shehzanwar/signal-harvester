from __future__ import annotations

import errno
import json
import shutil
import sqlite3
import threading
import zipfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from harvester import backup
from harvester.config import BackupConfig, PreviousConfig, load_profile

_PREFIX = "ShehzNews-backup-"
_DAY = date(2026, 3, 1)
_FAKE = "made-up-token-value-123456"


def _write_database(path: Path, stories: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS articles (id INTEGER PRIMARY KEY, title TEXT)")
        db.execute("DELETE FROM articles")
        db.executemany("INSERT INTO articles (title) VALUES (?)", [(f"story {i}",) for i in range(stories)])


def _put(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    folder = tmp_path / "drive"
    folder.mkdir()
    database = root / "output" / "daily-briefing" / "daily-briefing.db"
    _write_database(database, 100)
    _put(root, ".env", f"NTFY_TOPIC=\nCLOUDFLARE_API_TOKEN={_FAKE}\nCF_PAGES_PROJECT=example-site\n")
    for name in ("configs/library.local.yaml", "docs/prd/plan.md", "docs/research/notes/a.md",
                 "PRODUCT.md", "output/funds/state.json", "output/eval/set/labels.jsonl"):
        _put(root, name, "private")
    _put(root, "output/eval/set/server.log", "log")
    _put(root, "output/daily-briefing/articles/1.json", "{}")
    monkeypatch.setenv(backup.FOLDER_ENV, str(folder))
    alerts = Mock(return_value=True)
    monkeypatch.setattr(backup, "notify", alerts)
    cfg = SimpleNamespace(
        backup=BackupConfig(enabled=True), profile="daily-briefing",
        output=SimpleNamespace(root="output/daily-briefing"), previous=PreviousConfig(),
    )

    def run(day: date = _DAY, **kwargs) -> int:
        return backup.run(cfg, root=root, today=day, **kwargs)

    return SimpleNamespace(cfg=cfg, root=root, folder=folder, database=database, alerts=alerts, run=run)


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def _zip_name(day: date, suffix: str = "") -> str:
    return f"{_PREFIX}{day.isoformat()}{suffix}.zip"


def _manifest(path: Path) -> dict:
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("manifest.json"))


def test_zip_holds_what_the_brief_lists_and_no_env_values(case, capsys):
    assert case.run() == 0
    assert _names(case.folder) == [_zip_name(_DAY)]
    with zipfile.ZipFile(case.folder / _zip_name(_DAY)) as zf:
        assert set(zf.namelist()) == {
            "output/daily-briefing/daily-briefing.db", "configs/library.local.yaml",
            "docs/prd/plan.md", "docs/research/notes/a.md", "PRODUCT.md", "output/funds/state.json",
            "output/eval/set/labels.jsonl", "env-keys.txt", "manifest.json",
        }
        assert zf.read("env-keys.txt").decode() == "NTFY_TOPIC\nCLOUDFLARE_API_TOKEN\nCF_PAGES_PROJECT\n"
        assert all(_FAKE.encode() not in zf.read(n) for n in zf.namelist())
    manifest = _manifest(case.folder / _zip_name(_DAY))
    assert manifest["stories"] == 100
    assert "output/history/daily.db" in manifest["absent"]
    out = capsys.readouterr().out
    assert "Copied to Drive" in out and "upload" not in out.lower()
    assert not list((case.root / "output" / "backup").glob("tmp-*"))
    case.alerts.assert_not_called()


def test_daily_totals_database_is_copied_once_it_exists(case):
    _write_database(case.root / "output" / "history" / "daily.db", 3)
    assert case.run() == 0
    assert "output/history/daily.db" in _manifest(case.folder / _zip_name(_DAY))["files"]


def test_a_file_holding_a_secret_is_left_out_and_reported(case):
    _put(case.root, "docs/prd/leak.md", f"token {_FAKE}")
    assert case.run() == 0
    with zipfile.ZipFile(case.folder / _zip_name(_DAY)) as zf:
        assert "docs/prd/leak.md" not in zf.namelist()
    assert "docs/prd/leak.md" in case.alerts.call_args.args[1]
    assert _FAKE not in str(case.alerts.call_args)


def test_a_copy_made_during_writes_is_sound(case, tmp_path):
    stop = threading.Event()
    written = threading.Event()

    def writer() -> None:
        with closing(sqlite3.connect(case.database, timeout=30)) as db:
            while not stop.is_set():
                with db:  # stories only ever arrive in pairs
                    db.execute("INSERT INTO articles (title) VALUES (?)", ("x" * 2000,))
                    db.execute("INSERT INTO articles (title) VALUES (?)", ("y" * 2000,))
                written.set()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        assert written.wait(10)
        assert case.run() == 0
    finally:
        stop.set()
        thread.join()
    stories = _manifest(case.folder / _zip_name(_DAY))["stories"]
    assert stories > 100 and stories % 2 == 0
    with zipfile.ZipFile(case.folder / _zip_name(_DAY)) as zf:
        zf.extract("output/daily-briefing/daily-briefing.db", tmp_path / "out")
    with closing(sqlite3.connect(tmp_path / "out/output/daily-briefing/daily-briefing.db")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_rotation_keeps_the_right_17(case):
    days = [_DAY + timedelta(days=i) for i in range(400)]
    for day in days:
        (case.folder / _zip_name(day)).write_bytes(b"old")
        backup._rotate(case.folder)
    today = days[-1]  # Sunday 2027-04-04
    kept = [date.fromisoformat(n.removeprefix(_PREFIX)[:10]) for n in _names(case.folder)]
    assert len(kept) == 17
    assert sorted(kept, reverse=True)[:7] == [today - timedelta(days=i) for i in range(7)]
    # The Sunday of each of the four weeks before the seven days.
    assert sorted(kept, reverse=True)[7:11] == [today - timedelta(weeks=w) for w in range(1, 5)]
    # Then, for six months, the newest weekly copy of each (a Sunday).
    assert sorted(kept, reverse=True)[11:] == [
        date(2027, 2, 28), date(2027, 1, 31), date(2026, 12, 27),
        date(2026, 11, 29), date(2026, 10, 25), date(2026, 9, 27),
    ]


def test_rotation_touches_only_its_own_files(case):
    others = ["notes.txt", "ShehzNews-backup-old.zip", "ShehzNews-backup-2020-01-01.zip.bak",
              "other-2020-01-01.zip"]
    for name in others:
        (case.folder / name).write_text("keep", encoding="utf-8")
    for i in range(1, 60):
        (case.folder / _zip_name(_DAY - timedelta(days=i))).write_bytes(b"old")
    assert case.run() == 0
    assert set(others) <= set(_names(case.folder))
    assert _zip_name(_DAY) in _names(case.folder)


def test_a_missing_drive_alerts_once_and_writes_nowhere_else(case, monkeypatch, tmp_path):
    missing = tmp_path / "not-mounted" / "ShehzNews-backup"
    monkeypatch.setenv(backup.FOLDER_ENV, str(missing))
    assert case.run() == 1
    assert case.run() == 1
    assert not missing.parent.exists()
    case.alerts.assert_called_once()
    assert str(tmp_path) not in str(case.alerts.call_args)
    monkeypatch.setenv(backup.FOLDER_ENV, str(case.folder))
    assert case.run() == 0  # a good copy resets the alert
    monkeypatch.setenv(backup.FOLDER_ENV, str(missing))
    assert case.run() == 1
    assert case.alerts.call_count == 2


def test_an_alert_that_was_not_sent_is_tried_again(case, monkeypatch):
    monkeypatch.delenv(backup.FOLDER_ENV)
    case.alerts.return_value = False
    assert case.run() == 1
    assert case.run() == 1
    assert case.alerts.call_count == 2


@pytest.mark.parametrize("value", ["", "relative/folder"])
def test_a_folder_that_is_unset_or_relative_is_refused(case, monkeypatch, value):
    monkeypatch.setenv(backup.FOLDER_ENV, value)
    assert case.run() == 1


def test_a_full_drive_keeps_every_old_copy(case, monkeypatch, tmp_path, capsys):
    old = [_zip_name(_DAY - timedelta(days=i)) for i in range(1, 30)]
    for name in old:
        (case.folder / name).write_bytes(b"old")

    def full(source, target):
        Path(target).write_bytes(b"part")
        raise OSError(errno.ENOSPC, "No space left on device", str(target))

    monkeypatch.setattr(backup.shutil, "copyfile", full)
    assert case.run() == 1
    assert _names(case.folder) == sorted(old)
    assert "No space left" in case.alerts.call_args.args[1]
    assert str(tmp_path) not in str(case.alerts.call_args) + capsys.readouterr().out


def test_a_copy_that_does_not_match_is_removed(case, monkeypatch):
    real = shutil.copyfile
    assert case.run(_DAY - timedelta(days=1)) == 0
    monkeypatch.setattr(backup.shutil, "copyfile", lambda s, t: (real(s, t), Path(t).write_bytes(b"cut")))
    assert case.run() == 1
    assert _names(case.folder) == [_zip_name(_DAY - timedelta(days=1))]


def test_a_damaged_new_zip_is_never_copied_and_removes_nothing(case, monkeypatch):
    old = [_zip_name(_DAY - timedelta(days=i)) for i in range(1, 30)]
    for name in old:
        (case.folder / name).write_bytes(b"old")
    real = backup._build

    def damaged(*args):
        path, manifest = real(*args)
        data = bytearray(path.read_bytes())
        data[60:80] = bytes(20)
        path.write_bytes(data)
        return path, manifest

    monkeypatch.setattr(backup, "_build", damaged)
    assert case.run() == 1
    assert _names(case.folder) == sorted(old)
    assert "damaged" in case.alerts.call_args.args[1]


def test_check_skips_a_damaged_zip_and_describes_the_last_good_one(case, capsys):
    assert case.run() == 0
    (case.folder / _zip_name(_DAY + timedelta(days=1))).write_bytes(b"not a zip")
    capsys.readouterr()
    assert backup.check(case.cfg, root=case.root) == 0
    out = capsys.readouterr().out
    assert "not good" in out
    assert f"Last good copy: {_zip_name(_DAY)}" in out
    assert "100 stories" in out and "docs/prd/" in out
    assert str(case.folder) not in out


def test_check_fails_with_no_good_copy(case, capsys):
    assert backup.check(case.cfg, root=case.root) == 1
    assert "No good backup" in capsys.readouterr().out


def test_a_damaged_database_stops_the_backup(case):
    case.database.write_bytes(b"not a database" * 100)
    assert case.run() == 1
    assert _names(case.folder) == []


def test_a_large_fall_in_stories_keeps_every_copy_until_accepted(case):
    old = [_zip_name(_DAY - timedelta(days=i)) for i in range(2, 30)]
    for name in old:
        (case.folder / name).write_bytes(b"old")
    assert case.run(_DAY - timedelta(days=1)) == 0  # 100 stories; rotation runs
    before = set(_names(case.folder))
    _write_database(case.database, 79)

    assert case.run() == 0
    assert set(_names(case.folder)) == before | {_zip_name(_DAY)}
    assert "from 100 to 79" in case.alerts.call_args.args[1]
    # The same day again, and the next: the good copies stay and the warning is not repeated.
    assert case.run() == 0
    assert case.run(_DAY + timedelta(days=1)) == 0
    assert set(_names(case.folder)) == before | {
        _zip_name(_DAY), _zip_name(_DAY, "-2"), _zip_name(_DAY + timedelta(days=1))}
    assert _manifest(case.folder / _zip_name(_DAY + timedelta(days=1)))["reference"] == 100
    case.alerts.assert_called_once()

    assert case.run(_DAY + timedelta(days=2), accept=True) == 0
    assert _manifest(case.folder / _zip_name(_DAY + timedelta(days=2)))["reference"] == 79
    # Pruning is back: one copy a day, the newest.
    assert _zip_name(_DAY, "-2") in _names(case.folder) and _zip_name(_DAY) not in _names(case.folder)


def test_a_fall_of_exactly_twenty_percent_is_not_held(case):
    assert case.run() == 0
    _write_database(case.database, 80)
    assert case.run(_DAY + timedelta(days=1)) == 0
    case.alerts.assert_not_called()


def test_a_same_day_rerun_replaces_the_copy(case):
    assert case.run() == 0
    _write_database(case.database, 101)
    assert case.run() == 0
    assert _names(case.folder) == [_zip_name(_DAY)]
    assert _manifest(case.folder / _zip_name(_DAY))["stories"] == 101


def test_switched_off_does_nothing(case):
    case.cfg.backup = BackupConfig()
    assert case.run() == 0
    assert _names(case.folder) == []


def test_off_by_default_and_on_in_the_daily_profile():
    assert BackupConfig().enabled is False
    repo = Path(__file__).parent.parent
    assert load_profile(repo / "configs/profiles/daily-briefing.yaml").backup.enabled is True


def test_publish_runs_the_backup_after_the_private_upload():
    lines = (Path(__file__).parent.parent / "scripts/publish.cmd").read_text(encoding="utf-8").splitlines()
    upload = next(i for i, line in enumerate(lines) if "private-deploy >>" in line)
    backup_line = next(i for i, line in enumerate(lines) if line.startswith("python") and " backup >>" in line)
    assert backup_line > upload
    assert "|| ECHO" in lines[backup_line]
