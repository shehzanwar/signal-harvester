"""Bring the checkout up to the latest merged ``main`` before the daily run.

``update_code`` never resets, stashes, or discards anything. It only runs
``git pull --ff-only``, and only when the checkout is on ``main`` with no changes to
tracked files. In every other case, and on any error, it logs a warning and returns so
the run carries on with the code it has.

It never installs anything. When the new code changes Python or frontend dependencies it
says so, and the owner installs them (new packages need the owner's approval, and a
half-failed install at 06:00 could break the run it was meant to help).
"""
from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BRANCH = "main"
PULL_TIMEOUT_SECS = 120

# Exit code that tells scripts/publish.cmd to start itself again: the batch file was
# replaced while it was running, and cmd.exe reads batch files as it goes.
RESTART_CODE = 10
_RESTART_FILES = {"scripts/publish.cmd"}

Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _git(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True,
        timeout=PULL_TIMEOUT_SECS, env=_env(),
    )


def _env() -> dict[str, str]:
    import os

    return {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


def _is_dependency_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        path == "pyproject.toml"
        or path == "frontend/package-lock.json"
        or (name.startswith("requirements") and name.endswith(".txt"))
    )


def update_code(run: Runner = _git, log: Callable[[str], None] = print) -> int:
    """Returns 0, or RESTART_CODE when scripts/publish.cmd itself changed."""
    try:
        return _update(run, log)
    except Exception as exc:  # a failed update must never stop the run
        log(f"WARNING: code update skipped, carrying on with the current code ({exc})")
        return 0


def _update(run: Runner, log: Callable[[str], None]) -> int:
    branch = run(["rev-parse", "--abbrev-ref", "HEAD"])
    if branch.returncode != 0:
        log(f"WARNING: code update skipped, could not read the branch: {branch.stderr.strip()}")
        return 0
    current = branch.stdout.strip()
    if current != BRANCH:
        log(f"WARNING: code update skipped, the checkout is on '{current}', not '{BRANCH}'. Running current code.")
        return 0

    status = run(["status", "--porcelain", "--untracked-files=no"])
    if status.returncode != 0:
        log(f"WARNING: code update skipped, could not read the working tree: {status.stderr.strip()}")
        return 0
    if status.stdout.strip():
        log("WARNING: code update skipped, there are uncommitted changes. Running current code.")
        return 0

    old = run(["rev-parse", "HEAD"]).stdout.strip()
    pull = run(["pull", "--ff-only"])
    if pull.returncode != 0:
        reason = (pull.stderr.strip() or pull.stdout.strip()).splitlines()[-1:] or ["no message"]
        log(f"WARNING: code update failed ({reason[0]}). Running current code at {old[:7]}.")
        return 0
    new = run(["rev-parse", "HEAD"]).stdout.strip()
    if new == old:
        log(f"Code already up to date at {new[:7]}.")
        return 0

    log(f"Code updated: {old[:7]} -> {new[:7]}")
    changed = run(["diff", "--name-only", old, new])
    files = [f.strip() for f in changed.stdout.splitlines() if f.strip()] if changed.returncode == 0 else []
    deps = [f for f in files if _is_dependency_file(f)]
    if deps:
        log(
            "WARNING: dependencies changed in this update (" + ", ".join(deps) + "). Nothing was installed. "
            "Run pip install -e .[dev] (and npm ci in frontend/ if package-lock.json changed) after reviewing."
        )
    if _RESTART_FILES & set(files):
        log("scripts/publish.cmd changed: restarting it so the new version runs.")
        return RESTART_CODE
    return 0
