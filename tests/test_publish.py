"""Tests for the data-branch publisher, against a throwaway repo and bare remote."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from harvester import publish
from harvester.publish import PublishError, publish_data

_TRIGGER = Path(__file__).parent.parent / "scripts" / "data_branch_trigger.yml"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    work = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    _git(work, "config", "user.name", "t")
    _git(work, "config", "user.email", "t@example.org")
    _git(work, "config", "commit.gpgsign", "false")
    (work / "scripts").mkdir()
    shutil.copy2(_TRIGGER, work / "scripts" / _TRIGGER.name)
    _git(work, "add", ".")
    _git(work, "commit", "-qm", "code")
    _git(work, "remote", "add", "origin", str(remote))
    return work


def _export(tmp_path: Path, total: int = 1, marker: str = "a") -> Path:
    data = tmp_path / "export" / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "meta.json").write_text(json.dumps({"total_articles": total}), encoding="utf-8")
    (data / "index-today.json").write_text(marker, encoding="utf-8")
    return data.parent


def test_publish_is_one_parentless_commit(repo: Path, tmp_path: Path) -> None:
    head, status = _git(repo, "rev-parse", "HEAD"), _git(repo, "status", "--porcelain")
    publish_data(_export(tmp_path, marker="first"), repo=repo)
    second = publish_data(_export(tmp_path, marker="second"), repo=repo)

    remote = repo.parent / "remote.git"
    assert _git(remote, "rev-parse", "data-briefing") == second
    assert _git(remote, "rev-list", "--count", "data-briefing") == "1"
    assert sorted(_git(remote, "ls-tree", "-r", "--name-only", "data-briefing").splitlines()) == [
        ".github/workflows/trigger-deploy.yml",
        "data/index-today.json",
        "data/meta.json",
    ]
    assert _git(remote, "show", "data-briefing:data/index-today.json") == "second"
    # The checkout, its branch and its index are untouched.
    assert (_git(repo, "rev-parse", "HEAD"), _git(repo, "status", "--porcelain")) == (head, status)


def test_dry_run_pushes_nothing(repo: Path, tmp_path: Path) -> None:
    commit = publish_data(_export(tmp_path), repo=repo, push=False)
    assert _git(repo, "cat-file", "-t", commit) == "commit"
    assert _git(repo.parent / "remote.git", "for-each-ref") == ""


def test_push_is_retried_once(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = publish._git
    pushes: list[int] = []

    def flaky(where, *args, **kwargs):
        if args[0] == "push":
            pushes.append(1)
            if len(pushes) == 1:
                raise PublishError("network down")
        return real(where, *args, **kwargs)

    monkeypatch.setattr(publish, "_git", flaky)
    publish_data(_export(tmp_path), repo=repo, retry_delay=0)
    assert len(pushes) == 2


@pytest.mark.parametrize("branch", ["main", "master", "gh-pages"])
def test_refuses_to_force_push_a_code_branch(repo: Path, tmp_path: Path, branch: str) -> None:
    with pytest.raises(PublishError, match="data-"):
        publish_data(_export(tmp_path), repo=repo, branch=branch)


def test_refuses_an_empty_export(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(PublishError, match="empty"):
        publish_data(_export(tmp_path, total=0), repo=repo)
    with pytest.raises(PublishError, match="No usable export"):
        publish_data(tmp_path / "nothing", repo=repo)
