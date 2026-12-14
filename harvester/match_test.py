"""E1 match test: how well do word grouping and vector similarity decide "same story"?

Research tooling, not part of the daily run. Steps (each a subcommand; all read the
database READ-ONLY, so point `--db` at a copy):

  build-pool   sample story pairs (merged by today's grouping, near-misses by words,
               near-misses by vectors, a few extra hard-case candidates). Writes
               pool.jsonl (titles + openings only: this is all the blind labeller sees)
               and pool_private.json (ids, feeds, scores: never shown to the labeller).
  embed-pool   embed every pool story with BOTH text recipes (CPU server) into vectors.npz.
  select       once labels.jsonl exists, pick ~200 labelled pairs with the hard-case
               quotas and the per-feed cap -> selected.json.
  review       terminal spot check of 10 selected pairs (same flow as blind_label.review_cli).
  score        methods (a)-(d) for each recipe, thresholds, errors, calibration, wire
               copies -> the markdown report.

Labels (labels.jsonl, one JSON per line): {"pair_id", "label", "case", "update", "reason"}
with label in LABELS and case in CASES or "none".

The pure scoring helpers at the top have unit tests (tests/test_match_test.py); the
database and server steps are exercised on a database copy. NumPy is used only for the
all-pairs vector search and is imported lazily.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from harvester.cluster import _article_features, _compute_idf, _idf_cosine
from harvester.embed import percentile

LABELS = ("same event", "related but different event", "unrelated")
CASES: dict[str, str] = {  # case -> expected outcome
    "same_event_different_outlets": "merge",
    "same_event_different_framing": "merge",
    "same_event_updated_figures": "merge",
    "proposal_vs_action": "separate",
    "same_subject_different_event": "separate",
    "same_kind_different_country": "separate",
    "monthly_figure_vs_last_month": "separate",
    "historical_vs_current": "separate",
    "wire_report_many_outlets": "merge",
}
MIN_PER_CASE = 5

# ---------------------------------------------------------------- scoring helpers


def confusion(pred: dict[str, bool], truth: dict[str, bool]) -> dict[str, float]:
    """Counts, precision and recall for "merge" over the pairs in `truth`."""
    tp = fp = fn = tn = 0
    for k, t in truth.items():
        p = pred[k]
        if p and t:
            tp += 1
        elif p and not t:
            fp += 1
        elif t:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 1.0  # nothing merged, nothing wrong
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": precision, "recall": recall}


def best_threshold(
    scores: dict[str, float], truth: dict[str, bool], min_precision: float = 0.95
) -> tuple[float, bool]:
    """Lowest threshold (so highest recall) whose precision is at least `min_precision`.
    Returns (threshold, met). When no threshold reaches it, returns the one with the best
    precision (ties -> more recall) and met=False."""
    cands = sorted({s for s in scores.values()}, reverse=True)
    best: tuple[float, bool] | None = None
    fallback: tuple[float, float, float] | None = None  # (precision, recall, t)
    for t in cands:
        c = confusion({k: v >= t for k, v in scores.items()}, truth)
        if c["tp"] == 0:
            continue
        if c["precision"] >= min_precision:
            best = (t, True)  # keep lowering: a later (lower) t that still qualifies wins
        key = (c["precision"], c["recall"], t)
        if fallback is None or key[:2] > fallback[:2]:
            fallback = key
    if best:
        return best
    if fallback:
        return fallback[2], False
    return (max(cands) + 1e-6 if cands else 1.0), False


_MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december", "monday", "tuesday", "wednesday",
           "thursday", "friday", "saturday", "sunday"}
_NOT_NAMES = _MONTHS | {"the", "this", "that", "these", "those", "his", "her", "its", "their",
                        "after", "when", "while", "with", "from", "says", "said", "new", "how",
                        "why", "what", "who", "here", "there", "will", "have", "has", "but",
                        "and", "for", "are", "was", "were", "not", "you", "our", "can", "may"}


def names_and_numbers(text: str) -> set[str]:
    """Capitalised words that are not sentence-initial, and numerals (years excluded)."""
    out: set[str] = set()
    for sent in re.split(r"(?<=[.!?:])\s+|\n+", text):
        words = re.findall(r"[A-Za-z][A-Za-z'’-]*|\d[\d,.]*\d|\d", sent)
        for i, w in enumerate(words):
            if w[0].isdigit():
                core = w.replace(",", "")
                if re.fullmatch(r"(19|20)\d\d", core):
                    continue
                if len(core) >= 2 or "." in core:
                    out.add(core)
            elif i > 0 and w[0].isupper() and len(w) >= 3 and w.lower() not in _NOT_NAMES:
                out.add(w.lower())
    return out


def shares_name_or_number(text_a: str, text_b: str) -> bool:
    return bool(names_and_numbers(text_a) & names_and_numbers(text_b))


def _shingles(text: str, n: int = 4, words: int = 120) -> set[tuple[str, ...]]:
    w = re.findall(r"[a-z0-9]+", text.lower())[:words]
    return {tuple(w[i : i + n]) for i in range(max(0, len(w) - n + 1))}


def is_wire_copy(text_a: str, text_b: str, threshold: float = 0.5) -> bool:
    """Near-identical opening text (the same wire report under two outlets)."""
    a, b = _shingles(text_a), _shingles(text_b)
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= threshold


def wire_clusters(clusters: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Groups that hold the same wire text under 2+ outlets. Members need `feed_name` and
    `text`. Also reports how many outlets the inflated count adds."""
    hit = 0
    extra = 0
    examples: list[str] = []
    for cid, members in clusters.items():
        groups: list[list[dict[str, Any]]] = []
        for m in members:
            for g in groups:
                if is_wire_copy(g[0]["text"], m["text"]):
                    g.append(m)
                    break
            else:
                groups.append([m])
        dup = [g for g in groups if len({m["feed_name"] for m in g}) >= 2]
        if dup:
            hit += 1
            extra += sum(len({m["feed_name"] for m in g}) - 1 for g in dup)
            if len(examples) < 5:
                examples.append(cid)
    return {"groups_with_wire_copies": hit, "groups": len(clusters), "extra_outlets_counted": extra,
            "examples": examples}


