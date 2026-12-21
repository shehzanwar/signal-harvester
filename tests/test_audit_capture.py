import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from harvester.audit_capture import AuditCapture, capture_config_sha256, capture_template_sha256
from tests.test_pipeline_e2e import _cfg

COUNTS = dict(fetched=0, new=0, enriched=0, failed=0, failed_extract=0,
              failed_llm=0, noise_prefiltered=0)
SCHEDULED = datetime(2026, 12, 17, 14, tzinfo=UTC)
FINISHED = "2026-12-17T14:03:00+00:00"


def _context(tmp_path):
    cfg = _cfg(tmp_path, 1)
    return SimpleNamespace(cfg=cfg, run_id="synthetic", prompt_hash=capture_template_sha256(cfg)[:12],
                           started_at="2026-12-17T14:01:00+00:00")


def _capture(path, scheduled=SCHEDULED, *, cfg=None):
    if cfg is None:
        cfg = _cfg(path, 1)
    return AuditCapture(
        path, scheduled_at=scheduled, claimed_at=SCHEDULED, code_sha256="b" * 64,
        config_sha256=capture_config_sha256(cfg), template_sha256=capture_template_sha256(cfg),
    )


def test_empty_edition_never_overwrites_manifest(tmp_path):
    ctx = _context(tmp_path)
    capture = _capture(tmp_path)
    capture.start(ctx, "synthetic")
    capture.feed_health([SimpleNamespace(name="fake")], [{"feed_name": "fake", "error": None}])
    capture.empty()
    capture.finish(COUNTS, FINISHED)
    output = tmp_path / "synthetic.json"
    original = output.read_bytes()

    second = _capture(tmp_path)
    second.start(ctx, "another-synthetic-version")
    second.feed_health([SimpleNamespace(name="fake")], [{"feed_name": "fake", "error": None}])
    second.empty()
    with pytest.raises(FileExistsError):
        second.finish(COUNTS, FINISHED)
    assert output.read_bytes() == original
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("root", ["root", "obsidian_vault"])
def test_rejects_public_destination(tmp_path, root):
    ctx = _context(tmp_path)
    directory = Path(getattr(ctx.cfg.output, root))
    directory.mkdir()
    child = directory / "nested"
    child.mkdir()
    for path in (directory, child):
        with pytest.raises(ValueError, match="publication root"):
            _capture(path, cfg=ctx.cfg).start(ctx, "synthetic")


def test_missing_decision_evidence_blocks_seal(tmp_path):
    capture = _capture(tmp_path)
    capture.start(_context(tmp_path), "synthetic")
    capture.feed_health([SimpleNamespace(name="fake")], [{"feed_name": "fake", "error": None}])
    rows = [{"id": "synthetic-article", "tier": "T1", "fetched_at": FINISHED}]
    capture.enrichment_saved("synthetic-article", FINISHED, "T1")
    capture.before_cap(rows, "2026-12-17", 15, {"synthetic-article"}, {}, lambda _: 0)
    capture.after_cap(rows)
    capture.briefing(["synthetic-article"], "generated")
    with pytest.raises(ValueError, match="decision evidence"):
        capture.finish(COUNTS | {"new": 1, "fetched": 1, "enriched": 1}, FINISHED)
    assert not list(tmp_path.iterdir())


def test_rejects_wrong_scheduled_hour(tmp_path):
    scheduled = SCHEDULED.replace(hour=13)
    with pytest.raises(ValueError, match="06:00 Pacific"):
        _capture(tmp_path, scheduled).start(_context(tmp_path), "synthetic")


