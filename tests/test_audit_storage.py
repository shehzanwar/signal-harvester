"""Exercise a protected temporary Windows directory without touching user ACLs."""
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harvester.audit_storage import check_private

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows audit policy")


def restrict(folder):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", """
    $ErrorActionPreference = 'Stop'
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($sid)
    $acl.SetAccessRuleProtection($true,$false)
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
    [IO.Directory]::SetAccessControl($env:TEST_PRIVATE,$acl)
    """], env={**os.environ, "TEST_PRIVATE": str(folder)}, check=True)


def test_storage(tmp_path):
    folder = tmp_path / "private"
    folder.mkdir()
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        check_private(folder)
    restrict(folder)
    check_private(folder)
    target = folder / "probe"
    target.write_bytes(b"synthetic")
    (folder / "snapshot").hardlink_to(target)
    assert (folder / "snapshot").read_bytes() == b"synthetic"
    sync = folder / "OneDrive"
    sync.mkdir()
    with pytest.raises(ValueError, match="sync"):
        check_private(sync)


def test_scheduled_rehearsal(tmp_path, monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "")
    monkeypatch.setenv("DISCORD_BRIEFING_WEBHOOK_URL", "")
    import json

    from harvester.audit_schedule import (
        active_plan_readiness,
        plan_fingerprints,
        prepare_scheduled_capture,
    )
    from tests.test_pipeline_e2e import _cfg

    cfg = _cfg(tmp_path, 1)
    cfg.profile = "daily-briefing"
    cfg.t1_daily_cap = 15
    folder = tmp_path / "private"
    folder.mkdir()
    restrict(folder)
    plan_folder = tmp_path / "plan"
    plan_folder.mkdir()
    restrict(plan_folder)
    plan = plan_folder / "pilot-active.json"
    pins = plan_fingerprints(cfg)
    plan.write_text(json.dumps(dict(schema_version=2, first_edition="2026-12-17",
                                    directory=str(folder), **pins)), encoding="utf8")
    from datetime import timedelta
    from types import SimpleNamespace

    from harvester.stages.briefing import _select_briefing_stories
    from harvester.stages.social import _rank_score
    from scripts.verify_t1_audit import verify

    first = datetime(2026, 12, 17, 14, 1, tzinfo=UTC)
    readiness = dict(expected_first=first.date(), expected_directory=folder)
    assert active_plan_readiness(cfg, plan, **readiness) == "ready"
    paths = []
    for day in range(7):
        now = first + timedelta(days=day)
        audit = prepare_scheduled_capture(cfg, plan, now=now)
        assert audit is not None
        assert (folder / f"{now.date().isoformat()}.claim").read_text(encoding="ascii") == now.isoformat() + "\n"
        assert prepare_scheduled_capture(cfg, plan, now=now) is None
        run_id = f"trial{day}"
        ctx = SimpleNamespace(run_id=run_id, cfg=cfg, started_at=now.isoformat(), prompt_hash=pins["template_sha256"][:12])
        audit.start(ctx, "v16")
        audit.feed_health(cfg.feeds, [{"feed_name": f.name, "error": None} for f in cfg.feeds])
        rows = []
        for i in range(16):
            key = f"article-{day}-{i}"
            rows.append(dict(id=key, tier="T1", fetched_at=now.isoformat(), social_score=0))
            audit.evidence(key, "Synthetic title", "Synthetic source")
            audit.enrichment_saved(key, now.isoformat(), "T1")
        audit.before_cap(rows, now.date().isoformat(), 15, {r["id"] for r in rows}, {}, _rank_score)
        rows[-1]["tier"] = "T2"
        audit.after_cap(rows)
        audit.briefing([r["id"] for r in _select_briefing_stories(rows)], "generated")
        audit.finish(dict(new=16, fetched=16, enriched=16, failed=0, failed_llm=0,
                          failed_extract=0, noise_prefiltered=0), (now + timedelta(minutes=1)).isoformat())
        paths.append(folder / f"{run_id}.json")
    assert prepare_scheduled_capture(cfg, plan, now=first + timedelta(days=7)) is None
    receipts = verify(paths, first=first.date(), days=7, profile=cfg.profile, cap=15,
                      **pins)
    assert sum(r["retained"] for r in receipts) == 105
    assert active_plan_readiness(cfg, plan, **readiness) == "destination_not_empty"
