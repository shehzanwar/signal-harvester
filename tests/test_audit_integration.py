"""Offline characterization of opt-in decision capture using synthetic RSS and SQLite."""
from __future__ import annotations

import hashlib
import json
import logging
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import httpx
import pytest

from harvester import audit_schedule, pipeline
from harvester.audit_capture import AuditCapture
from harvester.config import FollowConfig, RetiredFeed
from harvester.stages.context import RunContext
from harvester.store.db import Database
from scripts.verify_t1_audit import digest, verify
from tests.test_pipeline_e2e import SNAPSHOT, _cfg, _Fakes, _snapshot


@pytest.fixture
def offline(monkeypatch):
    # Keep the real UTC query day, independent of the test machine's clock hour.
    class StartClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(UTC).replace(hour=14, minute=30, second=0, microsecond=0)

    class EndClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(UTC).replace(hour=23, minute=59, second=59, microsecond=999999)

    monkeypatch.setattr("harvester.stages.context.datetime", StartClock)
    monkeypatch.setattr("harvester.stages.finalize.datetime", EndClock)
    fakes = _Fakes()
    alerts = Mock()
    monkeypatch.setenv("NTFY_TOPIC", "")
    monkeypatch.setenv("DISCORD_BRIEFING_WEBHOOK_URL", "")
    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("unexpected connection"))
    monkeypatch.setattr(httpx, "get", fakes.get)
    monkeypatch.setattr(httpx, "post", fakes.post)
    monkeypatch.setattr("trafilatura.fetch_url", lambda *_a, **_kw: None)
    monkeypatch.setattr("harvester.social._lemmy_throttle.wait", lambda: None)
    monkeypatch.setattr("harvester.enrich.client.time.sleep", lambda *_: None)
    monkeypatch.setattr("harvester.stages.social.notify_discord", alerts)
    monkeypatch.setattr("harvester.stages.finalize.notify_discord", alerts)
    return fakes, alerts


def setup_run(tmp_path: Path, concurrency=1):
    cfg = _cfg(tmp_path, concurrency)
    db = Database.from_config(cfg)
    db.init_schema()
    db.save_feed_starts(["Tech", "Finance"], "2026-12-05T00:00:00+00:00")
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    scheduled = datetime.now(UTC).replace(hour=6, minute=0, second=0, microsecond=0,
                                          tzinfo=ZoneInfo("America/Los_Angeles"))
    return cfg, directory, AuditCapture(directory, scheduled_at=scheduled, code_sha256="a" * 64)


@pytest.mark.parametrize("mode", ["off", "enabled", "storage_failure"])
@pytest.mark.parametrize("concurrency", [1, 2])
def test_capture_preserves_pipeline(tmp_path, monkeypatch, offline, concurrency, mode):
    fakes, alerts = offline
    cfg, directory, audit = setup_run(tmp_path, concurrency)
    if mode == "storage_failure":
        # A file in place of the output folder remains untouched.
        directory.rmdir()
        directory.write_bytes(b"existing file")

    options = {} if mode == "off" else {"audit": audit}
    counts = pipeline.run_pipeline(cfg, **options)
    actual = _snapshot(tmp_path, counts, fakes)
    expected = json.loads(SNAPSHOT.read_text(encoding="utf8"))
    # Both notifications are intercepted before the transport layer.
    assert actual.pop("discord") == []
    embeds = expected.pop("discord")
    assert len(embeds) == alerts.call_count == 2
    for call, embed in zip(alerts.call_args_list, embeds, strict=True):
        assert call.args == (embed["title"], embed["description"])
        assert call.kwargs["url"] == embed["url"]
    assert actual == expected
    if mode == "storage_failure":
        assert directory.read_bytes() == b"existing file"
    elif mode == "off":
        assert not list(directory.iterdir())
    else:
        files = list(directory.iterdir())
        assert len(files) == 1
        raw = files[0].read_text(encoding="utf8")
        assert files[0].suffix == ".json"
        assert "Judged T1 from the headline" not in raw
        assert "Fake morning briefing" not in raw
        assert "a" * 64 in raw
        envelope = json.loads(raw)
        data = envelope["manifest"]
        canonical = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True).encode()
        assert hashlib.sha256(canonical).hexdigest() == envelope["manifest_sha256"]
        assert files[0].stem == data["run_id"]
        assert data["stage_counts"] == counts
        assert data["run_complete"] and data["cap"] == 2
        before, after = data["before_cap"], data["after_cap"]
        assert len(before) == len(after) == 7
        assert [r["tier"] for r in before].count("T1") == 3
        assert [r["tier"] for r in after].count("T1") == 2
        assert sum(r["demoted_this_run"] for r in after) == 1
        assert sum(r["alert_eligible"] for r in after) == 1
        for old, new in zip(before, after, strict=True):
            assert old["article_id"] == new["article_id"]
            assert new["alert_eligible"] == (old["fresh_score"] == 800)
        assert len(data["briefing"]["article_ids"]) == 7
        assert sorted(data["unavailable_evidence"].values()) == ["failed_llm", "prefiltered"]
        policy = dict(first=audit.scheduled_at.date(), days=1, profile="e2e", cap=2, code_sha256="a" * 64)
        assert verify(files, **policy)[0]["retained"] == 2
        with pytest.raises(ValueError, match="unsupported capture schema"):
            old = data | {"schema_version": 1}
            files[0].write_text(json.dumps({"manifest": old, "manifest_sha256": digest(old)}), encoding="utf8")
            verify(files, **policy)
        with pytest.raises(ValueError, match="missing or extra"):
            verify([], **policy)
        data["excluded_noise_successes"] += 1
        envelope["manifest_sha256"] = digest(data)
        files[0].write_text(json.dumps(envelope), encoding="utf8")
        with pytest.raises(ValueError, match="unaccounted"):
            verify(files, **policy)
        data["excluded_noise_successes"] -= 1
        after[0]["alert_eligible"] = not after[0]["alert_eligible"]
        files[0].write_text(json.dumps(envelope), encoding="utf8")
        with pytest.raises(ValueError, match="checksum"):
            verify(files, **policy)
        envelope["manifest_sha256"] = digest(data)
        files[0].write_text(json.dumps(envelope), encoding="utf8")
        with pytest.raises(ValueError, match="alert mismatch"):
            verify(files, **policy)