def selected_pairs(
    pool: dict[str, dict[str, Any]],
    labels: dict[str, dict[str, Any]],
    n: int = 200,
    seed: int = 20261214,
    feed_cap: float = 0.10,
) -> list[str]:
    """Choose ~n labelled pairs: >= MIN_PER_CASE of each hard case where the pool has them,
    about half merged by today's grouping and half not, and no feed in more than feed_cap
    of the pairs (a pair counts once for each feed it touches)."""
    rng = random.Random(seed)
    ids = [p for p in sorted(pool) if p in labels and labels[p]["label"] in LABELS]
    rng.shuffle(ids)
    cap = max(1, math.ceil(feed_cap * n))
    feed_n: Counter[str] = Counter()
    chosen: list[str] = []
    seen: set[str] = set()

    def feeds(p: str) -> set[str]:
        return {pool[p]["feed_a"], pool[p]["feed_b"]}

    def take(p: str) -> bool:
        if p in seen or any(feed_n[f] >= cap for f in feeds(p)):
            return False
        seen.add(p)
        chosen.append(p)
        feed_n.update(feeds(p))
        return True

    for case in CASES:  # hard cases first
        got = 0
        for p in ids:
            if got >= MIN_PER_CASE:
                break
            if labels[p].get("case") == case and take(p):
                got += 1
    half = n // 2
    for want_merged, quota in ((True, half), (False, n - half)):
        have = sum(1 for p in chosen if pool[p]["a_merged"] == want_merged)
        for p in ids:
            if have >= quota:
                break
            if pool[p]["a_merged"] == want_merged and take(p):
                have += 1
    return chosen


def truth_of(label: dict[str, Any]) -> bool:
    return label["label"] == "same event"


