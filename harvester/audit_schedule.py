"""Explicit scheduling and a permanent daily claim for prospective audits."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from harvester.audit_capture import AuditCapture
from harvester.audit_storage import check_private
from harvester.config import ProfileConfig
from harvester.enrich.prompts import _read_template

log = logging.getLogger(__name__)
_REPOSITORY = Path(__file__).resolve().parent.parent


def _code_sha256(repository: Path) -> str:
    files = sorted((repository / "harvester").rglob("*.py"), key=lambda p: p.as_posix())
    if not files:
        raise ValueError("missing Harvester source")
    digest = hashlib.sha256()
    for path in files:
        if not path.resolve(strict=True).is_relative_to(repository):
            raise ValueError("source resolves outside checkout")
        name = path.relative_to(repository).as_posix().encode("utf-8")
        content = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        for field in (name, content):
            digest.update(len(field).to_bytes(8, "big"))
            digest.update(field)
    return digest.hexdigest()


def plan_fingerprints(cfg: ProfileConfig) -> dict[str, str]:
    """Return the three pins for the local checkout and effective profile."""
    config = json.dumps(cfg.model_dump(mode="json"), ensure_ascii=False,
                        allow_nan=False, sort_keys=True).encode("utf-8")
    template = _read_template(cfg).replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    return {
        "code_sha256": _code_sha256(_REPOSITORY),
        "config_sha256": hashlib.sha256(config).hexdigest(),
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


def prepare_scheduled_capture(
    cfg: ProfileConfig, plan_path: Path, *, now: datetime | None = None,
) -> AuditCapture | None:
    """Claim a qualifying edition or leave the ordinary run untouched."""
    try:
        if cfg.profile != "daily-briefing" or cfg.schedule.interval != "daily":
            raise ValueError("audit requires the daily briefing profile")
        pacific = ZoneInfo("America/Los_Angeles")
        instant = datetime.now(UTC) if now is None else now
        if instant.utcoffset() is None:
            raise ValueError("audit clock must be timezone-aware")
        local = instant.astimezone(pacific)
        if local.hour != 6 or local.minute >= 30:
            raise ValueError("outside audit window")

        plan_parent = _external_private_directory(plan_path.parent, cfg)
        plan_file = plan_parent / plan_path.name
        if plan_path.is_symlink() or plan_path.suffix.lower() != ".json" or not plan_file.is_file():
            raise ValueError("expected a regular private JSON plan")
        plan = json.loads(plan_file.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_fields)
        fields = {"schema_version", "first_edition", "directory", "code_sha256",
                  "config_sha256", "template_sha256"}
        if not isinstance(plan, dict) or set(plan) != fields or type(plan["schema_version"]) is not int:
            raise ValueError("invalid audit plan schema")
        if plan["schema_version"] != 1:
            raise ValueError("unsupported audit plan schema")
        first = date.fromisoformat(plan["first_edition"])
        if first.isoformat() != plan["first_edition"] or not 0 <= (local.date() - first).days < 7:
            raise ValueError("outside declared editions")
        directory = _external_private_directory(Path(plan["directory"]), cfg)
        pins = plan_fingerprints(cfg)
        if any(plan[key] != value for key, value in pins.items()):
            raise ValueError("audit fingerprint mismatch")

        latest = datetime.now(pacific) if now is None else local
        if latest.date() != local.date() or latest.hour != 6 or latest.minute >= 30:
            raise ValueError("audit window ended before claim")
        scheduled = datetime.combine(local.date(), time(6), pacific)
        capture = AuditCapture(directory, scheduled_at=scheduled, code_sha256=pins["code_sha256"])
        # Exclusive creation is the claim. Leave it in place after all outcomes.
        with (directory / f"{local.date().isoformat()}.claim").open("xb"):
            pass
        return capture
    except Exception as exc:
        log.warning("audit_schedule_skipped reason=%s", type(exc).__name__)
        return None
