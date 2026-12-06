from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from harvester.enrich.prompts import PROMPT_VERSION
from harvester.store.base import StoreBase

log = logging.getLogger(__name__)

# Tags too broad to carry a "trending" signal. Both singular and plural forms
# are listed so the check survives the plural->singular folding in get_trends.
_GENERIC_TREND_TAGS = frozenset({
    "sports", "sport", "politics", "politic", "roundup", "roundups",
    "news", "analysis", "analyses",
})

def _singularize(tag: str) -> str:
    """Fold the last word of a lowercased tag phrase to a naive singular.

    Deliberately conservative: leaves words ending in ss/us/is/as/os (analysis,
    gas, bias, chaos) untouched, and only strips a plain trailing 's'. Callers
    apply this only when the singular form co-occurs in the data, so genuine
    words like 'news' are never mangled unless a real variant exists.
    """
    parts = tag.split()
    if not parts:
        return tag
    last = parts[-1]
    if last.endswith("ies") and len(last) > 4:
        parts[-1] = last[:-3] + "y"
    elif last.endswith(("ss", "us", "is", "as", "os")):
        pass
    elif last.endswith("s") and len(last) > 3:
        parts[-1] = last[:-1]
    return " ".join(parts)


class StatsMixin(StoreBase):
    """Aggregate statistics and tag trends."""

    def get_stats(self) -> dict[str, Any]:
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        seven_days_ago = (datetime.now(UTC) - timedelta(days=7)).isoformat()
        with self._conn() as con:
            total = con.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
            enriched = con.execute(
                "SELECT COUNT(*) FROM articles WHERE status='enriched'"
            ).fetchone()[0]
            failed_llm = con.execute(
                "SELECT COUNT(*) FROM articles WHERE status='failed_llm'"
            ).fetchone()[0]
            tier_rows = con.execute(
                "SELECT tier, COUNT(*) FROM enrichments GROUP BY tier"
            ).fetchall()
            today_new = con.execute(
                "SELECT COUNT(*) FROM articles WHERE fetched_at >= ?", (today,)
            ).fetchone()[0]
            last_run = con.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            noise = con.execute(
                "SELECT COUNT(*) FROM enrichments WHERE tier='NOISE'"
            ).fetchone()[0]
            avg_sentiment = con.execute(
                "SELECT AVG(sentiment_score) FROM enrichments WHERE tier != 'NOISE'"
            ).fetchone()[0]
            # Windowed KPIs — scoped to the last 7 days AND the current prompt
            # version. Stale v1-era rows still sit inside the 7-day window and
            # would otherwise inflate T1 (145 v1 rows vs 32 v4 rows as of launch).
            t1_7d = con.execute(
                """SELECT COUNT(*) FROM enrichments e
                   JOIN articles a ON e.article_id=a.id
                   WHERE e.tier='T1' AND a.fetched_at >= ?
                     AND e.prompt_version = ?""",
                (seven_days_ago, PROMPT_VERSION),
            ).fetchone()[0]
            avg_sentiment_7d_row = con.execute(
                """SELECT AVG(e.sentiment_score)
                   FROM enrichments e
                   JOIN articles a ON e.article_id=a.id
                   WHERE e.tier != 'NOISE' AND a.fetched_at >= ?
                     AND e.prompt_version = ?""",
                (seven_days_ago, PROMPT_VERSION),
            ).fetchone()[0]
            version_rows = con.execute(
                "SELECT prompt_version, COUNT(*) FROM enrichments GROUP BY prompt_version ORDER BY COUNT(*) DESC"
            ).fetchall()
        prompt_coverage = {r[0]: r[1] for r in version_rows}
        # "pre-filter" is the version tag for noise articles skipped by the title
        # regex — they were never sent to the LLM so they're not "stale" in the
        # backfill sense.
        stale_count = sum(
            v for k, v in prompt_coverage.items()
            if k != PROMPT_VERSION and k != "pre-filter"
        )
        return {
            "total_articles": total,
            "enriched_articles": enriched,
            "failed_llm": failed_llm,
            "today_new": today_new,
            "noise_filtered": noise,
            "avg_sentiment": round(avg_sentiment, 3) if avg_sentiment is not None else None,
            "avg_sentiment_7d": round(avg_sentiment_7d_row, 3) if avg_sentiment_7d_row is not None else None,
            "tiers": dict(tier_rows),
            "t1_7d": t1_7d,
            "last_run": dict(last_run) if last_run else None,
            "prompt_version": PROMPT_VERSION,
            "prompt_coverage": prompt_coverage,
            "stale_count": stale_count,
        }

    def get_trends(self, days: int = 30) -> dict[str, Any]:
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        # Trailing comparison window: the 7 calendar days BEFORE today. Including
        # today (the old bug) made every no-history tag ratio out to exactly 7.0.
        prior_cutoff = (datetime.now(UTC) - timedelta(days=7)).strftime("%Y-%m-%d")

        with self._conn() as con:
            rows = con.execute(
                """SELECT date(a.fetched_at) AS d, e.tier,
                          e.sentiment_score AS sentiment_score,
                          e.tags
                   FROM articles a
                   JOIN enrichments e ON a.id = e.article_id
                   WHERE a.fetched_at >= ?
                   ORDER BY d""",
                (cutoff,),
            ).fetchall()

        # First pass: daily tier/sentiment aggregates + raw (day, tag) observations.
        daily: dict[str, dict[str, Any]] = {}
        tag_observations: list[tuple[str, str]] = []
        tag_vocab: set[str] = set()

        for r in rows:
            d = r["d"]
            tier = r["tier"]
            score = r["sentiment_score"]
            tags = json.loads(r["tags"] or "[]")

            if d not in daily:
                daily[d] = {
                    "date": d, "T1": 0, "T2": 0, "T3": 0, "NOISE": 0,
                    "_non_noise": 0, "_sent_sum": 0.0,
                }
            daily[d][tier] = daily[d].get(tier, 0) + 1
            if tier != "NOISE" and score is not None:
                daily[d]["_non_noise"] += 1
                daily[d]["_sent_sum"] += score
                for tag in tags:
                    t = tag.strip().lower()
                    if not t:
                        continue
                    tag_observations.append((d, t))
                    tag_vocab.add(t)

        # Canonicalize: case is already folded; merge a plural into its singular
        # only when the singular co-occurs in the data (so 'strikes'->'strike'
        # merges, but 'news' stays 'news' because 'new' isn't a tag).
        def _canon(tag: str) -> str:
            s = _singularize(tag)
            return s if s != tag and s in tag_vocab else tag

        tag_all: Counter[str] = Counter()
        tag_today: Counter[str] = Counter()
        tag_prior: Counter[str] = Counter()
        tag_prior_days: dict[str, set[str]] = {}

        for d, raw in tag_observations:
            tag = _canon(raw)
            tag_all[tag] += 1
            if d == today:
                tag_today[tag] += 1
            elif prior_cutoff <= d < today:
                tag_prior[tag] += 1
                tag_prior_days.setdefault(tag, set()).add(d)

        # Finalize daily — compute avg_sentiment, drop internal accumulators
        daily_list = []
        for day in sorted(daily.values(), key=lambda x: x["date"]):
            nn = day.pop("_non_noise")
            ss = day.pop("_sent_sum")
            day["avg_sentiment"] = round(ss / nn, 3) if nn > 0 else None
            daily_list.append(day)

        top_tags = [
            {"tag": t, "count": c}
            for t, c in tag_all.most_common(20)
            if t not in _GENERIC_TREND_TAGS
        ][:10]

        # Trending: today's count vs the trailing 7 days (excluding today). A tag
        # needs >=2 mentions today; with <2 distinct prior days of history it is
        # surfaced as "new" rather than assigned a meaningless ratio.
        trending: list[dict[str, Any]] = []
        for tag, cnt in tag_today.items():
            if cnt < 2 or tag in _GENERIC_TREND_TAGS:
                continue
            if len(tag_prior_days.get(tag, ())) < 2:
                trending.append({
                    "tag": tag, "today": cnt,
                    "avg7d": None, "ratio": None, "status": "new",
                })
                continue
            avg7 = tag_prior[tag] / 7.0
            ratio = cnt / avg7 if avg7 > 0 else float(cnt)
            if ratio >= 2.0:
                trending.append({
                    "tag": tag, "today": cnt, "avg7d": round(avg7, 1),
                    "ratio": round(ratio, 1), "status": "trending",
                })

        # Genuine ratio-ranked trends first (desc), then brand-new tags by volume.
        trending.sort(key=lambda x: (
            0 if x["status"] == "trending" else 1,
            -(x["ratio"] or 0),
            -x["today"],
        ))

        return {
            "daily": daily_list,
            "top_tags": top_tags,
            "trending": trending[:10],
        }
