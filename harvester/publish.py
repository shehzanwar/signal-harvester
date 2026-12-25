"""Publish the exported demo data to its own orphan branch.

The branch only ever holds one commit: each publish force-pushes a fresh one
with no parent, so the repository does not grow and `main` gets no data commits.
The commit is built with git plumbing and a temporary index, so the checkout,
its index and its current branch are never touched.

The commit also carries a one-job workflow. A push only runs workflows that
exist on the pushed branch, and Pages only accepts deploys from `main`, so that
job's whole task is to start deploy.yml on `main`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from harvester.outlets import PUBLIC_FIELDS

_REPO_ROOT = Path(__file__).parent.parent
_TRIGGER_WORKFLOW = Path("scripts") / "data_branch_trigger.yml"
_PUSH_ATTEMPTS = 2


class PublishError(RuntimeError):
    pass


def _git(repo: Path, *args: str, env: dict[str, str] | None = None, cwd: Path | None = None) -> str:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=cwd or repo,
            env={**os.environ, **(env or {})},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise PublishError(f"git {args[0]} timed out") from exc
    if done.returncode != 0:
        raise PublishError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def _check_export(data_dir: Path) -> int:
    """Refuse to replace the live data with a private, missing or empty export."""
    for name in ("personal.json", "saved.json", "names.json", "scores.json",
                 "stories.json", "house_trades.json",
                 "senate_trades.json", "oge_trades.json", "traders.json",
                 "insiders.json", "funds.json", "story_trades.json", "related.json",
                 "previous.json", "older", "shown.json", "*.md"):
        # *.md: the agent briefing (agent_briefing.py), under whatever title it has.
        if any(data_dir.rglob(name)):
            raise PublishError(f"{data_dir} holds {name}; it must never go to GitHub.")
    _check_sources(data_dir)
    try:
        meta = json.loads((data_dir / "meta.json").read_text(encoding="utf-8"))
        total = int(meta["total_articles"])
    except (OSError, ValueError, KeyError) as exc:
        raise PublishError(f"No usable export in {data_dir} (meta.json): {exc}") from exc
    if meta.get("private"):
        raise PublishError(f"{data_dir} is a private export; it must never go to GitHub.")
    if total <= 0 or not (data_dir / "index-today.json").is_file():
        raise PublishError(f"Export in {data_dir} is empty; not publishing it.")
    return total


def _check_sources(data_dir: Path) -> None:
    """The outlet lines of a private export also count the owner's follows and interests."""
    path = data_dir / "sources.json"
    if not path.exists():
        return
    try:
        lines = json.loads(path.read_text(encoding="utf-8"))["outlets"]
        extra = {key for line in lines for key in line} - set(PUBLIC_FIELDS)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PublishError(f"Can't read {path}, so it isn't published: {exc}") from exc
    if extra:
        raise PublishError(f"{path} holds {', '.join(sorted(extra))}; it must never go to GitHub.")


def build_data_commit(src: Path, repo: Path = _REPO_ROOT) -> str:
    """Create a parentless commit of <src>/data plus the trigger workflow. Returns its id."""
    total = _check_export(src / "data")
    git_dir = _git(repo, "rev-parse", "--absolute-git-dir")
    with tempfile.TemporaryDirectory(prefix="harvester-publish-") as tmp:
        stage = Path(tmp) / "tree"
        shutil.copytree(src / "data", stage / "data")
        workflows = stage / ".github" / "workflows"
        workflows.mkdir(parents=True)
        shutil.copy2(repo / _TRIGGER_WORKFLOW, workflows / "trigger-deploy.yml")

        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        # No line-ending conversion, and no ignore rules, for generated files.
        base = ("-c", "core.autocrlf=false", "-c", "core.safecrlf=false",
                f"--git-dir={git_dir}", f"--work-tree={stage}")
        _git(repo, *base, "add", "--all", "--force", ".", env=env, cwd=stage)
        tree = _git(repo, *base, "write-tree", env=env, cwd=stage)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return _git(repo, "commit-tree", tree, "-m", f"data: {total} articles, {stamp}")


def publish_data(
    src: Path,
    *,
    branch: str = "data-briefing",
    remote: str = "origin",
    push: bool = True,
    repo: Path = _REPO_ROOT,
    retry_delay: float = 30,
) -> str:
    """Build the data commit and force-push it to `branch`, retrying once."""
    # Force-pushing is only ever safe on a branch that holds nothing but data.
    if not branch.startswith("data-"):
        raise PublishError(f"Refusing to force-push to {branch!r}: data branches start with 'data-'.")
    commit = build_data_commit(src, repo)
    if not push:
        print(f"Dry run: built commit {commit} for {branch}; nothing pushed.")
        return commit

    env = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    for attempt in range(1, _PUSH_ATTEMPTS + 1):
        try:
            _git(repo, "push", "--force", remote, f"{commit}:refs/heads/{branch}", env=env)
            break
        except PublishError as exc:
            if attempt == _PUSH_ATTEMPTS:
                raise
            print(f"Push failed ({exc}); retrying in {retry_delay:.0f}s...")
            time.sleep(retry_delay)
    print(f"Published {commit} to {remote}/{branch}")
    return commit
