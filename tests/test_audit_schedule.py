from __future__ import annotations

import ast
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from importlib.util import resolve_name
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from harvester import __main__, audit_readiness, audit_schedule
from harvester.audit_capture import _CAPTURE_SETTINGS
from harvester.config import ProfileConfig
from tests.test_pipeline_e2e import _cfg

_PACIFIC = ZoneInfo("America/Los_Angeles")


@pytest.fixture(autouse=True)
def audit_alert(monkeypatch):
    notification = Mock()
    monkeypatch.setattr("harvester.audit_capture.notify", notification)
    return notification


@pytest.fixture
def plan_case(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, 1).model_copy(update={"profile": "daily-briefing"})
    plan_folder = tmp_path / "plan"
    plan_folder.mkdir()
    capture_folder = tmp_path / "capture"
    capture_folder.mkdir()
    path = plan_folder / "plan.json"
    cfg.prompts.enrichment = str(tmp_path / "template.md")
    Path(cfg.prompts.enrichment).write_text("Synthetic template", encoding="utf-8")
    plan = {
        "schema_version": 2,
        "first_edition": "2026-03-06",
        "directory": str(capture_folder),
        **audit_schedule.plan_fingerprints(cfg),
    }
    path.write_text(json.dumps(plan), encoding="utf-8")
    monkeypatch.setattr(audit_schedule, "check_private", Mock())
    return cfg, path, plan, capture_folder


@pytest.mark.parametrize(
    ("day", "hour", "minute", "code"),
    [(5, 6, 0, "not_pilot_date"), (5, 9, 0, "not_pilot_date"),
     (6, 5, 59, "outside_window"), (6, 6, 0, None), (8, 6, 29, None),
     (8, 6, 30, "outside_window"), (12, 6, 0, None), (13, 6, 0, "not_pilot_date")],
)
def test_admission_across_dst(plan_case, day, hour, minute, code, caplog, audit_alert):
    cfg, path, _, folder = plan_case
    caplog.set_level(logging.INFO, logger=audit_schedule.__name__)
    local = datetime(2026, 3, day, hour, minute, tzinfo=_PACIFIC)
    capture = audit_schedule.prepare_scheduled_capture(cfg, path, now=local.astimezone(UTC))
    assert (capture is not None) is (code is None)
    assert (folder / f"2026-03-{day:02}.claim").exists() is (code is None)
    if capture:
        assert capture.scheduled_at == local.replace(minute=0)
        assert not caplog.records
    elif code is not None:
        level = logging.INFO if code == "not_pilot_date" else logging.ERROR
        assert caplog.record_tuples == [
            (audit_schedule.__name__, level, f"audit_schedule_skipped reason={code}"),
        ]
    if code == "outside_window":
        audit_alert.assert_called_once_with("T1 audit", code)
    else:
        audit_alert.assert_not_called()


def test_atomic_claim_has_one_winner_and_no_retry(plan_case, caplog, audit_alert):
    cfg, path, _, folder = plan_case
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    with ThreadPoolExecutor(max_workers=4) as workers:
        captures = list(workers.map(lambda _: audit_schedule.prepare_scheduled_capture(cfg, path, now=now),
                                    range(4)))
    assert sum(capture is not None for capture in captures) == 1
    assert list(folder.iterdir()) == [folder / "2026-03-06.claim"]
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert audit_alert.call_count == len(caplog.records) == 4
    for request, record in zip(audit_alert.call_args_list, caplog.records, strict=True):
        assert request.args == ("T1 audit", "already_claimed")
        assert record.levelno == logging.ERROR
        assert record.getMessage() == "audit_schedule_skipped reason=already_claimed"


@pytest.mark.parametrize("key", ["code_sha256", "config_sha256", "template_sha256"])
def test_drift_never_claims(plan_case, key, caplog, audit_alert):
    cfg, path, plan, folder = plan_case
    plan[key] = "private-incorrect-pin"
    path.write_text(json.dumps(plan), encoding="utf-8")
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(folder.iterdir())
    code = f"pin_mismatch:{key.removesuffix('_sha256')}"
    assert caplog.record_tuples == [
        (audit_schedule.__name__, logging.ERROR, f"audit_schedule_skipped reason={code}"),
    ]
    audit_alert.assert_called_once_with("T1 audit", code)
    assert "private-incorrect-pin" not in caplog.text
    assert str(path) not in caplog.text


