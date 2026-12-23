"""Live check of the browser-like fetch fallback, without the pipeline.

Runs only the extract step on the newest stored links of some feeds and reports the share that
came back as full text and the seconds per page. Reads the database read-only; writes nothing.
It makes real requests to the outlets (paced like a run), but loads no .env and posts nothing.

    python scripts/fulltext_check.py --db output/daily-briefing/daily-briefing.db \
        [--profile configs/profiles/daily-briefing.yaml] [--per-feed 10] [--feeds "The Hill,Axios"]
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harvester.browser_fetch import BrowserFetcher  # noqa: E402
from harvester.config import load_profile  # noqa: E402
from harvester.extract import extract_text  # noqa: E402

DEFAULT_FEEDS = "The Hill,Axios,Politico,MarketWatch Top Stories,MIT Technology Review,The Athletic"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--profile", default="configs/profiles/daily-briefing.yaml")
    ap.add_argument("--per-feed", type=int, default=10)
    ap.add_argument("--feeds", default=DEFAULT_FEEDS)
    args = ap.parse_args()

    cfg = load_profile(Path(args.profile))
    by_name = {f.name: f for f in cfg.feeds}
    con = sqlite3.connect(f"file:{Path(args.db).resolve().as_posix()}?mode=ro", uri=True)
    browser = BrowserFetcher()
    t_all = time.time()
    print(f"{'feed':28} {'method':13} {'full':>6} {'s/page':>7} {'seconds':>8}")
    for name in [n.strip() for n in args.feeds.split(",") if n.strip()]:
        feed = by_name.get(name)
        rows = con.execute(
            "SELECT url, summary FROM articles WHERE feed_name=? ORDER BY published_at DESC LIMIT ?",
            (name, args.per_feed),
        ).fetchall()
        full = 0
        t0 = time.time()
        for url, summary in rows:
            text = extract_text(
                url, summary or "", feed.extract if feed else "plain", browser,
                feed.extract_skip if feed else (),
            )
            full += bool(text) and not text.startswith("[feed summary]")
        secs = time.time() - t0
        n = len(rows) or 1
        print(f"{name:28} {feed.extract if feed else '?':13} {full:>3}/{len(rows):<2} {secs / n:7.1f} {secs:8.1f}")
    print(f"total {time.time() - t_all:.0f}s, browser-like waits+fetches {browser.spent:.0f}s of {300}s budget")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