def test_failed_finalization_never_seals(tmp_path, monkeypatch, offline, caplog):
    cfg, directory, audit = setup_run(tmp_path)
    alarm = Mock(side_effect=RuntimeError("notification transport error"))
    monkeypatch.setattr("harvester.audit_capture.notify", alarm)
    monkeypatch.setattr(pipeline, "finalize_run", Mock(side_effect=RuntimeError("failed finalize")))
    with pytest.raises(RuntimeError, match="failed finalize"):
        pipeline.run_pipeline(cfg, audit=audit)
    assert not list(directory.iterdir())
    alarm.assert_called_once_with("T1 audit", "capture_invalid")
    assert ("harvester.audit_capture", logging.ERROR, "audit_capture_invalid reason=capture_invalid") in (
        caplog.record_tuples
    )
    assert "notification transport error" not in caplog.text


def test_concurrent_capture_failures_alert_once(tmp_path, monkeypatch, caplog):
    cfg, _, audit = setup_run(tmp_path)
    alarm = Mock()
    barrier = Barrier(4)

    def fail(*_):
        barrier.wait(timeout=3)
        raise ValueError("private title")

    ctx = RunContext(cfg, Database.from_config(cfg), "synthetic", "synthetic", "template", audit=audit)
    monkeypatch.setattr(audit, "evidence", fail)
    monkeypatch.setattr("harvester.audit_capture.notify", alarm)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: ctx.capture("evidence"), range(4)))

    assert audit.failed
    alarm.assert_called_once_with("T1 audit", "capture_invalid")
    assert caplog.record_tuples == [
        ("harvester.audit_capture", logging.ERROR, "audit_capture_invalid reason=capture_invalid"),
    ]


@pytest.mark.parametrize("failure", ["source", "link", "cap"])
def test_mid_run_capture_fault_preserves_publication(tmp_path, monkeypatch, offline, failure):
    fakes, alerts = offline
    cfg, directory, audit = setup_run(tmp_path)
    alarm = Mock(side_effect=RuntimeError("notification failed"))
    monkeypatch.setattr("harvester.audit_capture.notify", alarm)
    fault = Mock(side_effect=OSError("synthetic failure"))
    if failure == "link":
        monkeypatch.setattr("harvester.audit_capture.os.link", fault)
    else:
        monkeypatch.setattr(audit, "evidence" if failure == "source" else "before_cap", fault)
    counts = pipeline.run_pipeline(cfg, audit=audit)
    assert fault.called and audit.failed and not list(directory.iterdir())
    alarm.assert_called_once_with("T1 audit", "storage_check")
    assert alerts.call_count == 2
    expected = json.loads(SNAPSHOT.read_text(encoding="utf8"))
    expected["discord"] = []
    assert _snapshot(tmp_path, counts, fakes) == expected


