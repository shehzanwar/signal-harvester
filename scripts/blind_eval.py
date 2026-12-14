"""Blind answer key for the model retest (step A). Standard library plus the project's own code.

  python scripts/blind_eval.py copy              # read-only copy of the live DB (not 05:30-07:00)
  python scripts/blind_eval.py pool --seed N     # pick ~150 stories -> pool.jsonl (+ private file)
  python scripts/blind_eval.py label             # the labelling page on http://127.0.0.1:8765/
  python scripts/blind_eval.py report            # counts per label + drift on the repeats
  python scripts/blind_eval.py split --seed N    # tuning.jsonl / final.jsonl / manifest.json

Everything lives in output/eval/blind-v1/ (git-ignored). No GPU, no LLM calls.
"""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, ".")
from harvester import blind_eval as be  # noqa: E402

_root = be.main_checkout() or Path(".")
LIVE_DB = Path("output/daily-briefing/daily-briefing.db")
if not LIVE_DB.exists():
    LIVE_DB = _root / LIVE_DB
PROFILE = "configs/profiles/daily-briefing.yaml"


def tier_text() -> dict:
    """The tier rules exactly as the enrichment prompt gives them to the model (working tree)."""
    return be.load_tiers()


def cmd_copy(a: argparse.Namespace) -> None:
    now = datetime.now()
    if (now.hour, now.minute) >= (5, 30) and now.hour < 7:
        sys.exit("The daily run is between 05:30 and 07:00. Try later.")
    out = Path(a.dir)
    out.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect("file:" + str(LIVE_DB.resolve()).replace("\\", "/") + "?mode=ro", uri=True)
    dst = sqlite3.connect(out / "source-copy.db")
    src.backup(dst)
    dst.close()
    src.close()
    print("copied to", out / "source-copy.db")


