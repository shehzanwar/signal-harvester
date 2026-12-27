"""Build the private site and upload it straight to Cloudflare Pages.

The private data goes from this PC to Cloudflare and nowhere else. The order is:
export, rebuild the frontend only if its source changed, upload (retried once),
then fetch every address signed out and expect the Access login. An address that
serves anything else gets its deployment replaced and deleted, and an alert.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from harvester import events, previous, related
from harvester.cloudflare_api import Api, CloudflareError, Settings
from harvester.config import ProfileConfig
from harvester.disclosures import cabinet, senate, story_trades, traders
from harvester.export import export_site
from harvester.funds import fetch as funds
from harvester.house.fetch import write_house_trades
from harvester.insiders import fetch as insiders
from harvester.notify import notify
from harvester.personal import load_state, profile_follows
from harvester.scores.fetch import write_scores
from harvester.store.db import Database
from harvester.story_export import write_stories

log = logging.getLogger(__name__)

_REPO = Path(__file__).parent.parent
_CLOUDFLARE = _REPO / "cloudflare"
_FRONTEND = _REPO / "frontend"
_WORK = _REPO / "output" / "private-site"
# Frontend files whose change means the private build is out of date.
_SOURCES = ("src", "public", "index.html", "package-lock.json", "vite.config.ts",
            "tailwind.config.ts", "postcss.config.js", ".env.private")
_COMPATIBILITY_DATE = "2026-11-01"
# Deployments to keep: each one stays reachable at its own address, with its data.
_KEEP_DEPLOYMENTS = 2
# Paths that must never answer without a login.
_CHECK_PATHS = ("/", "/data/meta.json", "/api/taps")
# Free-plan limits; a warning goes out at 80% of any of them.
_LIMITS = {
    "files per upload": 20_000,
    "bytes in the largest file": 25 * 1024 * 1024,
    "D1 database bytes": 500 * 1024 * 1024,
    "Functions requests per day": 100_000,
    "D1 rows read per day": 5_000_000,
    "D1 rows written per day": 100_000,
}
_WARN_AT = 0.8


def _alert(message: str, priority: str = "high") -> None:
    log.error("private_site: %s", message)
    print(f"PRIVATE SITE: {message}")
    notify("Private site", message, priority=priority, tags="warning")


# ── building ──────────────────────────────────────────────────────────────────

def _source_hash(frontend: Path) -> str:
    digest = hashlib.sha256()
    for name in _SOURCES:
        path = frontend / name
        files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        for file in files:
            if file.is_file():
                digest.update(file.relative_to(frontend).as_posix().encode())
                digest.update(file.read_bytes())
    return digest.hexdigest()


def _run(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    done = subprocess.run(
        args, cwd=cwd, env={**os.environ, **(env or {})}, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=900,
    )
    if done.returncode != 0:
        tail = "\n".join((done.stdout + done.stderr).strip().splitlines()[-15:])
        raise CloudflareError(f"{Path(args[0]).name} failed:\n{tail}")


def build_frontend(frontend: Path = _FRONTEND) -> Path:
    """Build dist-private, unless it was already built from the current source."""
    dist = frontend / "dist-private"
    stamp = frontend / "dist-private" / ".source-hash"
    wanted = _source_hash(frontend)
    if stamp.is_file() and stamp.read_text(encoding="utf-8") == wanted:
        print("Frontend unchanged; reusing the last build.")
        return dist
    npm = shutil.which("npm")
    if not npm:
        raise CloudflareError("npm is not on PATH")
    if not (frontend / "node_modules").is_dir():
        _run([npm, "ci"], frontend)
    _run([npm, "run", "build:private"], frontend)
    stamp.write_text(wanted, encoding="utf-8")
    return dist


def _wrangler_config(s: Settings) -> str:
    database = [
        "[[d1_databases]]",
        'binding = "DB"',
        f'database_name = "{s.d1_name}"',
        f'database_id = "{s.d1_id}"',
        "",
    ] if s.d1_id else []
    return "\n".join([
        f'name = "{s.project}"',
        'pages_build_output_dir = "./dist"',
        f'compatibility_date = "{_COMPATIBILITY_DATE}"',
        "",
        "[vars]",
        f'ACCESS_TEAM_DOMAIN = "{s.team_domain}"',
        f'ACCESS_AUD = "{s.access_aud}"',
        "",
        *database,
    ])


def assemble(s: Settings, dist: Path, data: Path | None, work: Path = _WORK) -> Path:
    """The folder wrangler uploads: the build, the data, the Functions and their config.

    With data=None it is a placeholder holding nothing private.
    """
    stage = work / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    if data is None:
        shutil.copytree(_CLOUDFLARE / "placeholder", stage / "dist")
    else:
        shutil.copytree(dist, stage / "dist", ignore=shutil.ignore_patterns(".source-hash"))
        shutil.copytree(data, stage / "dist" / "data")
    # Functions go up with every deployment, the placeholder included: they are
    # what refuses a request that did not come through Access.
    shutil.copytree(_CLOUDFLARE / "functions", stage / "functions")
    (stage / "wrangler.toml").write_text(_wrangler_config(s), encoding="utf-8")
    return stage


def upload_stage(s: Settings, stage: Path) -> None:
    node = shutil.which("node")
    wrangler = _CLOUDFLARE / "node_modules" / "wrangler" / "bin" / "wrangler.js"
    if not node or not wrangler.is_file():
        raise CloudflareError("wrangler is not installed: run `npm ci` in the cloudflare folder")
    _run(
        [node, str(wrangler), "pages", "deploy", "--project-name", s.project,
         "--branch", "main", "--commit-dirty=true"],
        stage,
        env={"CLOUDFLARE_API_TOKEN": s.api_token, "CLOUDFLARE_ACCOUNT_ID": s.account_id,
             "WRANGLER_SEND_METRICS": "false", "CI": "true"},
    )


# ── exposure check ────────────────────────────────────────────────────────────

def is_login_redirect(res: httpx.Response, team_domain: str) -> bool:
    if res.status_code not in (301, 302, 303, 307):
        return False
    target = urlsplit(res.headers.get("location", ""))
    return (target.scheme == "https" and target.hostname == team_domain.lower()
            and target.path.startswith("/cdn-cgi/access/login"))


def check_addresses(
    hosts: list[str], team_domain: str, *, attempts: int = 10, delay: float = 15,
    get: Callable[[str], httpx.Response] | None = None,
) -> tuple[list[str], list[str]]:
    """Ask for each address signed out. Returns (exposed, unreachable) URLs.

    Exposed: the site answered with something other than the Access login. A 200
    counts at once; other answers are retried first, as a new address may still be
    coming up. Unreachable: no answer, or a Cloudflare server error, on every
    try. Nothing was served, so that is not an exposure; a new deployment's
    address can take minutes to accept connections.
    """
    def fetch(url: str) -> httpx.Response:
        return httpx.get(url, follow_redirects=False, timeout=30)

    get = get or fetch
    exposed: list[str] = []
    unreachable: list[str] = []
    waited: set[str] = set()  # hosts already found unreachable: do not wait again
    for host in hosts:
        for path in _CHECK_PATHS:
            url = f"https://{host}{path}"
            if host in waited:
                unreachable.append(url)
                continue
            for attempt in range(1, attempts + 1):
                try:
                    res = get(url)
                except httpx.HTTPError:
                    res = None
                if res is not None and is_login_redirect(res, team_domain):
                    break
                if res is not None and res.status_code == 200:
                    exposed.append(url)
                    break
                if attempt == attempts:
                    if res is None or res.status_code >= 500:
                        unreachable.append(url)
                        waited.add(host)
                    else:
                        exposed.append(url)
                    break
                time.sleep(delay)
    return exposed, unreachable


def _hosts_of(deployment: dict) -> list[str]:
    urls = [deployment.get("url") or "", *(deployment.get("aliases") or [])]
    return [h for u in urls if (h := urlsplit(u).hostname)]


def _all_hosts(api: Api, deployments: list[dict]) -> list[str]:
    hosts = [api.project().get("subdomain") or api.s.host]
    for deployment in deployments:
        hosts += _hosts_of(deployment)
    return list(dict.fromkeys(hosts))


def _contain(s: Settings, api: Api, bad: list[str], work: Path) -> None:
    """Replace the live site with the empty page, then delete what was exposed.

    Cloudflare will not delete the newest deployment, so the placeholder has to
    go up first.
    """
    bad_hosts = {urlsplit(u).hostname for u in bad}
    before = api.deployments()
    try:
        upload_stage(s, assemble(s, _FRONTEND, None, work))
    except CloudflareError as exc:
        _alert(f"Could not upload the empty page over an exposed site: {exc}", "urgent")
    live_host = api.project().get("subdomain")
    for deployment in before:
        # An exposed production address means any older deployment may be too.
        if live_host in bad_hosts or bad_hosts & set(_hosts_of(deployment)):
            try:
                api.delete_deployment(deployment["id"])
            except CloudflareError as exc:
                _alert(f"Could not delete an exposed deployment, delete it by hand: {exc}", "urgent")


def check(settings: Settings | None = None) -> int:
    """Check every current address. Returns a process exit code."""
    s = settings or Settings.from_env()
    if not s.configured or s.missing("team_domain"):
        print("Private site is not configured; nothing to check.")
        return 1
    api = Api(s)
    try:
        hosts = _all_hosts(api, api.deployments())
    except CloudflareError as exc:
        print(f"Could not list the addresses: {exc}")
        return 1
    exposed, unreachable = check_addresses(hosts, s.team_domain)
    for host in hosts:
        if any(urlsplit(u).hostname == host for u in exposed):
            state = "EXPOSED"
        elif any(urlsplit(u).hostname == host for u in unreachable):
            state = "not reachable yet; run this again in a few minutes"
        else:
            state = "asks for login"
        print(f"  {host:<48} {state}")
    return 1 if exposed or unreachable else 0


# ── limits ────────────────────────────────────────────────────────────────────

def _warn_near_limits(usage: dict[str, int]) -> None:
    for name, used in usage.items():
        limit = _LIMITS[name]
        if used >= limit * _WARN_AT:
            _alert(f"{name}: {used:,} of {limit:,} ({used / limit:.0%} of the free plan)")


def _measure(api: Api, stage: Path) -> dict[str, int]:
    files = [p for p in (stage / "dist").rglob("*") if p.is_file()]
    usage = {
        "files per upload": len(files),
        "bytes in the largest file": max((p.stat().st_size for p in files), default=0),
    }
    yesterday = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        if api.s.d1_id:
            usage["D1 database bytes"] = api.d1_size()
        day = api.daily_usage(yesterday)
        usage["Functions requests per day"] = day["requests"]
        usage["D1 rows read per day"] = day["rows_read"]
        usage["D1 rows written per day"] = day["rows_written"]
    except (CloudflareError, KeyError, IndexError, TypeError) as exc:
        print(f"  (could not read Cloudflare usage: {exc})")
    return usage


# ── scores ────────────────────────────────────────────────────────────────────

def _add_scores(cfg: ProfileConfig, data: Path) -> None:
    """Fixtures and scores for the followed teams. Never stops the upload."""
    if not cfg.scores.enabled:
        return
    try:
        state = load_state(Database.from_config(cfg), profile_follows(cfg.follows))
        write_scores(cfg, data, {f.id for f in state.active()})
    except Exception as exc:  # the site goes up with or without scores
        log.warning("private_site: no scores this time: %s", exc)
        print(f"  (no scores this time: {exc})")


def _add_stories(cfg: ProfileConfig, data: Path) -> None:
    """Followed stories: keep their days and add them to the site. Never stops the upload."""
    try:
        write_stories(cfg, data)
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no followed stories this time: %s", exc)
        print(f"  (no followed stories this time: {exc})")


# ── House trades ──────────────────────────────────────────────────────────────

def _add_house_trades(cfg: ProfileConfig, data: Path) -> None:
    """House members' reported trades. Never stops the upload."""
    if not cfg.house_trades.enabled:
        return
    try:
        write_house_trades(cfg, data)
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no House trades this time: %s", exc)
        print(f"  (no House trades this time: {exc})")


