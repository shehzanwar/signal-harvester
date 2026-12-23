"""Nightly backup: one dated zip of what cannot be made again, in a Google Drive folder.

The folder comes from SH_BACKUP_DIR (.env). The zip is built and checked under
output/backup/, then copied to the folder and compared by checksum. Old zips are
removed only after a new one has passed. See docs/backup.md.

Messages never include the folder's path: on some systems it holds an email address.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from collections.abc import Iterator
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

from harvester.config import ProfileConfig
from harvester.notify import notify

log = logging.getLogger(__name__)

FOLDER_ENV = "SH_BACKUP_DIR"
_REPO = Path(__file__).resolve().parent.parent
_PREFIX = "ShehzNews-backup-"
_NAME = re.compile(rf"{_PREFIX}(\d{{4}}-\d{{2}}-\d{{2}})(?:-(\d+))?\.zip")
_DAILY, _WEEKLY, _MONTHLY = 7, 4, 6
# A story count below this share of the last one keeps every old copy.
_DROP_SHARE = 0.8
# Copied with SQLite's backup function when present, besides the story database.
_OTHER_DATABASES = ("output/history/daily.db",)
_FILES = (
    "configs/library.local.yaml", "PRODUCT.md", "DESIGN.md",
    "output/house_trades/state.json", "output/senate_trades/state.json",
    "output/open_cabinet/state.json", "output/insiders/state.json", "output/funds/state.json",
)
# Folder -> file endings kept from it (None: every file).
_FOLDERS: dict[str, tuple[str, ...] | None] = {
    "docs/prd": None,
    "docs/research": None,
    # Labels and results. Logs, GPU readings, database copies and code trees stay out.
    "output/eval": (".json", ".jsonl", ".md", ".txt", ".html"),
}
_SKIP_DIRS = {".git", "__pycache__", "node_modules", "trees"}
# A .env value under a name like this must not be inside any file in the zip.
_SECRET_NAME = re.compile(r"TOKEN|KEY|SECRET|WEBHOOK|TOPIC|PASSWORD|CLIENT_ID|ACCOUNT_ID|AUD|DATABASE_ID")
_MANIFEST = "manifest.json"


class BackupError(Exception):
    """A reason safe to print and send: it never holds a path or a value."""


# ── reading the checkout ──────────────────────────────────────────────────────

def _env_entries(root: Path) -> list[tuple[str, str]]:
    env = root / ".env"
    if not env.is_file():
        return []
    entries = []
    for line in env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, _, value = line.partition("=")
            entries.append((name.strip(), value.strip().strip("\"'")))
    return entries


def _database_path(cfg: ProfileConfig, root: Path) -> Path:
    return root / cfg.output.root / f"{cfg.profile}.db"


def _walk(folder: Path, endings: tuple[str, ...] | None) -> Iterator[Path]:
    def fail(exc: OSError) -> None:
        raise exc  # a folder that cannot be read must not be silently left out

    for current, dirs, files in os.walk(folder, onerror=fail):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(files):
            if name == ".env" or name.startswith(".env."):
                continue
            if endings is None or Path(name).suffix.lower() in endings:
                yield Path(current) / name


def _copy_database(source: Path, target: Path) -> None:
    """A sound copy even while the database is being written."""
    with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True, timeout=30)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # one file, no -wal beside it


def _check_database(path: Path) -> None:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("the database copy failed SQLite's check")


def _count_stories(path: Path) -> int:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        return int(db.execute("SELECT COUNT(*) FROM articles").fetchone()[0])


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# ── the zip ───────────────────────────────────────────────────────────────────

def _build(cfg: ProfileConfig, root: Path, work: Path, reference: int | None) -> tuple[Path, dict[str, Any]]:
    database = _database_path(cfg, root)
    if not database.is_file():
        raise BackupError("the story database was not found")
    database_name = database.relative_to(root).as_posix() if database.is_relative_to(root) else database.name

    env = _env_entries(root)
    secrets = [v.encode() for k, v in env if _SECRET_NAME.search(k) and len(v) >= 8]

    def holds_a_secret(data: bytes) -> bool:
        return any(s in data for s in secrets)

    members: dict[str, Path] = {}
    absent: list[str] = []
    # The archive holds stories the main database has deleted: they can't be made again.
    archive = root / cfg.previous.archive
    archive_name = archive.relative_to(root).as_posix() if archive.is_relative_to(root) else archive.name
    others = [(n, root / n) for n in _OTHER_DATABASES] + [(archive_name, archive)]
    for name, source in [(database_name, database), *others]:
        if not source.is_file():
            absent.append(name)
            continue
        copy = work / f"copy-{len(members)}.db"
        _copy_database(source, copy)
        _check_database(copy)
        members[name] = copy
    stories = _count_stories(members[database_name])

    for name in _FILES:
        if (root / name).is_file():
            members[name] = root / name
        else:
            absent.append(name)
    for name, endings in _FOLDERS.items():
        if (root / name).is_dir():
            members.update({p.relative_to(root).as_posix(): p for p in _walk(root / name, endings)})
        else:
            absent.append(f"{name}/")

    held = reference is not None and stories < reference * _DROP_SHARE
    manifest: dict[str, Any] = {
        "made": datetime.now().astimezone().isoformat(timespec="seconds"),
        "database": database_name,
        "stories": stories,
        # What the next backup compares with: it stays put while the count is low.
        "reference": reference if held else stories,
        "held": held,
        "absent": absent,
        "left_out_for_secrets": [],
        "files": {},
    }

    target = work / "backup.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
        for name, source in members.items():
            data = source.read_bytes()
            if holds_a_secret(data):
                if name.endswith(".db"):
                    raise BackupError(f"{name} holds a value from .env")
                manifest["left_out_for_secrets"].append(name)
                continue
            zf.writestr(zipfile.ZipInfo.from_file(source, name, strict_timestamps=False), data,
                        compress_type=zipfile.ZIP_DEFLATED)
            manifest["files"][name] = len(data)
        zf.writestr("env-keys.txt", "".join(f"{k}\n" for k, _ in env))
        zf.writestr(_MANIFEST, json.dumps(manifest, indent=1))
    return target, manifest


def _verify(path: Path, work: Path) -> dict[str, Any]:
    """Open a zip again: every file's checksum, then the database. Returns its manifest."""
    try:
        with zipfile.ZipFile(path) as zf:
            if zf.testzip() is not None:
                raise BackupError("the zip is damaged")
            manifest: dict[str, Any] = json.loads(zf.read(_MANIFEST))
            out = work / "check.db"
            with zf.open(manifest["database"]) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        _check_database(out)
        if _count_stories(out) != manifest["stories"]:
            raise BackupError("the zip's story count does not match")
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(f"the zip is damaged ({type(exc).__name__})") from exc
    return manifest