def test_privacy_failure_and_public_root_never_claim(plan_case, monkeypatch, caplog, audit_alert):
    cfg, path, plan, folder = plan_case
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    monkeypatch.setattr(audit_schedule, "check_private", Mock(side_effect=PermissionError("private path")))
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(folder.iterdir())
    audit_alert.assert_called_once_with("T1 audit", "storage_check")
    assert caplog.record_tuples == [
        (audit_schedule.__name__, logging.ERROR, "audit_schedule_skipped reason=storage_check"),
    ]
    caplog.clear()
    audit_alert.reset_mock()
    monkeypatch.setattr(audit_schedule, "check_private", Mock())
    public = Path(cfg.output.root)
    public.mkdir(exist_ok=True)
    plan["directory"] = str(public)
    path.write_text(json.dumps(plan), encoding="utf-8")
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(public.iterdir())
    audit_alert.assert_called_once_with("T1 audit", "storage_check")
    assert "private path" not in caplog.text
    assert str(public) not in caplog.text


def _imports(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = resolve_name("." * node.level + base, package)
            yield base
            yield from (f"{base}.{name.name}" for name in node.names)


def test_code_pin_covers_transitive_imports():
    repository = audit_schedule._REPOSITORY
    pending = ["harvester.pipeline", "harvester.audit_schedule"]
    visited = set()
    files = set()
    while pending:
        module = pending.pop()
        if module in visited or module.split(".")[0] != "harvester":
            continue
        visited.add(module)
        package, _, _ = module.rpartition(".")
        if package:
            pending.append(package)
        stem = repository.joinpath(*module.split("."))
        initializer = stem / "__init__.py"
        is_package = initializer.is_file()
        source = initializer if is_package else stem.with_suffix(".py")
        if not source.is_file():
            continue
        tree = ast.parse(source.read_bytes())
        body = tree.body[1:] if ast.get_docstring(tree) is not None else tree.body
        if module != "harvester.config" and (not is_package or body):
            files.add(source.relative_to(repository).as_posix())
        pending.extend(_imports(tree, module if is_package else package))

    assert audit_schedule._CODE_FILES == tuple(sorted(files))


def test_settings_pin_field_coverage():
    excluded = {"dashboard_title", "retired_feeds", "output", "follows", "scores", "house_trades",
                "senate_trades", "oge_trades", "top_traders",
                "company_insiders", "big_funds", "story_trades", "related", "joined_names",
                "previous", "backup", "agent_briefing", "events"}
    assert _CAPTURE_SETTINGS == set(ProfileConfig.model_fields) - excluded


def test_code_pin_normalizes_newlines_and_ignores_unlisted_files(plan_case, tmp_path, monkeypatch):
    cfg, plan_path, plan, _ = plan_case
    repository = tmp_path / "checkout"
    for name in audit_schedule._CODE_FILES:
        source = repository / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"a\r\nb\r\n")

    monkeypatch.setattr(audit_schedule, "_REPOSITORY", repository)
    plan.update(audit_schedule.plan_fingerprints(cfg))
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    source = repository / "harvester/pipeline.py"
    source.write_bytes(b"a\nb\n")
    (repository / "harvester/unrelated.py").write_bytes(b"unrelated")
    assert audit_schedule.plan_fingerprints(cfg)["code_sha256"] == plan["code_sha256"]

    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    source.write_bytes(b"changed")
    assert audit_schedule.prepare_scheduled_capture(cfg, plan_path, now=now) is None
    source.write_bytes(b"a\nb\n")
    assert audit_schedule.prepare_scheduled_capture(cfg, plan_path, now=now) is not None


