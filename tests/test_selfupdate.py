"""The daily run's code update: a fake git, so nothing real is pulled."""
from __future__ import annotations

import subprocess

from harvester import selfupdate
from harvester.selfupdate import RESTART_CODE, update_code


class FakeGit:
    def __init__(self, *, branch="main", dirty="", pull_rc=0, pull_err="", heads=("aaaaaaa1", "bbbbbbb2"),
                 changed=(), raises=None):
        self.branch, self.dirty, self.pull_rc, self.pull_err = branch, dirty, pull_rc, pull_err
        self.heads, self.changed, self.raises = list(heads), list(changed), raises
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(args)
        if self.raises:
            raise self.raises
        out, rc, err = "", 0, ""
        if args[:2] == ["rev-parse", "--abbrev-ref"]:
            out = self.branch + "\n"
        elif args[0] == "status":
            out = self.dirty
        elif args[:2] == ["rev-parse", "HEAD"]:
            out = self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]
        elif args[0] == "pull":
            rc, err = self.pull_rc, self.pull_err
        elif args[0] == "diff":
            out = "\n".join(self.changed)
        return subprocess.CompletedProcess(args, rc, out, err)

    def pulled(self):
        return any(c[0] == "pull" for c in self.calls)


def _run(git):
    lines: list[str] = []
    rc = update_code(git, lines.append)
    return rc, "\n".join(lines)


def test_success_logs_old_and_new_commit():
    git = FakeGit(changed=["harvester/config.py"])
    rc, log = _run(git)
    assert rc == 0
    assert "aaaaaaa -> bbbbbbb" in log
    assert "WARNING" not in log
    assert ["pull", "--ff-only"] in git.calls


def test_already_up_to_date():
    git = FakeGit(heads=("aaaaaaa1",))
    rc, log = _run(git)
    assert rc == 0 and "already up to date at aaaaaaa" in log


def test_dirty_tree_is_left_alone():
    git = FakeGit(dirty=" M harvester/config.py\n")
    rc, log = _run(git)
    assert rc == 0 and "WARNING" in log and "uncommitted" in log
    assert not git.pulled()


def test_wrong_branch_is_left_alone():
    git = FakeGit(branch="claude/some-branch")
    rc, log = _run(git)
    assert rc == 0 and "WARNING" in log and "claude/some-branch" in log
    assert not git.pulled()


def test_pull_failure_warns_and_carries_on():
    git = FakeGit(pull_rc=1, pull_err="fatal: Not possible to fast-forward, aborting.\n")
    rc, log = _run(git)
    assert rc == 0 and "WARNING" in log and "fast-forward" in log
    assert "aaaaaaa" in log


def test_network_down_warns_and_carries_on():
    rc, log = _run(FakeGit(pull_rc=128, pull_err="fatal: unable to access: Could not resolve host\n"))
    assert rc == 0 and "WARNING" in log


def test_git_missing_or_hanging_never_stops_the_run():
    for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired("git", 120)):
        rc, log = _run(FakeGit(raises=exc))
        assert rc == 0 and "WARNING" in log


def test_nothing_destructive_is_ever_run():
    git = FakeGit()
    _run(git)
    for call in git.calls:
        assert call[0] in {"rev-parse", "status", "pull", "diff"}
        assert "--hard" not in call and "stash" not in call


def test_dependency_change_warns_and_installs_nothing():
    git = FakeGit(changed=["pyproject.toml", "frontend/package-lock.json", "requirements-dev.txt", "README.md"])
    rc, log = _run(git)
    assert rc == 0
    assert "dependencies changed" in log and "Nothing was installed" in log
    assert "pyproject.toml" in log and "frontend/package-lock.json" in log and "requirements-dev.txt" in log


def test_no_dependency_warning_for_ordinary_changes():
    _, log = _run(FakeGit(changed=["harvester/config.py", "frontend/src/App.tsx"]))
    assert "dependencies" not in log


def test_changed_publish_script_asks_for_restart():
    rc, log = _run(FakeGit(changed=["scripts/publish.cmd"]))
    assert rc == RESTART_CODE and "restarting" in log


def test_repo_root_is_the_checkout():
    assert (selfupdate.REPO_ROOT / "pyproject.toml").exists()
