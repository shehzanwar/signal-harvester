"""CLI entry: python -m harvester [--profile PATH] <command>"""
from __future__ import annotations

import argparse
import os
import sys
import warnings
from datetime import UTC
from pathlib import Path

# A fresh install prints this urllib3 warning, which reads like an error. Nothing
# here uses a SOCKS proxy.
warnings.filterwarnings("ignore", message="SOCKS support in urllib3 requires")


def _load_dotenv() -> None:
    env = Path(__file__).parent.parent / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip())


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="harvester",
        description="Signal Harvester — privacy-preserving local RSS intelligence pipeline",
    )
    parser.add_argument(
        "--profile",
        metavar="PATH",
        help="Settings file (default: configs/my-settings.yaml if it exists, "
             "else configs/profiles/daily-briefing.yaml)",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # run
    run_p = sub.add_parser("run", help="Fetch, extract, enrich, and write today's digest")
    run_p.add_argument("--audit-plan", type=Path, metavar="PATH", help="Explicit private scheduled audit plan")
    run_p.add_argument(
        "--first", action="store_true",
        help="A quick first edition: about 30 recent stories spread over your packs",
    )

    sub.add_parser("doctor", help="Check the setup and say how to fix each problem (changes nothing)")

    # serve
    serve_p = sub.add_parser("serve", help="Start the dashboard (API + frontend)")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8001)  # must match vite.config.ts proxy target

    # backfill
    bf = sub.add_parser("backfill", help="Re-enrich articles by date range or status")
    bf.add_argument("--from-date", metavar="YYYY-MM-DD")
    bf.add_argument("--to-date", metavar="YYYY-MM-DD")
    bf.add_argument(
        "--status",
        help="Re-process only articles with this status (e.g. failed_llm)",
    )
    bf.add_argument(
        "--stale",
        action="store_true",
        help="Re-enrich only articles not on the current prompt version",
    )
    bf.add_argument(
        "--prompt-version",
        metavar="VER",
        help="Re-enrich only articles enriched with this exact prompt version (e.g. v1)",
    )

    # embed-backfill
    eb = sub.add_parser("embed-backfill", help="Store vectors for recent enriched articles that have none")
    eb.add_argument("--days", type=int, default=30, metavar="N", help="How far back to look (default: 30)")
    eb.add_argument("--limit", type=int, default=None, metavar="N", help="Stop after N articles")

    # weekly-digest
    wd = sub.add_parser("weekly-digest", help="Generate a week-in-review Markdown digest")
    wd.add_argument(
        "--weeks-ago",
        type=int,
        default=0,
        metavar="N",
        help="Generate for N weeks ago (default: 0 = this week)",
    )

    # prune
    prune_p = sub.add_parser("prune", help="Delete old articles according to the retention policy")
    prune_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be deleted without deleting anything",
    )
    prune_p.add_argument(
        "--article-days",
        type=int,
        metavar="N",
        help="Override retention.article_days from the profile (0: delete no articles of any tier)",
    )
    prune_p.add_argument(
        "--health-days",
        type=int,
        metavar="N",
        help="Override retention.health_days from the profile (0: keep all feed health records)",
    )

    # prompt-stats
    sub.add_parser("prompt-stats", help="Show prompt version coverage and stale article count")

    # validate-config
    sub.add_parser("validate-config", help="Validate profile YAML and exit")

    # briefing-exists
    sub.add_parser(
        "briefing-exists",
        help="Exit 0 if today's run already completed (used by publish.cmd to skip duplicate runs), else 1",
    )

    # eval
    ev = sub.add_parser("eval", help="Run golden-set evaluation")
    ev.add_argument(
        "--golden-set",
        default="tests/golden",
        metavar="DIR",
        help="Directory containing golden-set JSON files",
    )

    # export
    exp = sub.add_parser("export", help="Export the public demo's data files")
    exp.add_argument(
        "--out",
        default="output/site-data",
        metavar="DIR",
        help="Output directory (default: output/site-data)",
    )

    # publish-data
    pub = sub.add_parser("publish-data", help="Force-push the exported data to its orphan branch")
    pub.add_argument("--dir", default="output/site-data", metavar="DIR", help="Export directory")
    pub.add_argument("--branch", default="data-briefing", help="Data branch (must start with data-)")
    pub.add_argument("--remote", default="origin")
    pub.add_argument("--no-push", action="store_true", help="Build the commit but do not push it")

    # private site (Cloudflare Pages)
    priv = sub.add_parser("private-deploy", help="Build and upload the private site")
    priv.add_argument(
        "--placeholder", action="store_true",
        help="Upload an empty page instead (to set up the login before any data goes up)",
    )
    priv.add_argument("--no-upload", action="store_true", help="Build the folder but upload nothing")
    sub.add_parser("private-check", help="Check that every private address asks for a login")
    bak = sub.add_parser("backup", help="Zip the database and private files into the backup folder")
    bak.add_argument("--check", action="store_true", help="Say what the last good copy holds")
    bak.add_argument(
        "--accept", action="store_true",
        help="The story count really is lower: compare from today and prune old copies again",
    )
    sub.add_parser(
        "agent-briefing",
        help="Write the private morning briefing for your AI assistant (see docs/agent-briefing.md)",
    )
    sub.add_parser(
        "related-fill",
        help="Embed the week's stories for related stories (the first time; safe to run again)",
    )
    sub.add_parser(
        "previous-fill",
        help="Build the archive for previous coverage (the first time, about 10 minutes; safe to run again)",
    )
    sub.add_parser(
        "update-code",
        help="Pull the latest main (fast-forward only, clean tree on main) before the daily run",
    )
    alert = sub.add_parser("run-alert", help="Phone alert for a missed morning run (see docs/operations.md)")
    alert.add_argument("action", choices=["started", "finished", "off", "test"])
    sub.add_parser("scores-check", help="Ask each score source once and list what it returns")
    sub.add_parser("house-check", help="Read the House trade reports once into a scratch state and list them")
    sub.add_parser("pull-taps", help="Save feedback and follow taps from the private site")
    sub.add_parser(
        "golden-candidates",
        help='List stories tapped "Wrong tier" (private; never copy them into tests/golden)',
    )

    # obsidian
    obs = sub.add_parser("obsidian", help="Export articles to an Obsidian vault")
    obs.add_argument(
        "--vault",
        required=True,
        metavar="PATH",
        help="Path to the Obsidian vault root directory",
    )
    obs.add_argument(
        "--since",
        default=None,
        metavar="YYYY-MM-DD",
        help="Only export articles fetched on or after this date",
    )
    obs.add_argument(
        "--no-overwrite",
        action="store_true",
        help="Skip notes that already exist in the vault",
    )

    args = parser.parse_args()

    _load_dotenv()

    from harvester import settings
    from harvester.logging_setup import setup_logging

    if args.profile is None:
        args.profile = settings.default_path()

    # doctor words its own problems, and log lines could name private addresses.
    setup_logging(level="CRITICAL" if args.command == "doctor" else args.log_level)

    try:
        _run_command(args)
    except settings.SettingsError as exc:
        print(f"Settings problem: {exc}", file=sys.stderr)
        sys.exit(1)


