from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from harvester.audit_capture import AuditCapture
from harvester.config import ProfileConfig
from harvester.enrich.prompts import PROMPT_VERSION, prompt_template_hash
from harvester.store.db import Database

log = logging.getLogger(__name__)


def _new_counts() -> dict[str, int]:
    return {
        "fetched": 0, "new": 0, "enriched": 0, "failed": 0,
        "failed_extract": 0, "failed_llm": 0, "noise_prefiltered": 0,
    }


@dataclass
class RunContext:
    """State shared by every stage of one pipeline run."""

    cfg: ProfileConfig
    db: Database
    run_id: str
    started_at: str
    prompt_hash: str
    counts: dict[str, int] = field(default_factory=_new_counts)

    audit: AuditCapture | None = None

    def capture(self, event: str, *args) -> None:
        if self.audit is not None and not self.audit.failed:
            try:
                getattr(self.audit, event)(*args)
            except OSError:
                self.invalidate_capture("storage_check")
            except Exception:
                self.invalidate_capture()

    def invalidate_capture(self, code: str = "capture_invalid") -> None:
        if self.audit is not None:
            self.audit.invalidate(code)

    @classmethod
    def start(cls, cfg: ProfileConfig) -> RunContext:
        run_id = uuid.uuid4().hex[:8]
        started_at = datetime.now(UTC).isoformat()
        prompt_hash = prompt_template_hash(cfg)
        log.info(
            "run_start run_id=%s profile=%s prompt_version=%s prompt_hash=%s",
            run_id, cfg.profile, PROMPT_VERSION, prompt_hash,
        )
        db = Database.from_config(cfg)
        db.init_schema()
        return cls(cfg=cfg, db=db, run_id=run_id, started_at=started_at, prompt_hash=prompt_hash)