def test_actual_setting_and_template_edits_refuse_capture(plan_case):
    cfg, path, _, folder = plan_case
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    changed_settings = cfg.model_copy(update={"t1_daily_cap": cfg.t1_daily_cap + 1})
    assert audit_schedule.prepare_scheduled_capture(changed_settings, path, now=now) is None
    Path(cfg.prompts.enrichment).write_text("Changed template", encoding="utf-8")
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(folder.iterdir())


def test_unrelated_settings_do_not_change_pins_or_admission(plan_case):
    class ExtendedProfile(ProfileConfig):
        dashboard_theme: str = "synthetic"

    cfg, path, plan, _ = plan_case
    changed = ExtendedProfile.model_validate(cfg.model_dump() | {"dashboard_title": "New title"})
    assert audit_schedule.plan_fingerprints(changed) == {key: plan[key] for key in (
        "code_sha256", "config_sha256", "template_sha256",
    )}
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    assert audit_schedule.prepare_scheduled_capture(changed, path, now=now) is not None


def test_old_plan_schema_refuses_capture(plan_case, audit_alert):
    cfg, path, plan, folder = plan_case
    plan["schema_version"] = 1
    path.write_text(json.dumps(plan), encoding="utf-8")
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(folder.iterdir())
    audit_alert.assert_called_once_with("T1 audit", "bad_plan")


@pytest.mark.parametrize("contents", ["not JSON private title", '{"first_edition":"2026-03-06"}'])
def test_bad_plan_alerts_once_even_if_date_is_unknown(plan_case, contents, caplog, audit_alert):
    cfg, path, _, folder = plan_case
    path.write_text(contents, encoding="utf-8")
    audit_alert.side_effect = RuntimeError("private notification failure")
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    assert audit_schedule.prepare_scheduled_capture(cfg, path, now=now) is None
    assert not list(folder.iterdir())
    audit_alert.assert_called_once_with("T1 audit", "bad_plan")
    assert caplog.record_tuples == [
        (audit_schedule.__name__, logging.ERROR, "audit_schedule_skipped reason=bad_plan"),
    ]


def test_window_is_checked_again_before_claim(plan_case, monkeypatch, audit_alert):
    cfg, path, _, folder = plan_case
    instants = iter([datetime(2026, 3, 6, 14, 29, tzinfo=UTC), datetime(2026, 3, 6, 14, 30, tzinfo=UTC)])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(instants).astimezone(tz)

    monkeypatch.setattr(audit_schedule, "datetime", Clock)
    assert audit_schedule.prepare_scheduled_capture(cfg, path) is None
    assert not list(folder.iterdir())
    audit_alert.assert_called_once_with("T1 audit", "outside_window")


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


