"""`doctor`: what is ready and what is not, with one plain fix for each problem.

Read only. The output is meant to be pasted into a public issue, so it never shows
keys, user names, full folders, follows or the names of feeds a person added.
"""
from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import feedparser
import httpx

from harvester import settings
from harvester.config import FeedConfig, ProfileConfig
from harvester.enrich.client import EnrichmentClient

# The request name the pipeline reads feeds with, so doctor sees what a run would.
from harvester.sources.rss import _HEADERS as _FEED_HEADERS

_REPOSITORY = Path(__file__).resolve().parent.parent
_FEED_TIMEOUT = 20.0
# The model with its working memory; only a 12 GB card has been tested.
_CARD_MB, _FREE_MB = 11_000, 8_000

_STORY = {
    "id": "doctor",
    "title": "City council approves new bus lanes",
    "feed_name": "Doctor",
    "url": "https://example.com/bus-lanes",
    "published_at": "2026-01-01T09:00:00+00:00",
    "extracted_text": (
        "The city council voted 7 to 2 on Tuesday to add bus lanes on Main Street. "
        "Work is due to start in the spring and take about four months. Shop owners "
        "asked for the parking spaces on side streets to be kept, and the council agreed."
    ),
}


@dataclass
class Report:
    problems: int = 0
    lines: list[str] = field(default_factory=list)

    def ok(self, text: str) -> None:
        self.lines.append(f"  OK    {text}")

    def note(self, text: str) -> None:
        self.lines.append(f"  --    {text}")

    def warn(self, text: str, fix: str) -> None:
        self.lines.append(f"  CHECK {text}\n        Fix: {fix}")

    def fail(self, text: str, fix: str) -> None:
        self.problems += 1
        self.lines.append(f"  FIX   {text}\n        Fix: {fix}")


def scrub(text: str) -> str:
    """Take the home folder, the project folder and the user name out of `text`."""
    for folder, short in ((_REPOSITORY, "."), (Path.home(), "~")):
        for form in (str(folder), folder.as_posix()):
            text = re.sub(re.escape(form), short, text, flags=re.IGNORECASE)
    try:
        user = getpass.getuser()
    except (OSError, KeyError, ImportError):
        user = ""
    if len(user) > 2:
        text = re.sub(rf"(?<![A-Za-z]){re.escape(user)}(?![A-Za-z])", "<user>", text,
                      flags=re.IGNORECASE)
    return text


def _programs(r: Report) -> None:
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    if sys.version_info >= (3, 12):  # noqa: UP036 (an older Python can still get here)
        r.ok(f"Python {version}")
    else:
        r.fail(f"Python {version} is too old.", "Install Python 3.12 or newer from python.org.")

    built = (_REPOSITORY / "frontend" / "dist" / "index.html").is_file()
    node = shutil.which("node")
    found = _output([node, "--version"]) if node else ""
    major = int(m.group(1)) if (m := re.match(r"v(\d+)", found)) else 0
    if major >= 22:
        r.ok(f"Node.js {found.strip()}")
    elif built:
        r.note("Node.js 22 is not here. The dashboard is already built, so it isn't needed now.")
    else:
        r.fail("Node.js 22 or newer is not installed.", "Install it from nodejs.org.")
    if built:
        r.ok("Dashboard is built.")
    else:
        r.fail("The dashboard is not built.", "Run: cd frontend && npm ci && npm run build && cd ..")


def _output(command: list[str]) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=20, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _settings(r: Report, path: str) -> ProfileConfig | None:
    if not (_here() / "prompts" / "enrichment.md").is_file():
        r.fail("This is not the project folder.", "Open the signal-harvester folder and run it there.")
        return None
    name = Path(path).name
    try:
        cfg = settings.load_config(path)
    except settings.SettingsError as exc:
        r.fail(str(exc), "Correct that line in your settings file.")
        return None
    except Exception:
        r.fail(f"{name} could not be loaded.", "Run: python -m harvester validate-config")
        return None
    if cfg.personal is not None:
        packs = ", ".join(n.label for n in cfg.niches.values()) or "none"
        r.ok(f"Settings: {name}. Packs: {packs}. {len(cfg.feeds)} feeds, "
             f"{len(cfg.follows)} follows.")
    elif Path(path).as_posix() == settings.DEFAULT_PROFILE:
        r.warn("You are using the author's own profile, with their teams and topics.",
               "Copy configs/my-settings.example.yaml to configs/my-settings.yaml and edit it.")
    else:
        r.ok(f"Settings: a profile with {len(cfg.feeds)} feeds.")
    return cfg


def _here() -> Path:
    return Path.cwd()


def _model(r: Report, cfg: ProfileConfig) -> bool:
    host = urlsplit(cfg.llm.base_url).hostname or ""
    local = host in ("127.0.0.1", "localhost", "::1")
    where = cfg.llm.base_url if local else "the address in your settings"
    client = EnrichmentClient(cfg)
    if not client.health_check():
        r.fail(f"The model server is not answering at {scrub(where)}.",
               "Start llama-server as in docs/setup.md and leave its window open.")
        return False
    r.ok(f"Model server answers at {where}.")
    started = time.monotonic()
    try:
        result = client.enrich(dict(_STORY), cfg)
    except Exception:
        r.fail("The model did not return a usable answer for a made-up story.",
               "Start llama-server with the Qwen3-8B model and the options in docs/setup.md.")
        return True
    secs = time.monotonic() - started
    r.ok(f"The model sorted a made-up story ({result['tier']}) in {secs:.0f} second(s).")
    if secs > 30:
        r.warn("That is very slow for one story.",
               "Check that llama-server runs on the graphics card (docs/llamacpp-backend.md).")
    return True