def cv_threshold_scores(
    scores: dict[str, float], truth: dict[str, bool], accept: Callable[[str], bool] | None = None,
    folds: int = 5, seed: int = 7, min_precision: float = 0.95,
) -> dict[str, float]:
    """Honest estimate: choose the threshold on 4/5 of the pairs, apply it to the other 1/5."""
    keys = sorted(truth)
    random.Random(seed).shuffle(keys)
    pred: dict[str, bool] = {}
    for f in range(folds):
        test = set(keys[f::folds])
        train = {k: truth[k] for k in keys if k not in test}
        t, _ = best_threshold({k: scores[k] for k in train}, train, min_precision)
        for k in test:
            pred[k] = scores[k] >= t and (accept(k) if accept else True)
    return confusion(pred, truth)


def method_predictions(
    pairs: Sequence[str],
    cos: dict[str, float],
    a_merged: dict[str, bool],
    shares: dict[str, bool],
    t_b: float,
    t_c: float,
) -> dict[str, dict[str, bool]]:
    return {
        "a: word grouping": {k: a_merged[k] for k in pairs},
        "b: vectors": {k: cos[k] >= t_b for k in pairs},
        "c: vectors + shared name/number": {k: cos[k] >= t_c and shares[k] for k in pairs},
        "d: a OR b": {k: a_merged[k] or cos[k] >= t_b for k in pairs},
    }


def grouping_decision(a: dict[str, float], other: dict[str, float]) -> bool:
    """The brief's rule: switch only if `other` beats (a) on both precision and recall,
    or gains >= 10 points of recall at equal or better precision."""
    both = other["precision"] > a["precision"] and other["recall"] > a["recall"]
    gain = other["recall"] - a["recall"] >= 0.10 - 1e-9 and other["precision"] >= a["precision"]
    return both or gain


# ---------------------------------------------------------------- data