def cmd_pool(a: argparse.Namespace) -> None:
    d = Path(a.dir)
    if not a.topup:
        for f in ("order.json", "labels.jsonl"):
            if (d / f).exists():
                sys.exit(f"{f} already exists: rebuilding the pool would break the labels. Move it first.")
    con = sqlite3.connect(d / "source-copy.db")
    latest = con.execute("SELECT MAX(published_at) FROM articles").fetchone()[0]
    con.close()
    end_day = datetime.fromisoformat(latest).date() + timedelta(days=1)
    start = (end_day - timedelta(days=a.days)).isoformat()
    cands = be.read_candidates(d / "source-copy.db", start, end_day.isoformat())
    bench = be.load_bench_flags(d.parent.parent)
    g_ids, g_urls = be.golden_exclusions("tests/golden")
    already: set[str] = set()
    prev = d / "pool.jsonl"
    if a.topup and prev.exists():
        already = {json.loads(x)["id"] for x in prev.read_text(encoding="utf-8").splitlines() if x.strip()}
    stories, private = be.build_pool(
        cands, seed=a.seed, n_flagged=a.flagged, n_random=a.random, t1_quota=a.t1_quota, bench_flags=bench,
        excluded_ids=g_ids, excluded_urls=g_urls, already=already)
    if a.topup:
        be.write_jsonl(d / "topup.jsonl", stories)
        (d / "topup_private.json").write_text(json.dumps(private, indent=1), encoding="utf-8")
        print(f"top-up written to {d/'topup.jsonl'} ({len(stories)} stories); run merge-topup to add it to the pool")
        return
    be.write_jsonl(d / "pool.jsonl", stories)
    (d / "pool_private.json").write_text(json.dumps(private, indent=1), encoding="utf-8")
    (d / "tiers.json").write_text(json.dumps(tier_text(), indent=1, ensure_ascii=False), encoding="utf-8")
    mix = Counter(p["prod_tier"] for p in private)
    manifest = {
        "seed": a.seed, "window": [start, end_day.isoformat()], "n": len(stories),
        "n_flagged": sum(p["pool"] == "flagged" for p in private),
        "n_random": sum(p["pool"] == "random" for p in private),
        "n_topup": sum(p["pool"] == "topup" for p in private),
        "feed_cap_frac": 0.10, "excluded_golden": len(g_ids),
        "bench_files_used": len(bench) > 0,
        "rules": {"flagged": "production T1/T2 OR keyword rule (" + ",".join(be.KEYWORD_GROUPS) + ") OR other model T1/T2 in bench_*.json",
                  "random": "everything else", "dedupe": "one per cluster_id, then title-token Jaccard >= 0.6"},
        "candidates": len(cands),
    }
    (d / "pool_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(json.dumps(manifest, indent=1))
    print("PRIVATE expected mix from production tiers (do not show the owner):", dict(mix))
    print("feeds:", Counter(p["feed_name"] for p in private).most_common(5))


def cmd_merge_topup(a: argparse.Namespace) -> None:
    """Append topup.jsonl to pool.jsonl (and its private file). Claude then labels the new stories
    in fresh batches; the original 150 keep their labels."""
    d = Path(a.dir)
    new = [json.loads(x) for x in (d / "topup.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    have = {json.loads(x)["id"] for x in (d / "pool.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()}
    new = [{**s, "pool_source": "topup"} for s in new if s["id"] not in have]
    with (d / "pool.jsonl").open("a", encoding="utf-8") as f:
        f.write("".join(json.dumps(s, ensure_ascii=False, sort_keys=True) + "\n" for s in new))
    priv = json.loads((d / "pool_private.json").read_text(encoding="utf-8"))
    priv += json.loads((d / "topup_private.json").read_text(encoding="utf-8"))
    (d / "pool_private.json").write_text(json.dumps(priv, indent=1), encoding="utf-8")
    print(f"added {len(new)} stories; pool now {len(have) + len(new)}")


def cmd_ab_batches(a: argparse.Namespace) -> None:
    na = be.make_topup_batches(a.dir, "a", a.seed_a, a.all)
    nb = be.make_topup_batches(a.dir, "b", a.seed_b, a.all)
    print(f"batches written: A {na}, B {nb}")


def cmd_ab_merge(a: argparse.Namespace) -> None:
    for tag in ("a", "b"):
        be.merge_labeller(a.dir, tag, getattr(a, "out_" + tag))
    ab = be.ab_key(a.dir)
    print(json.dumps(be.ab_stats(ab), indent=1))
    rs = be.make_topup_review_set(ab, a.seed)
    if a.no_review_set:
        print(f"A/B disagreements: {len(rs['ab_disagree'])} (no review set written)")
        return
    (Path(a.dir) / "review_set_topup.json").write_text(json.dumps(rs, indent=1), encoding="utf-8")
    print(f"review set: {len(rs['ids'])} stories ({len(rs['critical_notable_either'])} Critical/Notable by A or B, {len(rs['ab_disagree'])} A/B disagree)")


def cmd_adj_batches(a: argparse.Namespace) -> None:
    print(be.make_adj_batches(a.dir, a.seed), "adjudication batches written")


def cmd_adj_merge(a: argparse.Namespace) -> None:
    rows = be.merge_adj(a.dir, a.out)
    print("adjudicated:", dict(Counter(r["label"] for r in rows)))
    tk = be.topup_key(a.dir)
    print("top-up key:", dict(Counter((v["label"], v["source"]) for v in tk.values())))
    sc = be.make_spotcheck_set(a.dir, a.seed)
    (Path(a.dir) / "review_set_spotcheck.json").write_text(json.dumps(sc, indent=1), encoding="utf-8")
    print(f"spot-check: {len(sc['ids'])} stories (key has {sc['n_critical_in_key']} Critical, {sc['n_notable_in_key']} Notable in the top-up)")


def cmd_tiers(a: argparse.Namespace) -> None:
    """Write the tier rules to a file in the data folder (never touches tiers.json unless named so)."""
    t = be.load_tiers(ref=a.ref, profile=a.profile, template=a.template, json_file=a.json, with_rules=a.with_rules)
    out = Path(a.dir) / a.out
    if out.exists() and not a.force:
        sys.exit(f"{out} exists; pass --force to overwrite")
    out.write_text(json.dumps(t, indent=1, ensure_ascii=False), encoding="utf-8")
    if a.ref:  # record exactly which commit the text came from
        meta = {"ref": a.ref, "commit": be.git_rev(a.ref), "with_rules": a.with_rules}
        out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print("wrote", out, {k: len(v) for k, v in t.items()})


def cmd_compare_keys(a: argparse.Namespace) -> None:
    old = be.key_labels(a.old)
    new = be.key_labels(a.dir)
    m = be.key_matrix(old, new)
    labs = list(be.LABELS)
    print("rows = old key, columns = new key;", sum(sum(r.values()) for r in m.values()), "stories in both")
    print("old\\new".ljust(12) + "".join(x.rjust(12) for x in labs))
    for o in labs:
        print(o.ljust(12) + "".join(str(m.get(o, {}).get(n, 0)).rjust(12) for n in labs))


def cmd_label(a: argparse.Namespace) -> None:
    from harvester.blind_label import serve

    serve(a.dir, a.host, a.port, a.tiers)


def _stats(d: Path) -> tuple[dict, dict]:
    order = json.loads((d / "order.json").read_text(encoding="utf-8"))
    recs = be.read_labels(d / "labels.jsonl")
    labels = be.final_labels(order, recs)
    return labels, be.drift(order, recs)


def cmd_report(a: argparse.Namespace) -> None:
    d = Path(a.dir)
    labels, dr = _stats(d)
    print("labelled:", len(labels), dict(Counter(labels.values())))
    print(f"drift: {dr['agree']}/{dr['repeats']} repeats agree")
    for x in dr["disagreements"]:
        print("  disagreement", x)


def cmd_split(a: argparse.Namespace) -> None:
    m = be.write_split(a.dir, a.seed)
    print(json.dumps(m["counts"], indent=1))


def cmd_claude_batches(a: argparse.Namespace) -> None:
    print(be.make_claude_batches(a.dir, a.seed), "batch files written to", Path(a.dir) / "claude_batches")


def cmd_claude_merge(a: argparse.Namespace) -> None:
    rows = be.merge_claude_labels(a.dir)
    key = be.claude_key(rows)
    print("claude labels:", dict(Counter(v["label"] for v in key.values())))
    sa = be.claude_self_agreement(rows)
    print(f"self-agreement on repeats: {sa['agree']}/{sa['repeats']}")
    for x in sa["disagreements"]:
        print("  ", x)
    rs = be.make_review_set(key, a.seed)
    (Path(a.dir) / "review_set.json").write_text(json.dumps(rs, indent=1), encoding="utf-8")
    print(f"review set: {len(rs['ids'])} stories ({len(rs['critical_notable'])} Critical/Notable by Claude + {len(rs['random'])} random), seed {a.seed}")


def cmd_review(a: argparse.Namespace) -> None:
    from harvester.blind_label import serve_review

    serve_review(a.dir, a.host, a.port, a.round, a.tiers)


def cmd_review_cli(a: argparse.Namespace) -> None:
    from harvester.blind_label import review_cli

    review_cli(a.dir, a.round, a.tiers)


def cmd_review_report(a: argparse.Namespace) -> None:
    d = Path(a.dir)
    rows = [json.loads(x) for x in (d / "claude_labels.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    claude = be.claude_key(rows)
    rs = json.loads((d / "review_set.json").read_text(encoding="utf-8"))
    rev = be.read_review(d / "review_labels.jsonl")
    print("random 20:", be.agreement(claude, rev, rs["random"]))
    print("Critical/Notable:", be.agreement(claude, rev, rs["critical_notable"]))
    if (d / "review_set_topup.json").exists():
        ab = be.ab_key(d)
        rt = json.loads((d / "review_set_topup.json").read_text(encoding="utf-8"))
        rv = be.read_review(d / "review_labels_topup.jsonl") if (d / "review_labels_topup.jsonl").exists() else {}
        done = [i for i in rt["ids"] if "blind" in rv.get(i, {})]
        fin = [i for i in done if rv[i].get("final", rv[i]["blind"]) == (ab[i]["a"] if ab[i]["a"] == ab[i]["b"] else None)]
        print(f"topup: reviewed {len(done)}/{len(rt['ids'])}; A/B stats {json.dumps(be.ab_stats(ab))}")
        print(f"topup owner final agrees with A=B on {len(fin)}; owner blind counts:",
              dict(Counter(rv[i]["blind"] for i in done)))
    if (d / "review_set_spotcheck.json").exists():
        sc = json.loads((d / "review_set_spotcheck.json").read_text(encoding="utf-8"))
        tk = be.topup_key(d)
        rv = be.read_review(d / "review_labels_spotcheck.jsonl") if (d / "review_labels_spotcheck.jsonl").exists() else {}
        done = [i for i in sc["ids"] if "blind" in rv.get(i, {})]
        same = [i for i in done if rv[i]["blind"] == tk[i]["label"]]
        fin = [i for i in done if rv[i].get("final", rv[i]["blind"]) == tk[i]["label"]]
        print(f"spot-check: reviewed {len(done)}/{len(sc['ids'])}; blind agrees with key on {len(same)}, final agrees on {len(fin)}")
    print("final key sources:", dict(Counter(v["source"] for v in be.key_labels(d).values())))
    print("key labels:", dict(Counter(v["label"] for v in be.key_labels(d).values())))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", default=None, help="default: output/eval/blind-v1 here or in the main checkout")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("copy").set_defaults(fn=cmd_copy)
    sp = sub.add_parser("pool")
    sp.add_argument("--seed", type=int, required=True)
    sp.add_argument("--days", type=int, default=21)
    sp.add_argument("--flagged", type=int, default=90)
    sp.add_argument("--random", type=int, default=60)
    sp.add_argument("--t1-quota", type=int, default=35, help="production-T1 stories taken first (scale it with --flagged)")
    sp.add_argument("--topup", action="store_true", help="more stories (use a new seed), skipping pool.jsonl")
    sp.set_defaults(fn=cmd_pool)
    sa = sub.add_parser("ab-batches")
    sa.add_argument("--seed-a", type=int, required=True)
    sa.add_argument("--seed-b", type=int, required=True)
    sa.add_argument("--all", action="store_true", help="label every story in the pool, not just the top-up")
    sa.set_defaults(fn=cmd_ab_batches)
    sg = sub.add_parser("ab-merge")
    sg.add_argument("--seed", type=int, required=True)
    sg.add_argument("--no-review-set", action="store_true")
    sg.add_argument("--out-a", default=None, help="folder with A's out_NN.jsonl (default claude_batches_a)")
    sg.add_argument("--out-b", default=None)
    sg.set_defaults(fn=cmd_ab_merge)
    sc = sub.add_parser("compare-keys", help="count matrix of an older key folder vs this one")
    sc.add_argument("--old", required=True)
    sc.set_defaults(fn=cmd_compare_keys)
    sj = sub.add_parser("adj-batches")
    sj.add_argument("--seed", type=int, required=True)
    sj.set_defaults(fn=cmd_adj_batches)
    sk = sub.add_parser("adj-merge", help="merge the adjudicator's output and draw the spot-check")
    sk.add_argument("--seed", type=int, required=True)
    sk.add_argument("--out", default=None)
    sk.set_defaults(fn=cmd_adj_merge)
    sub.add_parser("merge-topup").set_defaults(fn=cmd_merge_topup)
    st = sub.add_parser("tiers", help="write tier text from a git ref, files or a JSON file, e.g. --ref v17-branch --out tiers_v17.json")
    st.add_argument("--out", required=True)
    st.add_argument("--ref", help="git ref holding configs/profiles/daily-briefing.yaml and prompts/enrichment.md")
    st.add_argument("--profile", help="profile YAML file")
    st.add_argument("--template", help="enrichment prompt file")
    st.add_argument("--json", help="a ready tiers JSON file (keys T1, T2, T3, NOISE)")
    st.add_argument("--with-rules", action="store_true", help="also include the prompt's tier-governing numbered rules (1, 2, 13, 14)")
    st.add_argument("--force", action="store_true")
    st.set_defaults(fn=cmd_tiers)
    sl = sub.add_parser("label")
    sl.add_argument("--tiers", default="tiers.json", help="tier text file in the data folder")
    sl.add_argument("--host", default="127.0.0.1", help="only change for phone labelling, after the owner says yes")
    sl.add_argument("--port", type=int, default=8765)
    sl.set_defaults(fn=cmd_label)
    sub.add_parser("report").set_defaults(fn=cmd_report)
    sb = sub.add_parser("claude-batches", help="batch files for the blind Claude labeller")
    sb.add_argument("--seed", type=int, required=True)
    sb.set_defaults(fn=cmd_claude_batches)
    sm = sub.add_parser("claude-merge", help="merge Claude's batch outputs, build the review set")
    sm.add_argument("--seed", type=int, required=True)
    sm.set_defaults(fn=cmd_claude_merge)
    sr = sub.add_parser("review", help="the owner reviews Claude's labels (blind pass, then disagreements)")
    sr.add_argument("--tiers", default="tiers.json", help="tier text file in the data folder")
    sr.add_argument("--host", default="127.0.0.1")
    sr.add_argument("--port", type=int, default=8766)
    sr.add_argument("--round", default="", choices=["", "topup", "spotcheck"], help="topup = labellers A/B; spotcheck = the 15-story check of the top-up key")
    sr.set_defaults(fn=cmd_review)
    sq = sub.add_parser("review-cli", help="the same review in the terminal, no web page")
    sq.add_argument("--round", default="", choices=["", "topup", "spotcheck"])
    sq.add_argument("--tiers", default="tiers.json")
    sq.set_defaults(fn=cmd_review_cli)
    sub.add_parser("review-report", help="owner vs Claude agreement").set_defaults(fn=cmd_review_report)
    ss = sub.add_parser("split")
    ss.add_argument("--seed", type=int, required=True)
    ss.set_defaults(fn=cmd_split)
    a = p.parse_args()
    if a.dir is None:
        try:
            a.dir = str(be.default_dir())
        except FileNotFoundError:
            if a.cmd not in ("copy", "pool"):
                sys.exit("No blind-v1 folder found here or in the main checkout. Pass --dir <path>.")
            root = be.main_checkout() or Path(".")
            a.dir = str(root / be.REL_DIR)
    a.fn(a)


if __name__ == "__main__":
    main()