def test_seven_day_replay_across_pacific_clock_change(tmp_path):
    cfg, directory, _ = setup_run(tmp_path)
    first = date(2026, 10, 29)
    files = []
    for i in range(7):
        day = first + timedelta(days=i)
        scheduled = datetime.combine(day, time(6), ZoneInfo("America/Los_Angeles"))
        started = scheduled.astimezone(UTC)
        effective = cfg.model_copy(update={
            "dashboard_title": f"Synthetic title {i}",
            "retired_feeds": [RetiredFeed(name=f"Old RSS {i}", category="general")],
            "output": cfg.output.model_copy(update={"digest_time": f"07:{i:02}"}),
            "follows": [FollowConfig(id=f"interest-{i}", label=f"Topic {i}", names=[f"Topic {i}"])],
        })
        ctx = RunContext(effective, Database.from_config(effective), f"run{i}", started.isoformat(), "template")
        audit = AuditCapture(directory, scheduled_at=scheduled, code_sha256="a" * 64)
        audit.start(ctx, "v16")
        assert audit.data["config_sha256"] == audit_schedule.plan_fingerprints(cfg)["config_sha256"]
        audit.feed_health(cfg.feeds, [{"feed_name": f.name, "error": None} for f in cfg.feeds])
        audit.empty()
        audit.finish(ctx.counts, (started + timedelta(seconds=5)).isoformat())
        files.append(directory / f"run{i}.json")
    policy = dict(first=first, days=7, profile="e2e", cap=2, code_sha256="a" * 64)
    assert len(verify(files, **policy)) == 7
    with pytest.raises(ValueError, match="unexpected edition"):
        verify(files[::-1], **policy)
    with pytest.raises(ValueError, match="duplicate"):
        verify(files[:-1] + files[:1], **policy)
    with pytest.raises(ValueError, match="origin"):
        verify(files, **(policy | {"code_sha256": "b" * 64}))


def test_briefing_failure_is_recorded(tmp_path, monkeypatch, offline):
    cfg, directory, audit = setup_run(tmp_path)
    monkeypatch.setattr("harvester.enrich.client.EnrichmentClient.summarize_briefing",
                        Mock(side_effect=RuntimeError("sensitive failure detail")))
    pipeline.run_pipeline(cfg, audit=audit)
    path, = directory.glob("*.json")
    raw = path.read_text(encoding="utf8")
    assert "sensitive failure detail" not in raw
    assert json.loads(raw)["manifest"]["briefing"]["status"] == "failed"
    assert verify([path], first=audit.scheduled_at.date(), days=1, profile="e2e",
                  cap=2, code_sha256="a" * 64)[0]["retained"] == 2


def test_evidence_tracks_real_bounded_request_without_private_taste(tmp_path, monkeypatch, offline):
    cfg, directory, audit = setup_run(tmp_path)
    cfg.llm.max_article_tokens = 1500
    cfg.feeds[0].category = "entertainment"
    monkeypatch.setattr("harvester.stages.enrich.build_taste_profile", lambda cfg: [])
    monkeypatch.setattr(Database, "get_taste_profile", lambda self: [{"title": "Private preference"}])
    monkeypatch.setattr("harvester.stages.enrich.match_taste_candidates",
                        lambda *_: [{"title": "Private preference"}])
    monkeypatch.setattr("harvester.stages.extract.extract_text", lambda *_: "a" * 6000 + "hidden suffix")
    requests = []
    post = offline[0].post

    def capture(url, **kwargs):
        requests.append(kwargs["json"]["messages"][1]["content"])
        return post(url, **kwargs)

    monkeypatch.setattr(httpx, "post", capture)
    pipeline.run_pipeline(cfg, audit=audit)
    path, = directory.glob("*.json")
    raw = path.read_text(encoding="utf8")
    assert any("Private preference" in message for message in requests)
    assert "Private preference" not in raw and "hidden suffix" not in raw
    for row in json.loads(raw)["manifest"]["before_cap"]:
        source = row["evidence"]["source"]
        assert source["body"] == "a" * 6000 + "\n[TRUNCATED]"
        assert any(source["title"] in msg and source["body"] in msg for msg in requests)