# ── the folder ────────────────────────────────────────────────────────────────

def _zips(folder: Path) -> list[tuple[date, int, Path]]:
    """Our own zips, newest first."""
    found = []
    for path in folder.iterdir():
        match = _NAME.fullmatch(path.name)
        if match and path.is_file():
            try:
                day = date.fromisoformat(match[1])
            except ValueError:
                continue
            found.append((day, int(match[2] or 1), path))
    return sorted(found, reverse=True)


def _last_reference(folder: Path) -> int | None:
    for _, _, path in _zips(folder):
        try:
            with zipfile.ZipFile(path) as zf:
                return int(json.loads(zf.read(_MANIFEST))["reference"])
        except Exception:
            log.warning("backup: %s cannot be read", path.name)
    return None


def _dates_to_keep(days: list[date]) -> set[date]:
    """The newest 7 days, then the newest of each of 4 more weeks, then of 6 more months."""
    newest_first = sorted(set(days), reverse=True)
    keep = set(newest_first[:_DAILY])
    rest = newest_first[_DAILY:]
    weeks: dict[tuple[int, int], date] = {}
    for day in rest:
        weeks.setdefault((day.isocalendar().year, day.isocalendar().week), day)
    weekly = list(weeks)[:_WEEKLY]
    keep.update(weeks[w] for w in weekly)
    months: dict[tuple[int, int], date] = {}
    for day in rest:
        if (day.isocalendar().year, day.isocalendar().week) not in weekly:
            months.setdefault((day.year, day.month), day)
    keep.update(list(months.values())[:_MONTHLY])
    return keep


