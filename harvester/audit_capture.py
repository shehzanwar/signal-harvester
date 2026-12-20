"""Explicitly injected, single-run capture for an offline Step 6.1 audit."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from collections import Counter
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from harvester.enrich.prompts import _read_template
from harvester.notify import notify

if TYPE_CHECKING:
    from harvester.config import ProfileConfig

log = logging.getLogger(__name__)

AUDIT_SCHEMA_VERSION = 2
_CAPTURE_SETTINGS = {
    "profile",
    "schedule",
    "feeds",
    "max_articles_per_feed",
    "watch_topics",
    "sentiment_target",
    "tiers",
    "llm",
    "prompts",
    "niches",
    "taste",
    "t1_daily_cap",
    "paywalled_domains",
    "libraries",
    "embeddings",
    "retention",
}


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode("utf-8")


def _hash(value):
    return hashlib.sha256(_encode(value)).hexdigest()


def capture_config_sha256(cfg: ProfileConfig) -> str:
    """Hash the effective settings covered by the scheduled pilot."""
    return _hash(cfg.model_dump(mode="json", include=_CAPTURE_SETTINGS))


def capture_template_sha256(cfg: ProfileConfig) -> str:
    template = _read_template(cfg).replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(template.encode("utf-8")).hexdigest()


def report_audit_failure(logger: logging.Logger, event: str, code: str) -> None:
    logger.error("%s reason=%s", event, code)
    with suppress(Exception):
        notify("T1 audit", code)


class AuditCapture:
    """One scheduled edition. The caller supplies a pre-existing private directory."""

    def __init__(
        self, directory: Path, *, scheduled_at: datetime, claimed_at: datetime,
        code_sha256: str, config_sha256: str, template_sha256: str,
    ):
        self.directory = Path(directory)
        self.scheduled_at = scheduled_at
        self.claimed_at = claimed_at
        self.code_sha256 = code_sha256
        self.config_sha256 = config_sha256
        self.template_sha256 = template_sha256
        self.data = None
        self.failed = False
        self._evidence: dict[str, dict[str, object]] = {}
        self._unavailable: dict[str, str] = {}
        self._saved: dict[str, tuple[str, str]] = {}
        self._lock = Lock()

    def invalidate(self, code: str) -> None:
        with self._lock:
            if self.failed:
                return
            self.failed = True
        report_audit_failure(log, "audit_capture_invalid", code)

    def start(self, ctx, prompt_version):
        if self.data is not None:
            raise ValueError("capture already used")
        if self.scheduled_at.utcoffset() is None:
            raise ValueError("schedule needs an explicit time zone")
        scheduled = self.scheduled_at.astimezone(ZoneInfo("America/Los_Angeles"))
        if (scheduled.hour, scheduled.minute, scheduled.second, scheduled.microsecond) != (6, 0, 0, 0):
            raise ValueError("expected the 06:00 Pacific edition")
        if not re.fullmatch("[0-9a-f]{64}", self.code_sha256):
            raise ValueError("invalid code hash")
        started = datetime.fromisoformat(ctx.started_at)
        if started.utcoffset() is None or self.claimed_at.utcoffset() is None:
            raise ValueError("edition timestamps need explicit time zones")
        scheduled_utc = self.scheduled_at.astimezone(UTC)
        if not scheduled_utc <= self.claimed_at <= started < scheduled_utc + timedelta(minutes=30):
            raise ValueError("invalid edition timestamps")
        if capture_config_sha256(ctx.cfg) != self.config_sha256:
            raise ValueError("unexpected capture settings")
        if (capture_template_sha256(ctx.cfg) != self.template_sha256
                or ctx.prompt_hash != self.template_sha256[:12]):
            raise ValueError("unexpected prompt template")
        if not re.fullmatch("[a-zA-Z0-9_-]+", ctx.run_id):
            raise ValueError("invalid run ID")
        directory = self.directory.resolve(strict=True)
        if not directory.is_dir():
            raise ValueError("capture destination must be a directory")
        for public_root in (ctx.cfg.output.root, ctx.cfg.output.obsidian_vault):
            if public_root and directory.is_relative_to(Path(public_root).resolve()):
                raise ValueError("capture destination overlaps a publication root")
        self.directory = directory
        self.data = {
            "schema_version": AUDIT_SCHEMA_VERSION,
            "run_id": ctx.run_id,
            "profile": ctx.cfg.profile,
            "started_at": ctx.started_at,
            "scheduled_at": scheduled_utc.isoformat(),
            "claimed_at": self.claimed_at.astimezone(UTC).isoformat(),
            "edition_date": scheduled.date().isoformat(),
            "code_sha256": self.code_sha256,
            "config_sha256": self.config_sha256,
            "prompt_template_hash": ctx.prompt_hash,
            "template_sha256": self.template_sha256,
            "prompt_version": prompt_version,
        }

    def feed_health(self, feeds, rows):
        expected = Counter(feed.name for feed in feeds)
        reported = Counter(row["feed_name"] for row in rows)
        if not expected or expected != reported:
            raise ValueError("missing or inconsistent feed health")
        errors = sum(row["error"] is not None for row in rows)
        if errors == len(rows):
            raise ValueError("all configured feeds failed")
        self.data["feed_health"] = {"configured": len(rows), "errors": errors}

    def evidence(self, article_id, title, body):
        value = {"title": title, "body": body}
        with self._lock:
            if article_id in self._evidence:
                raise ValueError("duplicate inference input")
            self._evidence[article_id] = {"source": value, "sha256": _hash(value)}

    def enrichment_saved(self, article_id: str, fetched_at: str, tier: str) -> None:
        if not isinstance(fetched_at, str) or tier not in {"T1", "T2", "T3", "NOISE"}:
            raise ValueError("incomplete successful enrichment")
        with self._lock:
            if article_id in self._saved:
                raise ValueError("duplicate successful enrichment")
            self._saved[article_id] = (fetched_at, tier)

    def unavailable(self, article_id, reason):
        if article_id in self._unavailable:
            raise ValueError("duplicate unavailable article")
        self._unavailable[article_id] = reason

    def before_cap(self, rows, cutoff, cap, new_ids, fresh_scores, rank_score):
        if "before_cap" in self.data:
            raise ValueError("duplicate decision population")
        clusters = Counter(a.get("cluster_id") or a["id"] for a in rows if a["tier"] == "T1")
        self.data["query_fetched_at_gte_utc"] = cutoff
        self.data["cap"] = cap
        self.data["before_cap"] = []
        for row in rows:
            article_id = row["id"]
            size = clusters[row.get("cluster_id") or article_id] if row["tier"] == "T1" else None
            self.data["before_cap"].append({
                "article_id": article_id,
                "fetched_at": row["fetched_at"],
                "tier": row["tier"],
                "cluster_id": row.get("cluster_id"),
                "t1_cluster_size": size,
                "social_score": row.get("social_score"),
                "fresh_score": fresh_scores.get(article_id),
                "new_this_run": article_id in new_ids,
                "already_demoted": bool(row.get("demoted_from_t1")),
                "rank_score": rank_score({**row, "cluster_size": size}) if size else None,
                "evidence": self._evidence.get(article_id),
            })

    def after_cap(self, rows):
        before = self.data["before_cap"]
        self.data["after_cap"] = [
            {
                "article_id": row["id"],
                "tier": row["tier"],
                "demoted_this_run": old["tier"] == "T1" and row["tier"] == "T2",
                "alert_eligible": row["tier"] == "T1" and old["new_this_run"]
                and (old["fresh_score"] or 0) > 500,
            }
            for row, old in zip(rows, before, strict=True)
        ]

    def briefing(self, ids, status, previous_headlines=()):
        self.data["briefing"] = {
            "article_ids": list(ids), "status": status,
            "previous_headlines": list(previous_headlines),
        }

    def empty(self):
        self.data.update(query_fetched_at_gte_utc=None, cap=None, before_cap=[], after_cap=[])
        self.briefing([], "skipped_no_new")

    def _reconcile_saved(self, counts, cutoff, finished, before):
        if len(self._saved) + counts["noise_prefiltered"] != counts["enriched"]:
            raise ValueError("successful enrichment count mismatch")
        if counts["new"] == 0 and counts["enriched"]:
            raise ValueError("unexpected enrichment in an empty edition")
        noise_count = earlier_day_count = 0
        expected = {}
        for article_id, (fetched_at, tier) in self._saved.items():
            fetched = datetime.fromisoformat(fetched_at)
            if fetched.utcoffset() != UTC.utcoffset(None) or fetched > finished:
                raise ValueError("invalid successful enrichment fetch timestamp")
            if tier == "NOISE":
                noise_count += 1
            elif fetched.date().isoformat() < cutoff:
                earlier_day_count += 1
            else:
                expected[article_id] = (fetched_at, tier)
        actual = {row["article_id"]: (row["fetched_at"], row["tier"]) for row in before}
        if actual != expected:
            raise ValueError("pre-cap population differs from successful enrichment writes")
        return noise_count, earlier_day_count

    def _reconcile(self, counts, finished_at):
        data = self.data
        started = datetime.fromisoformat(data["started_at"])
        finished = datetime.fromisoformat(finished_at)
        if finished.utcoffset() is None or finished < started:
            raise ValueError("invalid edition timestamps")
        if (any(type(count) is not int or count < 0 for count in counts.values())
                or counts["new"] > counts["fetched"]
                or counts["failed"] != counts["failed_llm"]
                or counts["noise_prefiltered"] > counts["enriched"]):
            raise ValueError("invalid stage counts")
        unavailable_counts = Counter(self._unavailable.values())
        for status, total in (
            ("failed_extract", counts["failed_extract"]),
            ("failed_llm", counts["failed_llm"]),
            ("prefiltered", counts["noise_prefiltered"]),
        ):
            if unavailable_counts[status] != total:
                raise ValueError("unavailable evidence counts mismatch")
        if "feed_health" not in data:
            raise ValueError("missing feed health")
        before, after = data["before_cap"], data["after_cap"]
        ids = [row["article_id"] for row in before]
        if len(ids) != len(set(ids)) or ids != [row["article_id"] for row in after]:
            raise ValueError("decision population mismatch")
        cutoff = data["query_fetched_at_gte_utc"]
        if counts["new"] > 0 and cutoff != started.date().isoformat():
            raise ValueError("decision query used a different UTC day")
        if counts["new"] == 0 and (ids or cutoff is not None):
            raise ValueError("unexpected decision population")
        noise_count, earlier_day_count = self._reconcile_saved(counts, cutoff, finished, before)
        t1 = [row for row in before if row["tier"] == "T1"]
        t1.sort(key=lambda row: row["rank_score"], reverse=True)
        demoted = {row["article_id"] for row in t1[data["cap"]:]} if t1 else set()
        for old, new in zip(before, after, strict=True):
            fetched = datetime.fromisoformat(old["fetched_at"])
            if (fetched.utcoffset() != UTC.utcoffset(None)
                    or not datetime.fromisoformat(cutoff).replace(tzinfo=UTC) <= fetched <= finished):
                raise ValueError("article outside decision query window")
            expected_tier = "T2" if old["article_id"] in demoted else old["tier"]
            if new["tier"] != expected_tier or expected_tier not in {"T1", "T2", "T3"}:
                raise ValueError("cap result mismatch")
            evidence = old["evidence"]
            if evidence is None or evidence["sha256"] != _hash(evidence["source"]):
                raise ValueError("missing or inconsistent decision evidence")
        briefing_ids = data["briefing"]["article_ids"]
        if len(briefing_ids) != len(set(briefing_ids)) or set(briefing_ids) - set(ids):
            raise ValueError("briefing membership mismatch")
        return noise_count, earlier_day_count

    def finish(self, counts, finished_at):
        noise_count, earlier_day_count = self._reconcile(counts, finished_at)
        data = self.data
        data.update(
            finished_at=finished_at, stage_counts=dict(counts), run_complete=True,
            unavailable_evidence=dict(self._unavailable),
            excluded_noise_successes=noise_count,
            excluded_earlier_day_successes=earlier_day_count,
        )
        envelope = {"manifest": data, "manifest_sha256": _hash(data)}
        destination = self.directory / f'{data["run_id"]}.json'
        fd, temp_name = tempfile.mkstemp(dir=self.directory, prefix=".capture-")
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(_encode(envelope) + b"\n")
                output.flush()
                os.fsync(output.fileno())
            os.link(temp_name, destination)
        finally:
            os.unlink(temp_name)
