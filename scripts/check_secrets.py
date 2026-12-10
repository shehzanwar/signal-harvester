"""Refuse to commit anything that looks like a key.

Usage: python scripts/check_secrets.py          # staged changes (the git hook)
       python scripts/check_secrets.py --all    # every tracked file (CI)

Enable the hook once per clone: git config core.hooksPath .githooks
"""
from __future__ import annotations

import re
import subprocess
import sys

# Names whose value must never be committed.
_NAMES = (
    r"CLOUDFLARE_API_TOKEN|CLOUDFLARE_ACCOUNT_ID|CF_ACCESS_CLIENT_ID|CF_ACCESS_CLIENT_SECRET|"
    r"CF_ACCESS_AUD|CF_D1_DATABASE_ID|[A-Z_]*API_KEY|[A-Z_]*TOKEN|[A-Z_]*SECRET|[A-Z_]*PASSWORD|"
    r"DISCORD_BRIEFING_WEBHOOK_URL|NTFY_TOPIC"
)
PATTERNS = {
    "a value assigned to a secret": re.compile(
        rf"\b(?:{_NAMES})[ \t]*[=:][ \t]*[\"']?[A-Za-z0-9_\-./:]{{12,}}[\"']?[ \t]*$"
    ),
    "a Cloudflare Access client id": re.compile(r"\b[0-9a-f]{32}\.access\b"),
    "a GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "a Discord webhook": re.compile(r"discord(?:app)?\.com/api/webhooks/\d+/[\w-]{20,}"),
    "an AWS key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "a private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
# GitHub Actions expressions and code that reads a variable are not values.
_NOT_A_VALUE = re.compile(r"\$\{\{|\$\(|os\.environ|process\.env|secrets\.|env\.")


def find(lines: list[tuple[str, int, str]]) -> list[str]:
    found = []
    for path, number, line in lines:
        if _NOT_A_VALUE.search(line):
            continue
        for what, pattern in PATTERNS.items():
            if pattern.search(line):
                # Say where and what, never the value itself.
                found.append(f"{path}:{number}: looks like {what}")
                break
    return found


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=True,
    ).stdout


def staged_lines() -> list[tuple[str, int, str]]:
    lines, path, number = [], "", 0
    for line in _git("diff", "--cached", "--unified=0", "--no-color").splitlines():
        if line.startswith("+++ "):
            path = line[6:]
        elif line.startswith("@@"):
            number = int(re.search(r"\+(\d+)", line).group(1))  # type: ignore[union-attr]
        elif line.startswith("+"):
            lines.append((path, number, line[1:]))
            number += 1
    return lines


def tracked_lines() -> list[tuple[str, int, str]]:
    lines = []
    for path in _git("ls-files").splitlines():
        try:
            with open(path, encoding="utf-8") as fh:
                lines += [(path, n, line.rstrip("\n")) for n, line in enumerate(fh, 1)]
        except (UnicodeDecodeError, OSError):
            continue
    return lines


def main() -> int:
    found = find(tracked_lines() if "--all" in sys.argv else staged_lines())
    if found:
        print("Possible secrets:\n  " + "\n  ".join(found))
        print("Move the value to .env (git-ignored).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