@pytest.mark.parametrize(
    ("variant", "reason"),
    [
        ("valid", "ready"),
        ("missing", "missing_plan"),
        ("v1", "bad_plan"),
        ("first", "unexpected_first_edition"),
        ("destination", "unexpected_destination"),
        ("code_sha256", "pin_mismatch:code"),
        ("config_sha256", "pin_mismatch:config"),
        ("template_sha256", "pin_mismatch:template"),
        ("profile", "bad_plan"),
        ("cap", "bad_plan"),
        ("acl", "storage_check"),
        ("nonempty", "destination_not_empty"),
    ],
)
def test_active_readiness_is_read_only(
    plan_case, variant, reason, monkeypatch, tmp_path, capsys, caplog, audit_alert,
):
    cfg, dormant, plan, folder = plan_case
    cfg.t1_daily_cap = 15
    plan.update(audit_schedule.plan_fingerprints(cfg))
    local = tmp_path / "LocalAppData"
    active = local / "SignalHarvester/T1Audit/Plan/pilot-active.json"
    active.parent.mkdir(parents=True)
    first = plan["first_edition"]
    if variant == "v1":
        plan["schema_version"] = 1
    elif variant == "first":
        plan["first_edition"] = "2026-03-07"
    elif variant == "destination":
        alternative = tmp_path / "private-wrong-target"
        alternative.mkdir()
        plan["directory"] = str(alternative)
    elif variant in ("code_sha256", "config_sha256", "template_sha256"):
        plan[variant] = "private-incorrect-pin"
    elif variant == "profile":
        cfg.profile = "private-other-profile"
    elif variant == "cap":
        cfg.t1_daily_cap = 14
    elif variant == "acl":
        audit_schedule.check_private.side_effect = PermissionError("private ACL details")
    elif variant == "nonempty":
        (folder / "retained.claim").write_bytes(b"synthetic")
    if variant != "missing":
        active.write_text(json.dumps(plan), encoding="utf-8")

    def load_from_publisher(profile):
        assert Path.cwd() == audit_schedule._REPOSITORY
        assert Path(profile).as_posix() == "configs/profiles/daily-briefing.yaml"
        assert dotenv.called
        return cfg

    def files():
        return {file: file.read_bytes() for file in tmp_path.rglob("*") if file.is_file()}

    dotenv = Mock()
    load_profile = Mock(side_effect=load_from_publisher)
    prepare = Mock(side_effect=AssertionError("readiness tried to claim"))
    run = Mock(side_effect=AssertionError("readiness tried to run the pipeline"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(audit_readiness, "_load_dotenv", dotenv)
    monkeypatch.setattr(audit_readiness, "load_profile", load_profile)
    monkeypatch.setattr(audit_schedule, "prepare_scheduled_capture", prepare)
    monkeypatch.setattr("harvester.pipeline.run_pipeline", run)
    monkeypatch.setattr(sys, "argv", ["audit_readiness", "--first", first, "--directory", str(folder)])
    before = files()
    exit_code = audit_readiness.main()
    assert exit_code == int(reason != "ready")
    assert capsys.readouterr() == (f"audit_readiness reason={reason}\n", "")
    assert files() == before
    assert dormant.exists() and (active.exists() is (variant != "missing"))
    assert not caplog.records
    dotenv.assert_called_once_with()
    load_profile.assert_called_once()
    prepare.assert_not_called()
    run.assert_not_called()
    audit_alert.assert_not_called()


def test_readiness_uses_publisher_active_path():
    src = (audit_schedule._REPOSITORY / "scripts/publish.cmd").read_text(encoding="utf-8")
    active = f'"%LOCALAPPDATA%\\{PureWindowsPath(audit_readiness._ACTIVE_PLAN)}"'
    assert f"IF EXIST {active}" in src
    assert f"--audit-plan {active}" in src


def test_readiness_redacts_bad_arguments(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit_readiness", "--first", "private-input"])
    with pytest.raises(SystemExit) as exc:
        audit_readiness.main()
    assert exc.value.code == 2
    assert capsys.readouterr() == ("", "audit_readiness reason=invalid_arguments\n")


def test_claim_crossing_window_cannot_capture(plan_case, monkeypatch, audit_alert):
    cfg, path, _, folder = plan_case
    instants = iter([datetime(2026, 3, 6, 14, 29, tzinfo=UTC)] * 2
                    + [datetime(2026, 3, 6, 14, 30, tzinfo=UTC)])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(instants).astimezone(tz)

    monkeypatch.setattr(audit_schedule, "datetime", Clock)
    assert audit_schedule.prepare_scheduled_capture(cfg, path) is None
    assert (folder / "2026-03-06.claim").read_bytes() == b""
    audit_alert.assert_called_once_with("T1 audit", "outside_window")


def test_capture_rejects_settings_changed_after_claim(plan_case):
    cfg, path, plan, folder = plan_case
    now = datetime(2026, 3, 6, 6, tzinfo=_PACIFIC)
    capture = audit_schedule.prepare_scheduled_capture(cfg, path, now=now)
    assert capture is not None
    cfg.t1_daily_cap += 1
    ctx = SimpleNamespace(cfg=cfg, run_id="synthetic", started_at=now.isoformat(),
                          prompt_hash=plan["template_sha256"][:12])
    with pytest.raises(ValueError, match="unexpected capture settings"):
        capture.start(ctx, "v16")
    assert capture.data is None
    assert list(folder.iterdir()) == [folder / "2026-03-06.claim"]