def _rotate(folder: Path) -> list[str]:
    zips = _zips(folder)
    keep = _dates_to_keep([day for day, _, _ in zips])
    seen: set[date] = set()
    removed = []
    for day, _, path in zips:  # newest first, so one file, the newest, stays for each day
        if day in keep and day not in seen:
            seen.add(day)
            continue
        path.unlink()
        removed.append(path.name)
    return removed


def _copy_to(local: Path, folder: Path, name: str) -> Path:
    target = folder / name
    partial = folder / f"{name}.partial"
    try:
        shutil.copyfile(local, partial)
        if _sha256(partial) != _sha256(local):
            raise BackupError("the copy in the folder does not match")
        os.replace(partial, target)
    except OSError as exc:
        raise BackupError(f"copying to the folder failed ({exc.strerror or type(exc).__name__})") from exc
    finally:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            log.warning("backup: a partial file was left in the folder")
    return target


# ── alerts ────────────────────────────────────────────────────────────────────

def _alerted(state: Path) -> set[str]:
    try:
        return set(json.loads(state.read_text(encoding="utf-8"))["alerted"])
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def _save_alerted(state: Path, alerted: set[str]) -> None:
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"alerted": sorted(alerted)}), encoding="utf-8")
    except OSError:
        log.warning("backup: could not save the alert state")


def _alert(state: Path, kind: str, message: str) -> None:
    """One ntfy message per problem, not one a day; a good backup resets it."""
    print(f"BACKUP: {message}")
    log.warning("backup: %s", message)
    alerted = _alerted(state)
    if kind not in alerted and notify("Backup", message, priority="high", tags="warning"):
        _save_alerted(state, alerted | {kind})


# ── commands ──────────────────────────────────────────────────────────────────

def _folder() -> Path:
    value = os.environ.get(FOLDER_ENV, "").strip().strip("\"'")
    if not value:
        raise BackupError(f"{FOLDER_ENV} is not set")
    folder = Path(value)
    if not folder.is_absolute():
        raise BackupError(f"{FOLDER_ENV} must be a full path")
    # Never made here: a changed drive letter must not send the copy somewhere else.
    if not folder.is_dir():
        raise BackupError("the backup folder is missing (is Google Drive running?)")
    return folder


def _work_folder(root: Path, work_root: Path | None) -> Path:
    """Where zips are built and the alert state is kept: output/backup, on the project's drive."""
    return work_root or root / "output" / "backup"