def test_partial_feed_health_and_all_feeds_failed(tmp_path):
    capture = _capture(tmp_path)
    capture.start(_context(tmp_path), "synthetic")
    feeds = [SimpleNamespace(name="fake"), SimpleNamespace(name="offline")]
    with pytest.raises(ValueError, match="missing"):
        capture.feed_health(feeds, [{"feed_name": "fake", "error": None}])
    with pytest.raises(ValueError, match="all configured feeds"):
        capture.feed_health(feeds, [
            {"feed_name": "fake", "error": "synthetic outage"},
            {"feed_name": "offline", "error": "synthetic outage"},
        ])
    capture.feed_health(feeds, [
        {"feed_name": "fake", "error": None},
        {"feed_name": "offline", "error": "synthetic outage"},
    ])
    capture.empty()
    capture.finish(COUNTS, FINISHED)
    raw = (tmp_path / "synthetic.json").read_text(encoding="utf-8")
    assert "synthetic outage" not in raw
    assert '"feed_health": {"configured": 2, "errors": 1}' in raw


@pytest.mark.parametrize("returned_tier", [None, "T2"])
def test_omitted_or_changed_success_rejects_manifest(tmp_path, returned_tier):
    capture = _capture(tmp_path)
    capture.start(_context(tmp_path), "synthetic")
    capture.feed_health([SimpleNamespace(name="fake")], [{"feed_name": "fake", "error": None}])
    capture.evidence("synthetic-article", "Synthetic title", "Synthetic body")
    capture.enrichment_saved("synthetic-article", FINISHED, "T1")
    rows = []
    if returned_tier:
        rows.append({"id": "synthetic-article", "tier": returned_tier, "fetched_at": FINISHED})
    capture.before_cap(rows, "2026-12-17", 15, {"synthetic-article"}, {}, lambda _: 0)
    capture.after_cap(rows)
    capture.briefing([], "skipped_no_stories")
    with pytest.raises(ValueError, match="differs from successful enrichment writes"):
        capture.finish(COUNTS | {"new": 1, "fetched": 1, "enriched": 1}, FINISHED)
    assert not list(tmp_path.iterdir())


def test_noise_and_prior_day_successes_are_counted_and_excluded(tmp_path):
    capture = _capture(tmp_path)
    capture.start(_context(tmp_path), "synthetic")
    capture.feed_health([SimpleNamespace(name="fake")], [{"feed_name": "fake", "error": None}])
    capture.enrichment_saved("synthetic-noise", FINISHED, "NOISE")
    capture.enrichment_saved("synthetic-backlog", "2026-12-16T13:05:00+00:00", "T1")
    capture.unavailable("synthetic-prefilter", "prefiltered")
    capture.before_cap([], "2026-12-17", 15, set(), {}, lambda _: 0)
    capture.after_cap([])
    capture.briefing([], "skipped_no_stories")
    counts = COUNTS | {"new": 2, "fetched": 2, "enriched": 3, "noise_prefiltered": 1}
    capture.finish(counts, FINISHED)
    data = json.loads((tmp_path / "synthetic.json").read_text(encoding="utf-8"))["manifest"]
    assert data["before_cap"] == []
    assert data["excluded_noise_successes"] == 1
    assert data["excluded_earlier_day_successes"] == 1


@pytest.mark.parametrize("start", ["2026-12-17T13:59:59+00:00", "2026-12-17T14:30:00+00:00"])
def test_rejects_start_outside_capture_window(tmp_path, start):
    ctx = _context(tmp_path)
    ctx.started_at = start
    with pytest.raises(ValueError, match="invalid edition timestamps"):
        _capture(tmp_path).start(ctx, "synthetic")
    assert not list(tmp_path.iterdir())


def test_rejects_template_changed_after_admission(tmp_path):
    ctx = _context(tmp_path)
    template = tmp_path / "template.md"
    template.write_text("Synthetic approved template", encoding="utf-8")
    ctx.cfg.prompts.enrichment = str(template)
    ctx.prompt_hash = capture_template_sha256(ctx.cfg)[:12]
    capture = _capture(tmp_path, cfg=ctx.cfg)
    template.write_text("Synthetic replacement template", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected prompt template"):
        capture.start(ctx, "synthetic")