def _card(r: Report, model_running: bool) -> None:
    tool = shutil.which("nvidia-smi")
    rows = _output([tool, "--query-gpu=name,memory.total,memory.free",
                    "--format=csv,noheader,nounits"]) if tool else ""
    if not rows.strip():
        r.note("No NVIDIA card found (no nvidia-smi). Other cards and no card are untested.")
        return
    for row in rows.strip().splitlines():
        try:
            name, total, free = (part.strip() for part in row.rsplit(",", 2))
            total_mb, free_mb = int(total), int(free)
        except ValueError:
            continue
        text = f"Graphics card: {name}, {total_mb / 1024:.0f} GB, {free_mb / 1024:.1f} GB free."
        if total_mb < _CARD_MB:
            r.warn(text, "Only a 12 GB card has been tested. A smaller one may be slow or fail.")
        elif free_mb < _FREE_MB and not model_running:
            r.warn(text, "Close games and other programs that use the card before starting llama-server.")
        else:
            r.ok(text)


def _feed_problem(feed: FeedConfig) -> str | None:
    try:
        resp = httpx.get(feed.url, headers=_FEED_HEADERS, timeout=_FEED_TIMEOUT, follow_redirects=True)
    except httpx.HTTPError:
        return "no answer"
    if resp.status_code >= 400:
        return f"error {resp.status_code}"
    parsed = feedparser.parse(resp.content)
    return "not a feed" if parsed.bozo and not parsed.entries else None


def _feeds(r: Report, cfg: ProfileConfig) -> None:
    # Reddit allows about one read a minute, which the daily run waits for.
    checked = [f for f in cfg.feeds if "reddit.com" not in f.url]
    with ThreadPoolExecutor(max_workers=8) as pool:
        problems = [(f, p) for f, p in zip(checked, pool.map(_feed_problem, checked), strict=True) if p]
    if not problems:
        r.ok(f"All {len(checked)} feeds answer.")
        return
    if checked and len(problems) == len(checked):
        r.fail("No feed answers.", "Check your internet connection, then run doctor again.")
        return
    packs = cfg.personal.feed_packs if cfg.personal else {}
    extra = [f.name for f in cfg.feeds if packs.get(f.name) == "extra"]
    for feed, problem in problems:
        name = (f"Your extra feed number {extra.index(feed.name) + 1}"
                if feed.name in extra else f'Feed "{feed.name}"')
        r.warn(f"{name}: {problem}.",
               "Try again later. If it stays broken, check the address or remove the feed.")
    r.note(f"{len(checked) - len(problems)} of {len(checked)} feeds answer.")


def _folder(r: Report, cfg: ProfileConfig) -> None:
    root = Path(cfg.output.root).resolve()
    existing = next(p for p in (root, *root.parents) if p.exists())
    shown = root.relative_to(_REPOSITORY).as_posix() if root.is_relative_to(_REPOSITORY) else (
        "the folder in your settings")
    if not existing.is_dir() or not os.access(existing, os.W_OK):
        r.fail(f"Stories can't be saved to {shown}.", "Give your user account write access to it.")
        return
    free = shutil.disk_usage(existing).free / 1024**3
    if free < 1:
        r.fail(f"Less than 1 GB free where stories are saved ({shown}).", "Free some disk space.")
    else:
        r.ok(f"Stories are saved to {shown} ({free:.0f} GB free).")


def _extras(r: Report, cfg: ProfileConfig) -> None:
    def state(*names: str) -> str:
        return "set up" if all(os.environ.get(n, "").strip() for n in names) else "not set up"

    r.note(f"Discord message: {state('DISCORD_BRIEFING_WEBHOOK_URL')}")
    r.note(f"Phone alerts (ntfy): {state('NTFY_TOPIC')}")
    r.note(f"Nightly backup folder: {state('SH_BACKUP_DIR')}")
    r.note(f"Private site: {state('CF_PAGES_PROJECT')}")
    r.note(f"Football scores: {state('FOOTBALL_DATA_API_KEY')}")
    r.note(f"NBA and NFL scores: {state('BALLDONTLIE_API_KEY')}")
    r.note(f"Trakt film and TV taste: {state('TRAKT_CLIENT_ID')}")
    if not cfg.agent_briefing.enabled:
        r.note("Morning briefing file: off")
        return
    own = cfg.personal.briefing_folder if cfg.personal else ""
    folder = own or os.environ.get("SH_BRIEFING_DIR", "").strip()
    if not folder:
        r.note("Morning briefing file: on, kept inside the project folder only")
    elif Path(folder).is_dir():
        r.ok("Morning briefing file: on, and its folder is there.")
    else:
        setting = "your settings file" if own else "SH_BRIEFING_DIR in .env"
        r.fail("Morning briefing: the folder is not there.", f"Create it, or correct it in {setting}.")


def run(path: str) -> int:
    """Print the report. Returns 1 if something needs fixing."""
    r = Report()
    print("Checking. This takes up to a minute.\n", flush=True)
    _programs(r)
    cfg = _settings(r, path)
    running = _model(r, cfg) if cfg else False
    _card(r, running)
    if cfg:
        _feeds(r, cfg)
        _folder(r, cfg)
        _extras(r, cfg)
    print(scrub("\n".join(r.lines)))
    print(f"\n{r.problems} thing(s) to fix." if r.problems else "\nNothing to fix.")
    print("This report has no keys, user names or private folders, so you can post it.")
    return 1 if r.problems else 0
