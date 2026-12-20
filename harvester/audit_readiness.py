"""Read-only readiness check for the daily publisher's active T1 audit plan."""
from __future__ import annotations

import argparse
import os
from datetime import date
from pathlib import Path
from typing import NoReturn

from harvester.__main__ import _load_dotenv
from harvester.audit_schedule import active_plan_readiness
from harvester.config import load_profile

_CHECKOUT = Path(__file__).resolve().parent.parent
_PROFILE = Path("configs/profiles/daily-briefing.yaml")
_ACTIVE_PLAN = Path("SignalHarvester/T1Audit/Plan/pilot-active.json")


class _ReadinessParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(2, "audit_readiness reason=invalid_arguments\n")


def main() -> int:
    parser = _ReadinessParser(description=__doc__)
    parser.add_argument("--first", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="Independently approved first edition date")
    parser.add_argument("--directory", required=True, type=Path, metavar="ABSOLUTE_PATH",
                        help="Independently approved, empty capture directory")
    args = parser.parse_args()

    # publish.cmd selects the plan before Python loads .env and runs from the checkout.
    local_app_data = Path(os.environ.get("LOCALAPPDATA", ""))
    reason = "missing_plan"
    if local_app_data.is_absolute():
        try:
            os.chdir(_CHECKOUT)
            _load_dotenv()
            cfg = load_profile(_PROFILE)
            reason = active_plan_readiness(
                cfg, local_app_data / _ACTIVE_PLAN,
                expected_first=args.first, expected_directory=args.directory,
            )
        except Exception:
            reason = "bad_profile"

    print(f"audit_readiness reason={reason}")
    return int(reason != "ready")


if __name__ == "__main__":
    raise SystemExit(main())
