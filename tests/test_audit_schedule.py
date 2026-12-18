from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from harvester import __main__, audit_schedule
from tests.test_pipeline_e2e import _cfg

_PACIFIC = ZoneInfo("America/Los_Angeles")


@pytest.fixture
def plan_case(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, 1).model_copy(update={"profile": "daily-briefing"})
    plan_folder = tmp_path / "plan"
    plan_folder.mkdir()
    capture_folder = tmp_path / "capture"
    capture_folder.mkdir()
    path = plan_folder / "plan.json"
    plan = {
        "schema_version": 1,
        "first_edition": "2026-03-06",
        "directory": str(capture_folder),
        **audit_schedule.plan_fingerprints(cfg),
    }
    path.write_text(json.dumps(plan), encoding="utf-8")
    monkeypatch.setattr(audit_schedule, "check_private", Mock())
    return cfg, path, plan, capture_folder


@pytest.mark.parametrize(
    ("day", "hour", "minute", "valid"),
    [(5, 6, 0, False), (6, 5, 59, False), (6, 6, 0, True),
     (8, 6, 29, True), (8, 6, 30, False), (12, 6, 0, True), (13, 6, 0, False)],
)
def test_admission_across_dst(plan_case, day, hour, minute, valid):
    cfg, path, _, folder = plan_case
    local = datetime(2026, 3, day, hour, minute, tzinfo=_PACIFIC)
    capture = audit_schedule.prepare_scheduled_capture(cfg, path, now=local.astimezone(UTC))
    assert (capture is not None) is valid
    assert (folder / f"2026-03-{day:02}.claim").exists() is valid
    if capture:
        assert capture.scheduled_at == local.replace(minute=0)


def test_atomic_claim_has_one_winner_and_no_retry(plan_case):
    cfg, path, _, folder = plan_case
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    with ThreadPoolExecutor(max_workers=4) as workers:
        captures = list(workers.map(lambda _: audit_schedule.prepare_scheduled_capture(cfg, path, now=now),
                                    range(4)))
    assert sum(capture is not None for capture in captures) == 1
    assert list(folder.iterdir()) == [folder / "2026-03-06.claim"]
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None


@pytest.mark.parametrize("key", ["code_sha256", "config_sha256", "template_sha256"])
def test_drift_never_claims(plan_case, key, caplog):
    cfg, path, plan, folder = plan_case
    plan[key] = "private-incorrect-pin"
    path.write_text(json.dumps(plan), encoding="utf-8")
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(folder.iterdir())
    assert "private-incorrect-pin" not in caplog.text
    assert str(path) not in caplog.text


def test_privacy_failure_and_public_root_never_claim(plan_case, monkeypatch):
    cfg, path, plan, folder = plan_case
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    monkeypatch.setattr(audit_schedule, "check_private", Mock(side_effect=PermissionError("private path")))
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(folder.iterdir())
    monkeypatch.setattr(audit_schedule, "check_private", Mock())
    public = Path(cfg.output.root)
    public.mkdir(exist_ok=True)
    plan["directory"] = str(public)
    path.write_text(json.dumps(plan), encoding="utf-8")
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(public.iterdir())


def test_recursive_code_pin_normalizes_newlines(tmp_path):
    module = tmp_path / "harvester" / "stages"
    module.mkdir(parents=True)
    file = module / "sample.py"
    file.write_bytes(b"a\r\nb\r\n")
    pin = audit_schedule._code_sha256(tmp_path)
    file.write_bytes(b"a\nb\n")
    assert audit_schedule._code_sha256(tmp_path) == pin
    file.rename(module / "renamed.py")
    assert audit_schedule._code_sha256(tmp_path) != pin


def test_cli_opt_in_only_from_argument(plan_case, monkeypatch):
    cfg, path, _, _ = plan_case
    run = Mock()
    prepare = Mock(return_value=object())
    monkeypatch.setattr(__main__, "_load_dotenv", lambda: None)
    monkeypatch.setattr("harvester.logging_setup.setup_logging", Mock())
    monkeypatch.setattr("harvester.config.load_profile", Mock(return_value=cfg))
    monkeypatch.setattr("harvester.pipeline.run_pipeline", run)
    monkeypatch.setattr(audit_schedule, "prepare_scheduled_capture", prepare)
    monkeypatch.setenv("AUDIT_PLAN", str(path))
    monkeypatch.setattr(sys, "argv", ["harvester", "run"])
    __main__.main()
    run.assert_called_once_with(cfg)
    prepare.assert_not_called()
    run.reset_mock()
    monkeypatch.setattr(sys, "argv", ["harvester", "run", "--audit-plan", str(path)])
    __main__.main()
    prepare.assert_called_once_with(cfg, path)
    run.assert_called_once_with(cfg, audit=prepare.return_value)