# ── Senate and executive-branch trades ────────────────────────────────────────

def _add_disclosures(cfg: ProfileConfig, data: Path) -> None:
    """Senate and executive-branch trades, each behind its own switch. Neither stops the other."""
    sources = (
        ("Senate trades", cfg.senate_trades.enabled, senate.collect, "senate_trades.json"),
        ("Executive-branch trades", cfg.oge_trades.enabled, cabinet.collect, "oge_trades.json"),
    )
    for label, enabled, collect, name in sources:
        if not enabled:
            continue
        try:
            found = collect(cfg)
            (data / name).write_text(
                json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            typed = sum(1 for f in found["filings"] if f["typed"])
            print(f"{label}: {len(found['filings'])} report(s), {typed} typed.")
        except Exception as exc:  # the site goes up with or without them
            log.warning("private_site: no %s this time: %s", label, exc)
            print(f"  (no {label} this time: {exc})")


def _add_top_traders(cfg: ProfileConfig, data: Path) -> None:
    """Totals from what the reads above saved. Never stops the upload."""
    try:
        found = traders.write(cfg, data)
        if found:
            print(f"Top traders: {len(found['people'])} filer(s), totals from {found['from']}.")
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no top traders this time: %s", exc)
        print(f"  (no top traders this time: {exc})")


# ── company insiders and big funds ────────────────────────────────────────────

def _add_insiders(cfg: ProfileConfig, data: Path) -> None:
    """Company insiders' large trades. Never stops the upload."""
    if not cfg.company_insiders.enabled:
        return
    try:
        found = insiders.collect()
        _write_data(data / "insiders.json", found)
        print(f"Company insiders: {len(found['days'])} day(s), up to {found['as_of']}.")
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no insider trades this time: %s", exc)
        print(f"  (no insider trades this time: {exc})")


def _add_story_trades(cfg: ProfileConfig, data: Path) -> None:
    """The trades to show on an opened story, from the files above. Never stops the upload."""
    if not cfg.story_trades.enabled:
        return
    try:
        found = story_trades.write(data)
        if found:
            print(f"Trades on stories: {len(found['stories'])} story(ies).")
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no trades on stories this time: %s", exc)
        print(f"  (no trades on stories this time: {exc})")


def _add_funds(cfg: ProfileConfig, data: Path) -> None:
    """What the named funds changed last quarter. Never stops the upload."""
    if not cfg.big_funds.enabled:
        return
    try:
        named = [funds.Fund(f.name, f.cik, f.compact) for f in cfg.big_funds.funds]
        found = funds.collect(funds=named)
        _write_data(data / "funds.json", found)
        print(f"Big funds: {len(found['funds'])} of {len(named)}.")
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no fund changes this time: %s", exc)
        print(f"  (no fund changes this time: {exc})")


def _add_related(cfg: ProfileConfig, data: Path) -> None:
    """Stories close in meaning to each other and to tapped ones, and one story per event.
    Events are grouped from the vectors and before the lists. Never stops the upload."""
    group = cache(lambda: _add_events(cfg, data))
    if cfg.related.enabled:
        try:
            related.write(cfg, data, group=group)
        except Exception as exc:  # the site goes up with or without them
            log.warning("private_site: no related stories this time: %s", exc)
            print(f"  (no related stories this time: {exc})")
    group()  # if it did not get that far


def _add_events(cfg: ProfileConfig, data: Path) -> None:
    """One story per event, from the vectors related stories makes. Never stops the upload."""
    if not cfg.events.enabled:
        return
    try:
        events.write(cfg, data)
    except Exception as exc:  # the app groups the stories itself, as it did before
        log.warning("private_site: no event list this time: %s", exc)
        print(f"  (no event list this time; the app groups the stories itself: {exc})")


def _add_previous(cfg: ProfileConfig, data: Path) -> None:
    """Older stories that led up to each one. After related stories; never stops the upload."""
    if not cfg.previous.enabled:
        return
    try:
        previous.write(cfg, data)
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no previous coverage this time: %s", exc)
        print(f"  (no previous coverage this time: {exc})")


def _add_older(cfg: ProfileConfig, data: Path) -> None:
    """Deleted stories, for search. After previous coverage, which keeps them; never stops the upload."""
    try:
        found = previous.write_older(cfg, data)
        if found:
            print(f"Search also covers {found} story(ies) the database has deleted.")
    except Exception as exc:  # the site goes up with or without them
        log.warning("private_site: no deleted stories for search this time: %s", exc)
        print(f"  (no deleted stories for search this time: {exc})")


def _write_data(path: Path, found: dict) -> None:
    path.write_text(json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


# ── the daily upload ──────────────────────────────────────────────────────────

def deploy(
    cfg: ProfileConfig, *, placeholder: bool = False, send: bool = True,
    settings: Settings | None = None, work: Path = _WORK, retry_delay: float = 30,
) -> int:
    """Build and upload the private site. Returns a process exit code.

    placeholder=True uploads an empty page. It is how the project is created
    before its login exists, so it needs no Access settings and runs no check.
    """
    s = settings or Settings.from_env()
    if send and not s.configured:
        print("Private site is not set up yet (see docs/private-site.md); skipped.")
        return 0
    missing = s.missing("team_domain", "access_aud", "d1_id")
    if send and missing and not placeholder:
        # Without these the Functions refuse every request, and the exposure
        # check cannot tell a login page from anything else.
        _alert(f"Not uploading: {', '.join(missing)} not set in .env")
        return 1

    started = time.monotonic()
    try:
        data = None
        dist = _FRONTEND / "dist-private"
        if not placeholder:
            export_site(cfg, out_dir=str(work), private=True)
            data = work / "data"
            _add_scores(cfg, data)
            _add_stories(cfg, data)
            _add_house_trades(cfg, data)
            _add_disclosures(cfg, data)
            _add_top_traders(cfg, data)
            _add_insiders(cfg, data)
            _add_story_trades(cfg, data)
            _add_funds(cfg, data)
            _add_related(cfg, data)  # and one story per event
            _add_previous(cfg, data)
            _add_older(cfg, data)
            dist = build_frontend()
        stage = assemble(s, dist, data, work)
        if not send:
            print(f"Built {stage}; nothing uploaded.")
            return 0
        api = Api(s)
        if not placeholder:
            # Never send private data to a site that is not already behind the login.
            hosts = _all_hosts(api, api.deployments())
            exposed, unreachable = check_addresses(hosts, s.team_domain)
            # The main address is listed first and must show the login itself.
            exposed += [u for u in unreachable if urlsplit(u).hostname == hosts[0]]
            if exposed:
                _alert(f"Not uploading: no login seen on {', '.join(exposed)}", "urgent")
                return 1
        for attempt in (1, 2):
            try:
                upload_stage(s, stage)
                break
            except (CloudflareError, subprocess.TimeoutExpired) as exc:
                if attempt == 2:
                    raise
                print(f"Upload failed ({exc}); retrying in {retry_delay:.0f}s...")
                time.sleep(retry_delay)
    except Exception as exc:  # whatever went wrong, the owner hears about it
        _alert(f"Upload failed; the site still shows the previous data. {exc}")
        return 1

    if placeholder:
        print("Empty page uploaded. Set up the Access login, then run private-check.")
        return 0
    try:
        deployments = api.deployments()
        for old in deployments[_KEEP_DEPLOYMENTS:]:
            api.delete_deployment(old["id"])
        bad, unreachable = check_addresses(
            _all_hosts(api, deployments[:_KEEP_DEPLOYMENTS]), s.team_domain
        )
    except Exception as exc:
        # Listing failed: still check the main address, which needs no API.
        bad, unreachable = check_addresses([s.host], s.team_domain)
        _alert(f"Uploaded, but not every address could be checked: {exc}", "urgent")
        if not bad:
            return 1
    if bad:
        _alert(f"EXPOSED without a login: {', '.join(bad)}. Taking it down.", "urgent")
        _contain(s, api, bad, work)
        return 1
    if unreachable:
        _alert(f"Uploaded, but could not check: {', '.join(unreachable)}. "
               "Run private-check in a few minutes.")
        return 1

    _warn_near_limits(_measure(api, stage))
    print(f"Private site updated; every address asks for a login. Took {time.monotonic() - started:.0f}s.")
    return 0