def open_ro(db: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def load_articles(db: str | Path, days: int = 30) -> list[dict[str, Any]]:
    from datetime import UTC, datetime, timedelta

    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    con = open_ro(db)
    try:
        rows = con.execute(
            "SELECT a.id, a.feed_name, a.title, a.published_at, a.fetched_at, a.cluster_id, "
            "a.extracted_text, a.summary, e.summary AS enrich_summary, e.tags "
            "FROM articles a JOIN enrichments e ON e.article_id = a.id "
            "WHERE a.status='enriched' AND a.fetched_at >= ? AND e.tier != 'NOISE'",
            (since,),
        ).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        d = dict(r)
        d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
        d["opening"] = opening_of(d)
        out.append(d)
    return out


def _strip(text: str | None) -> str:
    t = (text or "").replace("[feed summary]", " ")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()


def opening_of(a: dict[str, Any], words: int = 150) -> str:
    """The story's own opening: article text, else the feed's description. Never an LLM field."""
    body = _strip(a.get("extracted_text")) or _strip(a.get("summary"))
    parts = body.split()
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


def pair_key(a: str, b: str) -> str:
    x, y = sorted((a, b))
    return f"{x}|{y}"


# ---------------------------------------------------------------- build-pool


def build_pool(
    db: str | Path, out_dir: str | Path, seed: int = 20261214, size: int = 360, days: int = 30
) -> dict[str, Any]:
    """Sample candidate pairs. Needs vectors in the (copied) database for the vector
    near-misses, i.e. embed-backfill must have run on the copy."""
    import numpy as np

    from harvester.embed import recipe_model, unpack_vector

    rng = random.Random(seed)
    arts = load_articles(db, days)
    by_id = {a["id"]: a for a in arts}
    feats = {a["id"]: _article_features(a) for a in arts}
    idf = _compute_idf(list(feats.values()))
    ts = {a["id"]: (a["published_at"] or a["fetched_at"] or "") for a in arts}
    clusters: dict[str, list[str]] = {}
    for a in arts:
        clusters.setdefault(a["cluster_id"] or a["id"], []).append(a["id"])

    # 1. pairs today's grouping merged: each member against its cluster's founder
    merged: list[tuple[str, str, str]] = []
    for cid, members in clusters.items():
        if len(members) < 2:
            continue
        founder = cid if cid in by_id else members[0]
        merged += [(founder, m, "merged") for m in members if m != founder]

    # 2. word near-misses and extra hard-case candidates, 3. vector near-misses
    ids = sorted(by_id, key=lambda i: ts[i])
    cluster_of = {i: (by_id[i]["cluster_id"] or i) for i in ids}
    word_near: list[tuple[str, str, str]] = []
    hard: list[tuple[str, str, str]] = []
    for ix, i in enumerate(ids):
        for j in ids[ix + 1 : ix + 400]:
            if cluster_of[i] == cluster_of[j] or abs(_day(ts[i]) - _day(ts[j])) > 3:
                continue
            shared = feats[i] & feats[j]
            if len(shared) < 2:
                continue
            s = _idf_cosine(feats[i], feats[j], idf)
            if 0.12 <= s < 0.25:
                word_near.append((i, j, "word_near_miss"))
            elif s >= 0.5:  # high word overlap yet not merged, e.g. other window, or numbers differ
                hard.append((i, j, "word_high_not_merged"))

    vec_model = recipe_model("title+summary")
    con = open_ro(db)
    try:
        vrows = con.execute("SELECT article_id, vector FROM embeddings WHERE model = ?", (vec_model,)).fetchall()
    finally:
        con.close()
    vec_ids = [r["article_id"] for r in vrows if r["article_id"] in by_id]
    vec_near: list[tuple[str, str, str]] = []
    if vec_ids:
        mat = np.array([unpack_vector(r["vector"]) for r in vrows if r["article_id"] in by_id], dtype=np.float32)
        sims = mat @ mat.T
        n = len(vec_ids)
        for x in range(n):
            row = sims[x]
            for y in np.argsort(-row)[:6]:
                y = int(y)
                if y <= x:
                    continue
                i, j = vec_ids[x], vec_ids[y]
                if cluster_of[i] != cluster_of[j] and abs(_day(ts[i]) - _day(ts[j])) <= 3 and row[y] >= 0.55:
                    vec_near.append((i, j, "vector_near_miss"))

    def sample(lst: list[tuple[str, str, str]], k: int) -> list[tuple[str, str, str]]:
        lst = list(dict.fromkeys(lst))
        rng.shuffle(lst)
        return lst[:k]

    picked: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    feed_n: Counter[str] = Counter()
    cap = math.ceil(0.12 * size)
    for kind, k in ((merged, int(size * 0.40)), (word_near, int(size * 0.20)),
                    (vec_near, int(size * 0.30)), (hard, int(size * 0.10))):
        got = 0
        for i, j, why in sample(kind, len(kind)):
            key = pair_key(i, j)
            fa, fb = by_id[i]["feed_name"], by_id[j]["feed_name"]
            if key in seen or feed_n[fa] >= cap or feed_n[fb] >= cap:
                continue
            seen.add(key)
            picked.append((i, j, why))
            feed_n.update({fa, fb})
            got += 1
            if got >= k:
                break
    rng.shuffle(picked)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    public: list[dict[str, Any]] = []
    private: dict[str, dict[str, Any]] = {}
    for n_, (i, j, why) in enumerate(picked, 1):
        if rng.random() < 0.5:
            i, j = j, i  # which side is "A" carries no information
        pid = f"p{n_:03d}"
        a, b = by_id[i], by_id[j]
        public.append({"pair_id": pid,
                       "a": {"title": a["title"], "opening": a["opening"]},
                       "b": {"title": b["title"], "opening": b["opening"]}})
        private[pid] = {"a_id": i, "b_id": j, "feed_a": a["feed_name"], "feed_b": b["feed_name"],
                        "a_merged": cluster_of[i] == cluster_of[j], "why": why,
                        "word_sim": round(_idf_cosine(feats[i], feats[j], idf), 4)}
    (out / "pool.jsonl").write_text("\n".join(json.dumps(p, ensure_ascii=False) for p in public) + "\n", encoding="utf-8")
    (out / "pool_private.json").write_text(json.dumps(private, indent=1), encoding="utf-8")
    # a random sample of stories for the "unrelated pairs" percentile
    sample_ids = rng.sample(sorted(by_id), min(400, len(by_id)))
    (out / "random_sample.json").write_text(json.dumps(sample_ids), encoding="utf-8")
    stats = {"articles": len(arts), "pairs": len(public), "merged_available": len(merged),
             "word_near_available": len(word_near), "vector_near_available": len(vec_near),
             "high_word_available": len(hard), "with_vectors": len(vec_ids)}
    print(json.dumps(stats))
    return stats


_HISTORY = re.compile(r"\b(anniversary|years ago|decades? ago|on this day|remembered|a look back|history|"
                      r"retrospective|\d0 years)\b", re.I)


def topup_pool(db: str | Path, out_dir: str | Path, seed: int = 20261215, per_kind: int = 40) -> int:
    """More candidates for the hard cases the first pool lacked (wire copies, monthly
    figures, another country, history). Appends to pool.jsonl / pool_private.json with new
    pair ids and also writes topup.jsonl (only the new, blind rows) for the labeller."""
    rng = random.Random(seed)
    d = Path(out_dir)
    arts = load_articles(db, 30)
    by_id = {a["id"]: a for a in arts}
    feats = {a["id"]: _article_features(a) for a in arts}
    idf = _compute_idf(list(feats.values()))
    ts = {a["id"]: _day(a["published_at"] or a["fetched_at"] or "") for a in arts}
    cl = {a["id"]: (a["cluster_id"] or a["id"]) for a in arts}
    order = sorted(by_id, key=lambda i: ts[i])
    kinds: dict[str, list[tuple[str, str]]] = {"wire": [], "monthly": [], "country": [], "history": []}
    for ix, i in enumerate(order):
        for j in order[ix + 1 :]:
            gap = ts[j] - ts[i]
            sim = None
            if gap <= 3 and by_id[i]["feed_name"] != by_id[j]["feed_name"] and len(by_id[i]["opening"]) > 200:
                if is_wire_copy(by_id[i]["opening"], by_id[j]["opening"]):
                    kinds["wire"].append((i, j))
            if gap <= 3:
                if feats[i] & feats[j]:
                    sim = _idf_cosine(feats[i], feats[j], idf)
                if sim is not None and 0.25 <= sim < 0.7:
                    ni, nj = names_and_numbers(by_id[i]["title"]), names_and_numbers(by_id[j]["title"])
                    if len(feats[i] & feats[j]) >= 3 and ni and nj and not (ni & nj):
                        kinds["country"].append((i, j))
            elif 18 <= gap <= 40:
                if len(feats[i] & feats[j]) >= 3 and _idf_cosine(feats[i], feats[j], idf) >= 0.3:
                    kinds["monthly"].append((i, j))
            if gap <= 30 and (_HISTORY.search(by_id[i]["title"] + by_id[i]["opening"][:300])
                              or _HISTORY.search(by_id[j]["title"] + by_id[j]["opening"][:300])):
                if len(feats[i] & feats[j]) >= 2 and gap <= 10:
                    kinds["history"].append((i, j))
    private = json.loads((d / "pool_private.json").read_text(encoding="utf-8"))
    have = {pair_key(p["a_id"], p["b_id"]) for p in private.values()}
    rows = [json.loads(line) for line in (d / "pool.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    n_new = 0
    topup: list[dict[str, Any]] = []
    for kind, lst in kinds.items():
        lst = list(dict.fromkeys(lst))
        rng.shuffle(lst)
        print(f"{kind}: {len(lst)} candidates")
        got = 0
        for i, j in lst:
            if pair_key(i, j) in have:
                continue
            have.add(pair_key(i, j))
            pid = f"p{len(private) + 1:03d}"
            a, b = by_id[i], by_id[j]
            row = {"pair_id": pid, "a": {"title": a["title"], "opening": a["opening"]},
                   "b": {"title": b["title"], "opening": b["opening"]}}
            private[pid] = {"a_id": i, "b_id": j, "feed_a": a["feed_name"], "feed_b": b["feed_name"],
                            "a_merged": cl[i] == cl[j], "why": f"topup_{kind}", "word_sim": 0.0}
            rows.append(row)
            topup.append(row)
            got += 1
            if got >= per_kind:
                break
    (d / "pool.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    (d / "pool_private.json").write_text(json.dumps(private, indent=1), encoding="utf-8")
    (d / "topup.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in topup) + "\n", encoding="utf-8")
    ids = {x for r in topup for x in (private[r["pair_id"]]["a_id"], private[r["pair_id"]]["b_id"])}
    (d / "topup_ids.json").write_text(json.dumps(sorted(ids)), encoding="utf-8")
    return len(topup)


def _day(iso: str) -> float:
    from datetime import datetime

    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() / 86400
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- embed-pool


def embed_pool(db: str | Path, out_dir: str | Path, profile: str) -> None:
    """Both text recipes for every pool story and the random sample, from the CPU server."""
    import numpy as np

    from harvester.config import load_profile
    from harvester.embed import RECIPES, EmbeddingServer, document_input

    out = Path(out_dir)
    private = json.loads((out / "pool_private.json").read_text(encoding="utf-8"))
    ids = {p["a_id"] for p in private.values()} | {p["b_id"] for p in private.values()}
    ids |= set(json.loads((out / "random_sample.json").read_text(encoding="utf-8")))
    arts = {a["id"]: a for a in load_articles(db, 60) if a["id"] in ids}
    order = sorted(arts)
    cfg = load_profile(profile).embeddings
    import time

    result: dict[str, Any] = {"ids": np.array(order)}
    with EmbeddingServer(cfg) as server:
        if not server.ok:
            raise SystemExit("embedding server did not start")
        for recipe in RECIPES:
            t0 = time.monotonic()
            vecs: list[list[float]] = []
            for i in range(0, len(order), cfg.batch_size):
                vecs += server.client.embed([document_input(arts[x], recipe) for x in order[i : i + cfg.batch_size]])
            result[recipe] = np.array(vecs, dtype=np.float32)
            print(f"{recipe}: {len(order)} stories in {time.monotonic() - t0:.1f}s")
    np.savez(out / "vectors.npz", **result)


# ---------------------------------------------------------------- labels, select, review


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_labels(path: str | Path) -> dict[str, dict[str, Any]]:
    """pair_id -> latest label row. Rejects an unknown label or case."""
    out: dict[str, dict[str, Any]] = {}
    for r in read_jsonl(path):
        if r["label"] not in LABELS:
            raise ValueError(f"{r['pair_id']}: unknown label {r['label']!r}")
        if r.get("case", "none") not in (*CASES, "none"):
            raise ValueError(f"{r['pair_id']}: unknown case {r['case']!r}")
        out[r["pair_id"]] = r
    return out


def review_cli(out_dir: str | Path, n: int = 10, seed: int = 11,
               input_fn: Callable[[str], str] = input, print_fn: Callable[..., None] = print) -> None:
    """Terminal spot check, same flow as blind_label.review_cli: shows two stories, you
    answer 1/2/3, every answer is appended to review.jsonl, q saves and quits, re-running resumes.
    Claude's label is not shown until you have answered."""
    import textwrap

    d = Path(out_dir)
    selected = json.loads((d / "selected.json").read_text(encoding="utf-8"))
    pool = {p["pair_id"]: p for p in read_jsonl(d / "pool.jsonl")}
    labels = read_labels(d / "labels.jsonl")
    pick = random.Random(seed).sample(selected, min(n, len(selected)))
    done = {r["pair_id"] for r in read_jsonl(d / "review.jsonl")}
    names = {"1": LABELS[0], "2": LABELS[1], "3": LABELS[2]}
    for pos, pid in enumerate(pick):
        if pid in done:
            continue
        p = pool[pid]
        print_fn("\n" + "=" * 78)
        print_fn(f"[{pos + 1}/{len(pick)}]")
        for side in ("a", "b"):
            print_fn(f"\n{side.upper()}: " + textwrap.fill(p[side]["title"].upper(), 76))
            print_fn(textwrap.fill(p[side]["opening"][:900], 78))
        print_fn("\n1 same event   2 related but different event   3 unrelated   |   q save and quit")
        while True:
            ans = input_fn("> ").strip().lower()
            if ans in names:
                row = {"pair_id": pid, "label": names[ans]}
                with (d / "review.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row) + "\n")
                print_fn(f"(Claude said: {labels[pid]['label']})")
                break
            if ans == "q":
                print_fn("Saved. Run the same command to resume.")
                return
    rv = {r["pair_id"]: r["label"] for r in read_jsonl(d / "review.jsonl")}
    agree = sum(1 for k, v in rv.items() if v == labels[k]["label"])
    same_agree = sum(1 for k, v in rv.items() if (v == "same event") == truth_of(labels[k]))
    print_fn(f"\nDone: {agree}/{len(rv)} exact agreements; {same_agree}/{len(rv)} agree on same-event or not.")


# ---------------------------------------------------------------- score + report


def _fmt(c: dict[str, float]) -> str:
    return (f"{c['precision']:.1%} | {c['recall']:.1%} | {int(c['tp'])} | {int(c['fp'])} | "
            f"{int(c['fn'])} | {int(c['tn'])}")


def score(out_dir: str | Path, db: str | Path, report: str | Path | None) -> dict[str, Any]:
    import numpy as np

    d = Path(out_dir)
    private = json.loads((d / "pool_private.json").read_text(encoding="utf-8"))
    labels = read_labels(d / "labels.jsonl")
    pool = {p["pair_id"]: p for p in read_jsonl(d / "pool.jsonl")}
    chosen = json.loads((d / "selected.json").read_text(encoding="utf-8"))
    npz = np.load(d / "vectors.npz", allow_pickle=False)
    ids = [str(x) for x in npz["ids"]]
    row = {i: n for n, i in enumerate(ids)}
    truth = {k: truth_of(labels[k]) for k in chosen}
    arts = {a["id"]: a for a in load_articles(db, 60)}
    text = {k: {s: pool[k][s]["title"] + ". " + pool[k][s]["opening"] for s in "ab"} for k in chosen}
    shares = {k: shares_name_or_number(text[k]["a"], text[k]["b"]) for k in chosen}
    a_merged = {k: private[k]["a_merged"] for k in chosen}

    results: dict[str, Any] = {}
    for recipe in ("title+text", "title+summary"):
        mat = npz[recipe]
        cos = {k: float(mat[row[private[k]["a_id"]]] @ mat[row[private[k]["b_id"]]]) for k in chosen}
        t_b, met_b = best_threshold(cos, truth)
        c_scores = {k: (cos[k] if shares[k] else -1.0) for k in chosen}
        t_c, met_c = best_threshold(c_scores, truth)
        preds = method_predictions(chosen, cos, a_merged, shares, t_b, t_c)
        rows = {name: confusion(p, truth) for name, p in preds.items()}
        cv = {"b: vectors": cv_threshold_scores(cos, truth),
              "c: vectors + shared name/number": cv_threshold_scores(c_scores, truth)}
        # calibration: lo = p95 of random unrelated pairs, hi = median of confirmed merged pairs
        sample = [row[i] for i in json.loads((d / "random_sample.json").read_text(encoding="utf-8")) if i in row]
        rng = random.Random(3)
        rand = []
        for _ in range(20000):
            x, y = rng.sample(sample, 2)
            ax, ay = arts.get(ids[x]), arts.get(ids[y])
            if ax and ay and (ax["cluster_id"] or ax["id"]) == (ay["cluster_id"] or ay["id"]):
                continue
            rand.append(float(mat[x] @ mat[y]))
        confirmed = [cos[k] for k in chosen if a_merged[k] and truth[k]]
        results[recipe] = {
            "t_b": t_b, "t_b_met": met_b, "t_c": t_c, "t_c_met": met_c, "rows": rows, "cv": cv, "preds": preds,
            "cos": cos, "sim_lo": percentile(rand, 95), "sim_hi": percentile(confirmed, 50) if confirmed else None,
            "random_pairs": len(rand), "confirmed_pairs": len(confirmed),
        }
    best = max(results, key=lambda r: (results[r]["rows"]["c: vectors + shared name/number"]["recall"]
                                       + results[r]["rows"]["b: vectors"]["recall"]))
    if report:
        _write_report(report, results, best, chosen, labels, private, text, truth, d, db)
    return results


def _write_report(report: str | Path, results: dict[str, Any], best: str, chosen: list[str],
                  labels: dict[str, dict[str, Any]], private: dict[str, Any],
                  text: dict[str, dict[str, str]], truth: dict[str, bool], d: Path,
                  db: str | Path) -> None:
    L: list[str] = ["# E1 match test", "", f"{len(chosen)} labelled pairs; positives (same event): "
                    f"{sum(truth.values())}; labelled blind by Claude, spot-checked by the owner.", ""]
    cases = Counter(labels[k].get("case", "none") for k in chosen)
    L += ["## Hard cases in the sample", "", "| case | expected | pairs |", "|---|---|---|"]
    L += [f"| {c} | {e} | {cases.get(c, 0)} |" for c, e in CASES.items()]
    L.append("")
    for recipe, r in results.items():
        L += [f"## Recipe `{recipe}`" + ("  (better)" if recipe == best else ""), "",
              f"Thresholds (precision >= 95%): b = {r['t_b']:.3f}{'' if r['t_b_met'] else ' (NOT reached)'}, "
              f"c = {r['t_c']:.3f}{'' if r['t_c_met'] else ' (NOT reached)'}", "",
              "| method | precision | recall | TP | FP | FN | TN |", "|---|---|---|---|---|---|---|"]
        L += [f"| {n} | {_fmt(c)} |" for n, c in r["rows"].items()]
        L += ["", "Cross-validated (threshold chosen on other folds):", "",
              "| method | precision | recall |", "|---|---|---|"]
        L += [f"| {n} | {c['precision']:.1%} | {c['recall']:.1%} |" for n, c in r["cv"].items()]
        a = r["rows"]["a: word grouping"]
        L += ["", "Switch grouping? " + ", ".join(
            f"{n.split(':')[0]}: {'YES' if grouping_decision(a, r['rows'][n]) else 'no'}"
            for n in ("b: vectors", "d: a OR b")), "",
            f"Calibration: sim_lo (95th pct of {r['random_pairs']} random pairs) = {r['sim_lo']:.3f}; "
            f"sim_hi (median of {r['confirmed_pairs']} confirmed merged pairs) = "
            f"{r['sim_hi'] if r['sim_hi'] is None else round(r['sim_hi'], 3)}", ""]
        per_method: list[list[str]] = []
        for name, pred in r["preds"].items():
            lst = []
            for k in chosen:
                if pred[k] != truth[k]:
                    kind = "false merge" if pred[k] else "missed merge"
                    lst.append(f"- {name.split(':')[0]} {kind} `{k}` (cos {r['cos'][k]:.2f}; Claude: "
                               f"{labels[k]['label']}; {labels[k].get('reason', '')}) — "
                               f"A: {text[k]['a'][:90]} / B: {text[k]['b'][:90]}")
            per_method.append(lst)
        errs = [e for group in zip(*[iter(x) for x in per_method], strict=False) for e in group]
        for lst in per_method:  # then whatever is left, so 20 are always shown when they exist
            errs += [e for e in lst if e not in errs]
        L += ["20 example errors:", "", *errs[:20], ""]
    Path(report).write_text("\n".join(L) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- cli


def main(argv: Iterable[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m harvester.match_test")
    ap.add_argument("step", choices=["build-pool", "topup-pool", "embed-pool", "select", "review", "score"])
    ap.add_argument("--db", help="a COPY of the database (opened read-only)")
    ap.add_argument("--out", default="output/e1-match-test")
    ap.add_argument("--profile", default="configs/profiles/daily-briefing.yaml")
    ap.add_argument("--report", default=None)
    ap.add_argument("--size", type=int, default=360)
    args = ap.parse_args(list(argv) if argv is not None else None)
    out = Path(args.out)
    if args.step == "build-pool":
        build_pool(args.db, out, size=args.size)
    elif args.step == "topup-pool":
        print(topup_pool(args.db, out), "new pairs")
    elif args.step == "embed-pool":
        embed_pool(args.db, out, args.profile)
    elif args.step == "select":
        pool = json.loads((out / "pool_private.json").read_text(encoding="utf-8"))
        ids = selected_pairs(pool, read_labels(out / "labels.jsonl"))
        (out / "selected.json").write_text(json.dumps(ids), encoding="utf-8")
        print(f"selected {len(ids)} pairs")
    elif args.step == "review":
        review_cli(out)
    else:
        score(out, args.db, args.report)


if __name__ == "__main__":
    main()