def run(
    cfg: ProfileConfig, *, root: Path = _REPO, today: date | None = None, accept: bool = False,
    work_root: Path | None = None,
) -> int:
    """Make today's backup. Returns a process exit code and never raises.

    `root` is the checkout that is copied.
    """
    if not cfg.backup.enabled:
        print("Backup is switched off.")
        return 0
    started = time.monotonic()
    work_root = _work_folder(root, work_root)
    state = work_root / "state.json"
    try:
        folder = _folder()
        work_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="tmp-", dir=work_root, ignore_cleanup_errors=True) as tmp:
            work = Path(tmp)
            reference = None if accept else _last_reference(folder)
            local, manifest = _build(cfg, root, work, reference)
            _verify(local, work)

            day = today or date.today()
            same_day = [n for d, n, _ in _zips(folder) if d == day]
            number = max(same_day, default=1)
            if manifest["held"] and same_day:
                number += 1  # never write over an earlier copy while the count is low
            suffix = f"-{number}" if number > 1 else ""
            target = _copy_to(local, folder, f"{_PREFIX}{day.isoformat()}{suffix}.zip")
            size = target.stat().st_size

        print(
            f"Copied to Drive: {target.name}, {size / 1e6:.1f} MB, {len(manifest['files'])} files, "
            f"{manifest['stories']:,} stories ({time.monotonic() - started:.1f}s)"
        )
        left_out = manifest["left_out_for_secrets"]
        if left_out:
            _alert(state, "secrets", f"Left out, holding a value from .env: {', '.join(left_out[:5])}")
        if manifest["held"]:
            _alert(state, "drop",
                   f"Story count fell from {manifest['reference']:,} to {manifest['stories']:,}. "
                   "Every old copy is kept.")
        else:
            removed = _rotate(folder)
            if removed:
                print(f"Removed {len(removed)} old copies.")
        still = ({"secrets"} if left_out else set()) | ({"drop"} if manifest["held"] else set())
        if _alerted(state) - still:
            _save_alerted(state, _alerted(state) & still)
    except BackupError as exc:
        _alert(state, "failed", f"No new backup: {exc}.")
        return 1
    except Exception as exc:  # the message may hold a path, so only its kind goes out
        reason = getattr(exc, "strerror", None) or type(exc).__name__
        log.debug("backup_failed", exc_info=True)
        _alert(state, "failed", f"No new backup: {reason}.")
        return 1
    return 0


def check(cfg: ProfileConfig, *, root: Path = _REPO, work_root: Path | None = None) -> int:
    """Say when the last good copy was made and what is in it."""
    try:
        folder = _folder()
        zips = _zips(folder)
        work_root = _work_folder(root, work_root)
        work_root.mkdir(parents=True, exist_ok=True)
        for _, _, path in zips:
            try:
                with tempfile.TemporaryDirectory(prefix="tmp-", dir=work_root,
                                                 ignore_cleanup_errors=True) as tmp:
                    manifest = _verify(path, Path(tmp))
            except BackupError as exc:
                print(f"{path.name}: not good, {exc}")
                continue
            _describe(path, manifest, len(zips))
            return 0
        print("No good backup found in the folder.")
    except BackupError as exc:
        print(f"Cannot check: {exc}.")
    except OSError as exc:
        print(f"Cannot check: {exc.strerror or type(exc).__name__}.")
    return 1


def _describe(path: Path, manifest: dict[str, Any], copies: int) -> None:
    made = datetime.fromisoformat(manifest["made"])
    age = (datetime.now().astimezone() - made).days
    print(f"Last good copy: {path.name} ({path.stat().st_size / 1e6:.1f} MB)")
    print(f"  made {made:%Y-%m-%d %H:%M} ({age} day(s) ago), copied to Drive; {copies} copies in the folder")
    print(f"  {manifest['stories']:,} stories")
    if manifest["held"]:
        print(f"  Count is low (was {manifest['reference']:,}): old copies are being kept.")
    groups: dict[str, list[int]] = {}
    for name, size in manifest["files"].items():
        folder = next((f"{f}/" for f in _FOLDERS if name.startswith(f"{f}/")), name)
        groups.setdefault(folder, []).append(size)
    for name, sizes in groups.items():
        count = f", {len(sizes)} files" if name.endswith("/") else ""
        print(f"  {name}: {sum(sizes) / 1e6:.2f} MB{count}")
    if manifest["absent"]:
        print(f"  not there to copy: {', '.join(manifest['absent'])}")
    if manifest["left_out_for_secrets"]:
        print(f"  left out, holding a .env value: {', '.join(manifest['left_out_for_secrets'])}")