def _run_command(args: argparse.Namespace) -> None:
    if args.command == "doctor":
        from harvester import doctor

        sys.exit(doctor.run(args.profile))

    # ── weekly-digest ─────────────────────────────────────────────────────────
    if args.command == "weekly-digest":
        from datetime import datetime, timedelta

        from harvester.settings import load_config as load_profile
        from harvester.store.db import Database
        from harvester.store.writers import write_weekly_digest

        cfg = load_profile(args.profile)
        db = Database.from_config(cfg)
        db.init_schema()

        weeks_ago = getattr(args, "weeks_ago", 0)
        now = datetime.now(UTC) - timedelta(weeks=weeks_ago)
        # Week window: last 7 days ending today (or the reference day).
        week_start = now - timedelta(days=6)
        since = (now - timedelta(days=7)).isoformat()

        articles = db.get_enriched_articles(since=since)
        out = write_weekly_digest(articles, cfg, week_start=week_start)
        if out:
            t1 = sum(1 for a in articles if a.get("tier") == "T1")
            t2 = sum(1 for a in articles if a.get("tier") == "T2")
            print(f"Weekly digest written: {out}")
            print(f"  {len(articles)} articles · T1: {t1} · T2: {t2}")
        return

    # ── prune ─────────────────────────────────────────────────────────────────
    if args.command == "prune":
        from harvester.settings import load_config as load_profile
        from harvester.store.db import Database

        cfg = load_profile(args.profile)
        db = Database.from_config(cfg)
        db.init_schema()

        article_days = cfg.retention.article_days if args.article_days is None else args.article_days
        health_days = cfg.retention.health_days if args.health_days is None else args.health_days
        t3_days, noise_days = cfg.retention.t3_days, cfg.retention.noise_days
        if args.article_days == 0:
            t3_days = noise_days = 0  # "keep everything" covers every tier
        dry_run = args.dry_run

        counts = db.prune(
            article_days, health_days,
            t3_days=t3_days, noise_days=noise_days,
            dry_run=dry_run,
        )
        label = "Would delete" if dry_run else "Deleted"
        def _age(days: int) -> str:
            return f"> {days}d" if days > 0 else "forever"

        print(
            f"\n{'[DRY RUN] ' if dry_run else ''}"
            f"Retention policy: T1 forever, T2/untiered {_age(article_days)}, "
            f"T3 {_age(t3_days)}, NOISE {_age(noise_days)}, "
            f"feed_health {_age(health_days)}\n"
            f"  {label}: {counts['articles']:,} articles, "
            f"{counts['enrichments']:,} enrichments, "
            f"{counts['social_signals']:,} social signals, "
            f"{counts['comments']:,} comments, "
            f"{counts['feed_health']:,} feed_health records\n"
        )
        if dry_run and any(counts.values()):
            print("  Run without --dry-run to apply.")
        return

    # ── prompt-stats ──────────────────────────────────────────────────────────
    if args.command == "prompt-stats":
        import json as _json

        from harvester.enrich.prompts import PROMPT_VERSION, prompt_template_hash
        from harvester.settings import load_config as load_profile
        from harvester.store.db import Database

        cfg = load_profile(args.profile)
        db = Database.from_config(cfg)
        db.init_schema()
        stats = db.get_stats()
        coverage = stats["prompt_coverage"]
        total_enriched = stats["enriched_articles"]
        stale = stats["stale_count"]

        print(f"\nPrompt version coverage ({total_enriched:,} enrichments, current: {PROMPT_VERSION})\n")
        for version, count in sorted(coverage.items(), key=lambda x: x[1], reverse=True):
            pct = count / total_enriched * 100 if total_enriched else 0
            tag = "  [current]" if version == PROMPT_VERSION else ""
            print(f"  {version:<8}{tag:<12} {count:>6,}  ({pct:.1f}%)")

        # Template-content hash: catches an enrichment.md edit that landed without
        # a PROMPT_VERSION bump — the version string only tells you what a human
        # remembered to bump, not what actually changed article-to-article.
        current_hash = prompt_template_hash(cfg)
        last_runs = db.get_runs(limit=5)
        last_hash = None
        for run in last_runs:
            try:
                h = _json.loads(run.get("notes") or "{}").get("prompt_hash")
            except (ValueError, TypeError):
                h = None
            if h:
                last_hash = h
                break
        print(f"\nTemplate hash: {current_hash} (from prompts/enrichment.md content, independent of PROMPT_VERSION)")
        if last_hash and last_hash != current_hash:
            print(
                f"  ⚠ Last run used hash {last_hash} — the template changed since then.\n"
                f"    If PROMPT_VERSION wasn't bumped, articles enriched before and after this edit\n"
                f"    are silently on different prompts despite sharing a version string."
            )
        elif last_hash:
            print("  Matches the last run — no undetected template drift.")

        if stale:
            redoable = sum(
                1 for a in db.get_articles_for_backfill(exclude_prompt_version=PROMPT_VERSION)
                if a.get("extracted_text")
            )
            print(f"\n  {stale:,} stale article(s).")
            if redoable:
                print(f"  `harvester backfill --stale` can redo {redoable:,} that still have their article text.")
            else:
                print("  None can be redone: their article text is no longer stored.")
        else:
            print("\n  All articles are on the current prompt version.")
        print()
        return

    # ── validate-config ───────────────────────────────────────────────────────
    if args.command == "validate-config":
        from harvester.settings import load_config as load_profile

        try:
            cfg = load_profile(args.profile)
            print(
                f"Config valid:\n"
                f"  profile       : {cfg.profile}\n"
                f"  feeds         : {len(cfg.feeds)}\n"
                f"  watch_topics  : {cfg.watch_topics}\n"
                f"  model         : {cfg.llm.model}\n"
                f"  output.root   : {cfg.output.root}"
            )
        except Exception as exc:
            print(f"Config error: {exc}", file=sys.stderr)
            sys.exit(1)
        return

    # ── briefing-exists ──────────────────────────────────────────────────────
    if args.command == "briefing-exists":
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        exists = _briefing_today(cfg)
        if exists is None:
            print("No database yet -- no briefing today.")
            sys.exit(1)
        if exists:
            print(f"[{cfg.profile}] A run already completed today.")
            return
        print(f"[{cfg.profile}] No completed run yet today.")
        sys.exit(1)

    # ── run ──────────────────────────────────────────────────────────────────
    if args.command == "run":
        from harvester.pipeline import run_pipeline
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        if args.first:
            from harvester.first import run_first

            code = run_first(cfg)
            if code == 0:
                _own_briefing(cfg)
            sys.exit(code)
        audit = None
        if args.audit_plan is not None:
            from harvester.audit_schedule import prepare_scheduled_capture

            audit = prepare_scheduled_capture(cfg, args.audit_plan)
        if audit is None:
            run_pipeline(cfg)
        else:
            run_pipeline(cfg, audit=audit)
        _own_briefing(cfg)
        return

    # ── serve ─────────────────────────────────────────────────────────────────
    if args.command == "serve":
        import uvicorn

        from harvester.api import build_app
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        app = build_app(cfg)
        print(f"Dashboard: http://{args.host}:{args.port}")
        print(f"API docs:  http://{args.host}:{args.port}/api/docs")
        uvicorn.run(app, host=args.host, port=args.port)
        return

    # ── backfill ──────────────────────────────────────────────────────────────
    if args.command == "backfill":
        from harvester.pipeline import backfill
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        backfill(
            cfg,
            from_date=getattr(args, "from_date", None),
            to_date=getattr(args, "to_date", None),
            status=getattr(args, "status", None),
            stale=getattr(args, "stale", False),
            prompt_version=getattr(args, "prompt_version", None),
        )
        return

    # ── embed-backfill ────────────────────────────────────────────────────────
    if args.command == "embed-backfill":
        from harvester.pipeline import embed_backfill
        from harvester.settings import load_config as load_profile

        embed_backfill(load_profile(args.profile), days=args.days, limit=args.limit)
        return

    # ── eval ──────────────────────────────────────────────────────────────────
    if args.command == "eval":
        from harvester.eval import run_eval
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        run_eval(cfg, golden_set_dir=args.golden_set)
        return

    # ── export ────────────────────────────────────────────────────────────────
    if args.command == "export":
        from harvester.export import export_site
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        if cfg.personal is not None:
            print(
                "export makes the files of a public demo, which would show your follows. "
                "Use --profile with a profile instead.",
                file=sys.stderr,
            )
            sys.exit(1)
        export_site(cfg, out_dir=args.out)
        return

    if args.command in ("private-deploy", "private-check"):
        from harvester import private_site
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        if args.command == "private-check":
            sys.exit(private_site.check())
        sys.exit(private_site.deploy(cfg, placeholder=args.placeholder, send=not args.no_upload))

    if args.command == "backup":
        from harvester import backup
        from harvester.settings import load_config as load_profile

        cfg = load_profile(args.profile)
        sys.exit(backup.check(cfg) if args.check else backup.run(cfg, accept=args.accept))

    if args.command == "agent-briefing":
        from harvester import agent_briefing
        from harvester.settings import load_config as load_profile

        sys.exit(agent_briefing.run(load_profile(args.profile)))

    if args.command == "related-fill":
        from harvester import related
        from harvester.settings import load_config as load_profile

        sys.exit(related.fill(load_profile(args.profile)))

    if args.command == "previous-fill":
        from harvester import previous
        from harvester.settings import load_config as load_profile

        sys.exit(previous.fill(load_profile(args.profile)))

    if args.command == "scores-check":
        from harvester.scores.fetch import check
        from harvester.settings import load_config as load_profile

        sys.exit(check(load_profile(args.profile)))

    if args.command == "house-check":
        from harvester.house.fetch import check as house_check
        from harvester.settings import load_config as load_profile

        sys.exit(house_check(load_profile(args.profile)))

    if args.command == "update-code":
        from harvester.selfupdate import update_code

        sys.exit(update_code())

    if args.command == "run-alert":
        from harvester import run_alert

        def finished_today() -> bool:
            from harvester.settings import load_config as load_profile

            cfg = load_profile(args.profile)
            return _briefing_today(cfg) is True

        sys.exit(run_alert.run(args.action, finished_today))

    if args.command == "pull-taps":
        from harvester.settings import load_config as load_profile
        from harvester.taps import pull_taps

        sys.exit(pull_taps(load_profile(args.profile)))

    if args.command == "golden-candidates":
        from harvester.personal import golden_candidates
        from harvester.settings import load_config as load_profile
        from harvester.store.db import Database

        db = Database.from_config(load_profile(args.profile))
        db.init_schema()
        found = golden_candidates(db)
        for c in found:
            print(f"  {c.tier} -> {c.should_be:<5} {c.article_id}  [{c.source}] {c.title}")
        high = sum(c.too_high for c in found)
        print(f"{len(found)} candidate(s): {high} too high, {len(found) - high} too low.")
        return

    if args.command == "publish-data":
        from harvester.publish import PublishError, publish_data

        try:
            publish_data(
                Path(args.dir), branch=args.branch, remote=args.remote, push=not args.no_push
            )
        except PublishError as exc:
            print(f"Publish failed: {exc}", file=sys.stderr)
            sys.exit(1)
        return

    # ── obsidian ──────────────────────────────────────────────────────────────
    if args.command == "obsidian":
        from harvester.obsidian import export_obsidian
        from harvester.settings import load_config as load_profile
        from harvester.store.db import Database

        cfg = load_profile(args.profile)
        db = Database.from_config(cfg)
        articles = db.get_enriched_articles()

        result = export_obsidian(
            articles,
            vault_path=args.vault,
            profile_title=cfg.dashboard_title,
            since=args.since,
            overwrite=not args.no_overwrite,
        )
        print(
            f"Obsidian export complete: "
            f"{result['notes_written']} notes written, "
            f"{result['indexes_written']} daily indexes, "
            f"{result['skipped']} skipped"
        )
        print(f"Vault: {args.vault}")
        return


def _briefing_today(cfg) -> bool | None:
    """Whether a productive run finished today. None when there is no database yet."""
    from harvester.store.db import Database

    if not (Path(cfg.output.root) / f"{cfg.profile}.db").exists():
        return None
    return Database.from_config(cfg).has_briefing_today(cfg.profile)


def _own_briefing(cfg) -> None:
    """With your own settings, turning the morning briefing on is enough: a run writes it.
    Profiles write it with `agent-briefing`, as their scripts already do."""
    if cfg.personal is not None and cfg.agent_briefing.enabled:
        from harvester import agent_briefing

        agent_briefing.run(cfg)


if __name__ == "__main__":
    main()
