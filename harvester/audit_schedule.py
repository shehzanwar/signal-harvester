"""Explicit scheduling and a permanent daily claim for prospective audits."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from harvester.audit_capture import (
    AUDIT_SCHEMA_VERSION,
    AuditCapture,
    capture_config_sha256,
    report_audit_failure,
)
from harvester.audit_storage import check_private
from harvester.config import ProfileConfig
from harvester.enrich.prompts import _read_template

log = logging.getLogger(__name__)
_REPOSITORY = Path(__file__).resolve().parent.parent
# Transitive local source dependencies of pipeline and audit_schedule.
# Configuration is pinned by its effective capture settings.
_CODE_FILES = (
    "harvester/access.py",
    "harvester/audit_capture.py",
    "harvester/audit_schedule.py",
    "harvester/audit_storage.py",
    "harvester/cluster.py",
    "harvester/dates.py",
    "harvester/embed.py",
    "harvester/enrich/client.py",
    "harvester/enrich/prompts.py",
    "harvester/enrich/schemas.py",
    "harvester/enrich/t2_figures.py",
    "harvester/extract.py",
    "harvester/notify.py",
    "harvester/obsidian.py",
    "harvester/pipeline.py",
    "harvester/saves.py",
    "harvester/social.py",
    "harvester/sources/rss.py",
    "harvester/stages/briefing.py",
    "harvester/stages/cluster.py",
    "harvester/stages/context.py",
    "harvester/stages/embed.py",
    "harvester/stages/enrich.py",
    "harvester/stages/export.py",
    "harvester/stages/extract.py",
    "harvester/stages/fetch.py",
    "harvester/stages/finalize.py",
    "harvester/stages/prune.py",
    "harvester/stages/social.py",
    "harvester/store/articles.py",
    "harvester/store/base.py",
    "harvester/store/db.py",
    "harvester/store/embeddings.py",
    "harvester/store/feeds.py",
    "harvester/store/queries.py",
    "harvester/store/retention.py",
    "harvester/store/runs.py",
    "harvester/store/schema.py",
    "harvester/store/signals.py",
    "harvester/store/stats.py",
    "harvester/store/writers.py",
    "harvester/taste.py",
)


def _code_sha256(repository: Path) -> str:
    digest = hashlib.sha256()
    for name in _CODE_FILES:
        path = repository / name
        if not path.resolve(strict=True).is_relative_to(repository):
            raise ValueError("source resolves outside checkout")
        content = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        for field in (name.encode("utf-8"), content):
            digest.update(len(field).to_bytes(8, "big"))
            digest.update(field)
    return digest.hexdigest()


def plan_fingerprints(cfg: ProfileConfig) -> dict[str, str]:
    """Return the three pins for the local checkout and effective profile."""
    template = _read_template(cfg).replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    return {
        "code_sha256": _code_sha256(_REPOSITORY),
        "config_sha256": capture_config_sha256(cfg),
        "template_sha256": hashlib.sha256(template).hexdigest(),
    }


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate plan fields")
    return result


def _external_private_directory(directory: Path, cfg: ProfileConfig) -> Path:
    if not directory.is_absolute():
        raise ValueError("audit directories must be absolute")
    check_private(directory)
    resolved = directory.resolve(strict=True)
    roots = [_REPOSITORY, Path(cfg.output.root)]
    if cfg.output.obsidian_vault:
        roots.append(Path(cfg.output.obsidian_vault))
    if any(resolved.is_relative_to(root.resolve()) for root in roots):
        raise ValueError("audit storage overlaps a checkout or publication root")
    return resolved


def _refuse(code: str) -> None:
    report_audit_failure(log, "audit_schedule_skipped", code)


def prepare_scheduled_capture(
    cfg: ProfileConfig, plan_path: Path, *, now: datetime | None = None,
) -> AuditCapture | None:
    """Claim a qualifying edition or leave the ordinary run untouched."""
    failure = "bad_plan"
    try:
        pacific = ZoneInfo("America/Los_Angeles")
        instant = datetime.now(UTC) if now is None else now
        if instant.utcoffset() is None:
            _refuse("bad_plan")
            return None
        local = instant.astimezone(pacific)

        failure = "storage_check"
        plan_parent = _external_private_directory(plan_path.parent, cfg)
        plan_file = plan_parent / plan_path.name
        if plan_path.is_symlink() or plan_path.suffix.lower() != ".json" or not plan_file.is_file():
            _refuse("bad_plan")
            return None
        contents = plan_file.read_bytes()

        failure = "bad_plan"
        plan = json.loads(contents.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
        if not isinstance(plan, dict) or not isinstance(plan.get("first_edition"), str):
            _refuse("bad_plan")
            return None
        first = date.fromisoformat(plan["first_edition"])
        if first.isoformat() != plan["first_edition"]:
            _refuse("bad_plan")
            return None
        if not 0 <= (local.date() - first).days < 7:
            log.info("audit_schedule_skipped reason=not_pilot_date")
            return None
        if local.hour != 6 or local.minute >= 30:
            _refuse("outside_window")
            return None

        fields = {"schema_version", "first_edition", "directory", "code_sha256",
                  "config_sha256", "template_sha256"}
        if (set(plan) != fields or type(plan["schema_version"]) is not int
                or plan["schema_version"] != AUDIT_SCHEMA_VERSION or not isinstance(plan["directory"], str)):
            _refuse("bad_plan")
            return None
        if cfg.profile != "daily-briefing" or cfg.schedule.interval != "daily":
            _refuse("bad_plan")
            return None

        failure = "storage_check"
        directory = _external_private_directory(Path(plan["directory"]), cfg)
        pins = plan_fingerprints(cfg)
        for key, value in pins.items():
            if plan[key] != value:
                _refuse(f"pin_mismatch:{key.removesuffix('_sha256')}")
                return None

        latest = datetime.now(pacific) if now is None else local
        if latest.date() != local.date() or latest.hour != 6 or latest.minute >= 30:
            _refuse("outside_window")
            return None
        scheduled = datetime.combine(local.date(), time(6), pacific)
        capture = AuditCapture(directory, scheduled_at=scheduled, code_sha256=pins["code_sha256"])
        # Exclusive creation is the claim. Leave it in place after all outcomes.
        try:
            with (directory / f"{local.date().isoformat()}.claim").open("xb"):
                pass
        except FileExistsError:
            _refuse("already_claimed")
            return None
        return capture
    except Exception:
        # An unreadable or malformed plan may hide a scheduled edition.
        _refuse(failure)
        return None
