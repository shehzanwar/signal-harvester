"""Verify private T1 manifests offline with independently approved pins.

Keep the original edition-date .claim file beside each manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import stat
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, allow_nan=False,
                                     sort_keys=True).encode("utf8")).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


def verify(paths, *, first, days, profile, cap, code_sha256, config_sha256, template_sha256):
    """Require the exact scheduled sequence and all three externally supplied pins."""
    require(len(paths) == days and days > 0, "missing or extra edition")
    require(type(cap) is int and cap > 0, "invalid policy")
    require(all(isinstance(pin, str) and re.fullmatch("[0-9a-f]{64}", pin)
                for pin in (code_sha256, config_sha256, template_sha256)), "invalid policy")
    seen_ids, runs = set(), set()
    receipts = []
    for index, path in enumerate(paths):
        doc = json.loads(path.read_bytes(), object_pairs_hook=unique)
        m = doc["manifest"]
        require(digest(m) == doc["manifest_sha256"], "checksum mismatch")
        require(type(m["schema_version"]) is int and m["schema_version"] == 2, "unsupported capture schema")
        require(m["run_complete"] is True, "incomplete snapshot")
        require(m["run_id"] == path.stem and path.stem not in runs, "duplicate or misnamed run")
        runs.add(path.stem)
        require(m["profile"] == profile and m["code_sha256"] == code_sha256, "unexpected origin")
        require(m.get("config_sha256") == config_sha256, "unexpected settings")
        require(m.get("template_sha256") == template_sha256, "unexpected template pin")
        require(m["prompt_version"] == "v16" and m["prompt_template_hash"] == template_sha256[:12],
                "unexpected prompt")
        day = first + timedelta(days=index)
        scheduled = datetime.combine(day, time(6), ZoneInfo("America/Los_Angeles")).astimezone(UTC)
        require(m["edition_date"] == day.isoformat() and datetime.fromisoformat(m["scheduled_at"]) == scheduled,
                "unexpected edition")
        start = datetime.fromisoformat(m["started_at"])
        end = datetime.fromisoformat(m["finished_at"])
        claimed = datetime.fromisoformat(m["claimed_at"])
        require(all(stamp.utcoffset() is not None for stamp in (start, end, claimed)), "missing time zone")
        require(scheduled <= start < scheduled + timedelta(minutes=30) and start <= end, "invalid run window")
        require(scheduled <= claimed <= start, "invalid claim window")
        claim = path.with_name(f"{day.isoformat()}.claim")
        expected_claim = (claimed.astimezone(UTC).isoformat() + "\n").encode("ascii")
        claim_stat = claim.lstat()
        require(stat.S_ISREG(claim_stat.st_mode)
                and not getattr(claim_stat, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "invalid claim evidence file")
        with claim.open("rb") as evidence:
            require(evidence.read(len(expected_claim) + 1) == expected_claim, "claim evidence mismatch")
        before, after = m["before_cap"], m["after_cap"]
        feeds = m["feed_health"]
        require(type(feeds["errors"]) is int and type(feeds["configured"]) is int
                and 0 <= feeds["errors"] < feeds["configured"], "invalid feed coverage")
        counts = m["stage_counts"]
        for k in ("new", "fetched", "enriched", "failed", "noise_prefiltered", "failed_extract", "failed_llm"):
            require(type(counts[k]) is int and counts[k] >= 0, "invalid counts")
        require(counts["new"] <= counts["fetched"], "invalid fetch totals")
        require(counts["failed"] == counts["failed_llm"], "invalid failure total")
        unavailable = Counter(m["unavailable_evidence"].values())
        require(unavailable == Counter(failed_extract=counts["failed_extract"],
                                       failed_llm=counts["failed_llm"],
                                       prefiltered=counts["noise_prefiltered"]), "failure records mismatch")
        exclusions = (m["excluded_noise_successes"], m["excluded_earlier_day_successes"])
        require(all(type(n) is int and n >= 0 for n in exclusions), "invalid exclusions")
        require(len(before) + sum(exclusions) + counts["noise_prefiltered"] == counts["enriched"],
                "unaccounted rows")
        if counts["new"]:
            require(m["cap"] == cap and m["query_fetched_at_gte_utc"] == day.isoformat(), "cap or cutoff")
        else:
            require(not before and m["query_fetched_at_gte_utc"] is None and not counts["enriched"]
                    and not m["unavailable_evidence"], "unexpected empty edition")
        sizes = Counter(r["cluster_id"] or r["article_id"] for r in before if r["tier"] == "T1")
        ranked = []
        for row in before:
            key = row["article_id"]
            require(isinstance(key, str) and key and key not in seen_ids, "duplicate or missing article")
            require(key not in m["unavailable_evidence"], "contradictory evidence")
            seen_ids.add(key)
            stamp = datetime.fromisoformat(row["fetched_at"])
            require(stamp.tzinfo and stamp.astimezone(UTC).date() == day and stamp <= end, "invalid fetch day")
            ev = row["evidence"]
            require(ev and digest(ev["source"]) == ev["sha256"], "source mismatch")
            require(set(ev["source"]) == {"body", "title"}, "unexpected source fields")
            require(row["tier"] in {"T1", "T2", "T3"}, "unexpected tier")
            if row["tier"] == "T1":
                size = sizes[row["cluster_id"] or key]
                score = size * math.log1p(max(row["social_score"] or 0, 0))
                require(row["t1_cluster_size"] == size and row["rank_score"] == score, "rank mismatch")
                ranked.append(row)
        kept = {r["article_id"] for r in sorted(ranked, key=lambda r: -r["rank_score"])[:cap]}
        tiers = {"T1": [], "T2": [], "T3": []}
        for row, final in zip(before, after, strict=True):
            key = row["article_id"]
            demoted = row["tier"] == "T1" and key not in kept
            tier = "T2" if demoted else row["tier"]
            require(key == final["article_id"] and tier == final["tier"], "tier or ordering mismatch")
            require(final["demoted_this_run"] is demoted, "demotion mismatch")
            require(type(row["new_this_run"]) is bool, "missing membership")
            eligible = tier == "T1" and row["new_this_run"] and (row["fresh_score"] or 0) > 500
            require(final["alert_eligible"] is eligible, "alert mismatch")
            tiers[tier].append(row)
        for tier in ("T2", "T3"):
            tiers[tier].sort(key=lambda r: -(r["social_score"] or 0))
        selected = tiers["T1"][:10] + tiers["T2"][:5] + tiers["T3"][:3]
        require(m["briefing"]["article_ids"] == [r["article_id"] for r in selected], "briefing mismatch")
        allowed = {"generated", "failed", "empty_response"} if selected else {
            "skipped_no_stories" if counts["new"] else "skipped_no_new"}
        require(m["briefing"]["status"] in allowed, "briefing status mismatch")
        require(len(m["briefing"]["previous_headlines"]) <= 5, "headline limit")
        receipts.append({"edition": day.isoformat(), "manifest_sha256": doc["manifest_sha256"],
                         "articles": len(before), "retained": len(kept)})
    return receipts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="One private run JSON per day, in scheduled order")
    parser.add_argument("--first", required=True, type=date.fromisoformat)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--profile", default="daily-briefing")
    parser.add_argument("--cap", type=int, default=15)
    parser.add_argument("--code-sha256", required=True)
    parser.add_argument("--config-sha256", required=True)
    parser.add_argument("--template-sha256", required=True)
    try:
        print(json.dumps(verify(**vars(parser.parse_args())), indent=2))
    except (OSError, ValueError, AttributeError, TypeError, LookupError, OverflowError):
        parser.error("invalid or incomplete audit sequence")
