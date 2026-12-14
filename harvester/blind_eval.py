"""Blind answer key for the model retest (step A).

A hand-labelled set of stories that no model picked or checked. Three parts:

* pool builder   - picks ~150 stories from a COPY of the live database, mixing
                   a "flagged" pool (production T1/T2, a keyword rule, other models'
                   saved bench results) with a random pool. Writes pool.jsonl (what the
                   labelling page may show) and pool_private.json (production tiers
                   and why each story was picked; the owner never sees this).
* split          - once labelled, a seeded split into tuning.jsonl and final.jsonl,
                   stratified by the owner's label, plus manifest.json with SHA-256s.
* loader         - load_tuning() / load_final(); the final half needs BLIND_FINAL=1.

(Named blind_eval, not eval/blind, because harvester/eval.py is the golden-set runner.)
Standard library only. No LLM calls.
"""

from __future__ import annotations

import glob
import hashlib
import html
import json
import os
import random
import re
import sqlite3
import subprocess
from collections import Counter
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

REL_DIR = Path("output/eval/blind-v1")


def main_checkout() -> Path | None:
    """Root of the main checkout, even when run from a git worktree (output/ lives there)."""
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, check=True).stdout.strip()
        return Path(common).parent
    except (OSError, subprocess.CalledProcessError):
        return None


def default_dir() -> Path:
    """BLIND_DIR, else ./output/eval/blind-v1, else the main checkout's. Clear error otherwise."""
    env = os.environ.get("BLIND_DIR")
    if env:
        return Path(env)
    if REL_DIR.exists():
        return REL_DIR
    root = main_checkout()
    if root and (root / REL_DIR).exists():
        return root / REL_DIR
    raise FileNotFoundError(f"{REL_DIR} not found here or in the main checkout; pass --dir or set BLIND_DIR")


DEFAULT_DIR = REL_DIR  # kept for callers; use default_dir() to resolve
LABELS = ("T1", "T2", "T3", "NOISE", "NOT_ARTICLE")  # Critical, Notable, T3, Noise, not an article
FINAL_ENV = "BLIND_FINAL"
STORY_KEYS = ("id", "feed_name", "url", "published_at", "title", "text")

# ---------------------------------------------------------------- text helpers


class _Strip(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    p = _Strip()
    p.feed(raw)
    p.close()
    return re.sub(r"\s+", " ", html.unescape(" ".join(p.parts))).strip()


def story_text(extracted_text: str | None, summary: str | None) -> str:
    """The article's own text, or the feed's description. Never an LLM field:
    articles.summary is the feed description (enrichments.summary is the model's)."""
    body = strip_html(extracted_text) if extracted_text and len(extracted_text.strip()) >= 200 else ""
    return body or strip_html(summary) or strip_html(extracted_text)


def opening(text: str, words: int = 150) -> str:
    parts = text.split()
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


_TOK = re.compile(r"[a-z0-9]{3,}")
_STOP = frozenset("the and for with that this from after over into about says said will new its are was has have".split())


def title_tokens(title: str) -> frozenset[str]:
    return frozenset(t for t in _TOK.findall(title.lower()) if t not in _STOP)


def similar(a: frozenset[str], b: frozenset[str], threshold: float = 0.6) -> bool:
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= threshold


# ------------------------------------------------------------- keyword rule

KEYWORD_GROUPS: dict[str, re.Pattern[str]] = {
    "war_attack": re.compile(
        r"\b(war|airstrikes?|air strikes?|missiles?|drone strikes?|shelling|invasion|invades?|"
        r"ceasefire|cease-fire|troops|killed in|attack(?:s|ed)?|bombing|bombs?|hostages?|"
        r"massacre|terror(?:ist|ism)?|shooting)\b", re.I),
    "disaster": re.compile(
        r"\b(earthquake|tsunami|hurricane|typhoon|cyclone|wildfires?|flood(?:s|ing)?|"
        r"volcano|eruption|death toll|plane crash|train crash|explosion|landslide)\b", re.I),
    "election_gov": re.compile(
        r"\b(election|elections|vote count|wins presidency|prime minister|president resigns?|"
        r"resigns?|coup|impeach\w*|government collapses?|parliament|no-confidence|"
        r"state of emergency|sanctions)\b", re.I),
    "markets_cb": re.compile(
        r"\b(federal reserve|the fed|fed holds|rate cut|rate hike|interest rates?|"
        r"central bank|ecb|bank of england|bank of japan|inflation|cpi|jobs report|"
        r"stocks? (?:plunge|tumble|surge|soar|sink)|s&p 500|nikkei|ftse|market rout|"
        r"bankruptcy|files for bankruptcy|acquires?|to acquire|takeover|billion deal)\b", re.I),
    "deaths": re.compile(
        r"\b(dies|dead at|died at|death of|obituary|has died|passes away|killed)\b", re.I),
    "court": re.compile(
        r"\b(supreme court|court rules?|ruling|ruled|verdict|convicted|sentenced|"
        r"landmark|indicted|charged with|appeals court)\b", re.I),
}


def keyword_groups(title: str, feed_text: str) -> list[str]:
    blob = f"{title}\n{feed_text}"
    return [name for name, pat in KEYWORD_GROUPS.items() if pat.search(blob)]


# ------------------------------------------------------------ candidate load


def load_bench_flags(output_dir: str | Path) -> dict[str, list[str]]:
    """article id -> labels of other models that rated it T1/T2 in saved bench_model.py output."""
    flags: dict[str, list[str]] = {}
    for f in glob.glob(str(Path(output_dir) / "**" / "bench_*.json"), recursive=True):
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
            label = str(d.get("label", Path(f).stem))
            for r in (d.get("batch") or {}).get("results", []):
                if (r.get("pred") or {}).get("tier") in ("T1", "T2") and r.get("item"):
                    flags.setdefault(r["item"], []).append(label)
        except (OSError, ValueError, AttributeError):
            continue
    return flags


def golden_exclusions(golden_dir: str | Path) -> tuple[set[str], set[str]]:
    ids: set[str] = set()
    urls: set[str] = set()
    for f in Path(golden_dir).glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        ids.add(str(d.get("id", f.stem)))
        if d.get("url"):
            urls.add(d["url"])
    return ids, urls


def read_candidates(db_path: str | Path, start: str, end: str, min_chars: int = 60) -> list[dict[str, Any]]:
    """Enriched stories published in [start, end). Opens the copy read-only."""
    uri = "file:" + str(Path(db_path).resolve()).replace("\\", "/") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            """SELECT a.id, a.feed_name, a.url, a.published_at, a.title, a.extracted_text,
                      a.summary, a.cluster_id, e.tier AS prod_tier
               FROM articles a JOIN enrichments e ON e.article_id = a.id
               WHERE a.published_at >= ? AND a.published_at < ?""",
            (start, end),
        ).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        text = story_text(r["extracted_text"], r["summary"])
        if len(text) < min_chars or not (r["title"] or "").strip():
            continue
        out.append({
            "id": r["id"], "feed_name": r["feed_name"], "url": r["url"],
            "published_at": r["published_at"], "title": r["title"].strip(), "text": text,
            "cluster_id": r["cluster_id"], "prod_tier": r["prod_tier"],
            "feed_text": strip_html(r["summary"]),
        })
    return out


# ------------------------------------------------------------- pool builder


def _weighted_order(items: list[tuple[dict, float]], rng: random.Random) -> list[dict]:
    """Seeded weighted shuffle (Efraimidis-Spirakis): heavier items tend to come first."""
    keyed = [(rng.random() ** (1.0 / w), it) for it, w in items]
    keyed.sort(key=lambda k: k[0], reverse=True)
    return [it for _, it in keyed]


def build_pool(
    candidates: list[dict[str, Any]],
    *,
    seed: int,
    n_flagged: int = 90,
    n_random: int = 60,
    t1_quota: int = 35,
    feed_cap_frac: float = 0.10,
    bench_flags: dict[str, list[str]] | None = None,
    excluded_ids: set[str] = frozenset(),  # type: ignore[assignment]
    excluded_urls: set[str] = frozenset(),  # type: ignore[assignment]
    already: set[str] = frozenset(),  # type: ignore[assignment]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Returns (stories, private). `stories` carry no tier of any kind."""
    rng = random.Random(seed)
    bench_flags = bench_flags or {}
    total = n_flagged + n_random
    feed_cap = max(1, round(total * feed_cap_frac))
    days = sorted({c["published_at"][:10] for c in candidates})
    day_cap = max(2, -(-total // max(1, len(days))) * 2)

    pool = [c for c in candidates
            if c["id"] not in excluded_ids and c["url"] not in excluded_urls and c["id"] not in already]
    for c in pool:
        sig = []
        if c["prod_tier"] in ("T1", "T2"):
            sig.append("prod_" + c["prod_tier"])
        kw = keyword_groups(c["title"], c["feed_text"])
        if kw:
            sig.append("kw:" + "+".join(kw))
        if c["id"] in bench_flags:
            sig.append("bench:" + ",".join(sorted(set(bench_flags[c["id"]]))))
        c["signals"] = sig

    chosen: list[dict[str, Any]] = []
    feeds: Counter[str] = Counter()
    day_n: Counter[str] = Counter()
    clusters: set[str] = set()
    toks: list[frozenset[str]] = []

    def take(order: list[dict], limit: int, pool_name: str) -> None:
        got = 0
        for c in order:
            if got >= limit:
                break
            day = c["published_at"][:10]
            if feeds[c["feed_name"]] >= feed_cap or day_n[day] >= day_cap:
                continue
            if c["cluster_id"] and c["cluster_id"] in clusters:
                continue
            t = title_tokens(c["title"])
            if any(similar(t, o) for o in toks):
                continue
            c["pool"] = pool_name
            chosen.append(c)
            feeds[c["feed_name"]] += 1
            day_n[day] += 1
            if c["cluster_id"]:
                clusters.add(c["cluster_id"])
            toks.append(t)
            got += 1

    def weight(c: dict) -> float:
        w = 0.5
        for s in c["signals"]:
            w += 3.0 if s == "prod_T1" else 1.5 if s == "prod_T2" else 1.5 if s.startswith("kw:") else 1.0
        return w

    # Production T1 is only ~4% of stories, but the owner's Critical class needs ~30 examples,
    # so reserve a quota for it first, then fill the flagged pool by weight.
    flagged = [c for c in pool if c["signals"]]
    t1 = [c for c in flagged if "prod_T1" in c["signals"]]
    take(_weighted_order([(c, weight(c)) for c in t1], rng), min(t1_quota, n_flagged), "flagged")
    done = {x["id"] for x in chosen}
    rest_f = [c for c in flagged if c["id"] not in done]
    take(_weighted_order([(c, weight(c)) for c in rest_f], rng), n_flagged - len(chosen), "flagged")
    rest = [c for c in pool if not c["signals"] and c["id"] not in {x["id"] for x in chosen}]
    rng.shuffle(rest)
    take(rest, n_random, "random")
    # If the caps starved a pool, top up from whatever is left (same caps).
    if len(chosen) < total:
        left = [c for c in pool if c["id"] not in {x["id"] for x in chosen}]
        rng.shuffle(left)
        take(left, total - len(chosen), "topup")

    rng.shuffle(chosen)
    stories = [{k: c[k] for k in STORY_KEYS} for c in chosen]
    private = [{"id": c["id"], "prod_tier": c["prod_tier"], "pool": c["pool"],
                "signals": c["signals"], "feed_name": c["feed_name"]} for c in chosen]
    return stories, private


# ------------------------------------------------------------------ labels


def read_labels(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a half-written last line
    return out


def final_labels(order: list[dict[str, Any]], records: list[dict[str, Any]]) -> dict[str, str]:
    """story id -> label from its first (non-repeat) position; the latest click at that
    position wins, so Back-and-fix works. Repeat positions are for drift only."""
    latest: dict[int, str] = {}
    for r in records:
        latest[int(r["pos"])] = r["label"]
    return {o["id"]: latest[i] for i, o in enumerate(order) if not o.get("repeat") and i in latest}


def drift(order: list[dict[str, Any]], records: list[dict[str, Any]]) -> dict[str, Any]:
    latest: dict[int, str] = {}
    for r in records:
        latest[int(r["pos"])] = r["label"]
    first = {o["id"]: latest.get(i) for i, o in enumerate(order) if not o.get("repeat")}
    pairs = [(o["id"], first.get(o["id"]), latest.get(i))
             for i, o in enumerate(order) if o.get("repeat") and latest.get(i) is not None]
    dis = [{"id": i, "first": a, "second": b} for i, a, b in pairs if a != b]
    return {"repeats": len(pairs), "agree": len(pairs) - len(dis), "disagreements": dis}


# ------------------------------------------------------------------- split


def split_stories(
    stories: list[dict[str, Any]], labels: dict[str, str], seed: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Seeded split, stratified by label. NOT_ARTICLE is its own stratum in both halves.
    An odd stratum's extra story goes to the smaller half (seeded coin flip on a tie)."""
    rng = random.Random(seed)
    tuning: list[dict] = []
    final: list[dict] = []
    for label in LABELS:
        grp = sorted((s for s in stories if labels.get(s["id"]) == label), key=lambda s: s["id"])
        rng.shuffle(grp)
        extra_to_tuning = len(tuning) < len(final) if len(tuning) != len(final) else rng.random() < 0.5
        n_t = len(grp) // 2 + (len(grp) % 2 and extra_to_tuning)
        tuning += [{**s, "label": label} for s in grp[:n_t]]
        final += [{**s, "label": label} for s in grp[n_t:]]
    tuning.sort(key=lambda s: s["id"])
    final.sort(key=lambda s: s["id"])
    return tuning, final


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_jsonl(path: str | Path, rows: list[dict[str, Any]]) -> None:
    Path(path).write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows), encoding="utf-8")


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def write_split(blind_dir: str | Path, seed: int, extra_manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    d = Path(blind_dir)
    stories = {s["id"]: s for s in map(json.loads, (d / "pool.jsonl").read_text(encoding="utf-8").splitlines() if (d / "pool.jsonl").exists() else [])}
    key = key_labels(d)
    labels = {i: v["label"] for i, v in key.items()}
    unlabelled = [i for i in stories if i not in labels]
    if unlabelled:
        raise ValueError(f"{len(unlabelled)} stories are not labelled yet")
    tuning, final = split_stories(list(stories.values()), labels, seed)
    for row in tuning + final:
        row["label_source"] = key[row["id"]]["source"]
        row.setdefault("pool_source", "initial")
    write_jsonl(d / "tuning.jsonl", tuning)
    write_jsonl(d / "final.jsonl", final)
    dates = sorted(s["published_at"][:10] for s in stories.values())
    manifest = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "split_seed": seed,
        "date_range": [dates[0], dates[-1]] if dates else None,
        "counts": {
            "total": len(stories),
            "by_label": dict(Counter(labels.values())),
            "tuning": dict(Counter(s["label"] for s in tuning)),
            "final": dict(Counter(s["label"] for s in final)),
            "label_source": dict(Counter(v["source"] for v in key.values())),
        },
        "sha256": {f: sha256_file(d / f) for f in ("tuning.jsonl", "final.jsonl", "pool.jsonl", "claude_labels.jsonl", "claude_labels_a.jsonl", "claude_labels_b.jsonl", "claude_labels_adj.jsonl", "review_labels.jsonl", "review_labels_spotcheck.jsonl", "review_labels_topup.jsonl", "labels.jsonl") if (d / f).exists()},
        "git_commit": git_commit(),
        **(extra_manifest or {}),
    }
    tiers = {}
    for tf in sorted(d.glob("tiers_*.json")):
        if tf.name.endswith(".meta.json"):
            continue
        meta = tf.with_suffix(".meta.json")
        tiers[tf.name] = {"sha256": sha256_file(tf), **(json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {})}
    if tiers:
        manifest["tier_text"] = tiers
    pm = d / "pool_manifest.json"
    if pm.exists():
        manifest["pool"] = json.loads(pm.read_text(encoding="utf-8"))
    (d / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


# ------------------------------------------------------------------ loader


def _load(name: str, blind_dir: str | Path | None) -> list[dict[str, Any]]:
    d = Path(blind_dir) if blind_dir else default_dir()
    path = d / name
    manifest = d / "manifest.json"
    if manifest.exists():
        want = json.loads(manifest.read_text(encoding="utf-8")).get("sha256", {}).get(name)
        if want and want != sha256_file(path):
            raise ValueError(f"{path} does not match its SHA-256 in manifest.json (edited after the split?)")
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def load_tuning(blind_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """The tuning half: id, feed_name, url, published_at, title, text, label (T1/T2/T3/NOISE/NOT_ARTICLE)."""
    return _load("tuning.jsonl", blind_dir)


def load_final(blind_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """The final half. Score on it once, after tuning is done; needs BLIND_FINAL=1."""
    if os.environ.get(FINAL_ENV) != "1":
        raise PermissionError(f"The final half is for one scoring run only. Set {FINAL_ENV}=1 to load it.")
    return _load("final.jsonl", blind_dir)


# ------------------------------------------------- Claude's labels (blind subagent)

BATCH = 25


def make_claude_batches(blind_dir: str | Path, seed: int) -> int:
    """Write claude_batches/batch_NN.jsonl: shuffled, ~25 items each, 10 stories repeated in a
    later batch. Only source, date, headline and the opening text; no ids' tiers, nothing private."""
    from harvester.blind_label import build_order  # local import: blind_label imports this module

    d = Path(blind_dir)
    stories = {s["id"]: s for s in (json.loads(x) for x in (d / "pool.jsonl").read_text(encoding="utf-8").splitlines() if x.strip())}
    order = build_order(list(stories), seed)
    out = d / "claude_batches"
    out.mkdir(exist_ok=True)
    items = []
    for n, o in enumerate(order):
        s = stories[o["id"]]
        items.append({"item": n, "story_id": o["id"], "repeat": o["repeat"], "source": s["feed_name"],
                      "date": s["published_at"][:10], "title": s["title"], "opening": opening(s["text"])})
    (d / "claude_items.json").write_text(json.dumps([{k: i[k] for k in ("item", "story_id", "repeat")} for i in items]), encoding="utf-8")
    for b in range(0, len(items), BATCH):
        write_jsonl(out / f"batch_{b // BATCH + 1:02d}.jsonl",
                    [{k: i[k] for k in ("item", "source", "date", "title", "opening")} for i in items[b:b + BATCH]])
    return -(-len(items) // BATCH)


def merge_claude_labels(blind_dir: str | Path) -> list[dict[str, Any]]:
    """claude_batches/out_NN.jsonl ({item, label, reason}) -> claude_labels.jsonl."""
    d = Path(blind_dir)
    meta = {m["item"]: m for m in json.loads((d / "claude_items.json").read_text(encoding="utf-8"))}
    got: dict[int, dict] = {}
    for f in sorted((d / "claude_batches").glob("out_*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                got[int(r["item"])] = r
    missing = sorted(set(meta) - set(got))
    if missing:
        raise ValueError(f"no label for items {missing[:10]}")
    ts = datetime.now(UTC).isoformat(timespec="seconds")
    rows = []
    for i in sorted(meta):
        if got[i]["label"] not in LABELS:
            raise ValueError(f"bad label {got[i]['label']!r} at item {i}")
        rows.append({"item": i, "id": meta[i]["story_id"], "repeat": meta[i]["repeat"],
                     "label": got[i]["label"], "reason": str(got[i].get("reason", "")), "ts": ts})
    write_jsonl(d / "claude_labels.jsonl", rows)
    return rows


def claude_key(rows: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """id -> {label, reason} from the first showing (the repeat is for self-agreement only)."""
    return {r["id"]: {"label": r["label"], "reason": r["reason"]} for r in rows if not r["repeat"]}


def claude_self_agreement(rows: list[dict[str, Any]]) -> dict[str, Any]:
    first = {r["id"]: r["label"] for r in rows if not r["repeat"]}
    pairs = [(r["id"], first[r["id"]], r["label"]) for r in rows if r["repeat"]]
    dis = [{"id": i, "first": a, "second": b} for i, a, b in pairs if a != b]
    return {"repeats": len(pairs), "agree": len(pairs) - len(dis), "disagreements": dis}


def make_review_set(claude: dict[str, dict[str, str]], seed: int, n_random: int = 20) -> dict[str, Any]:
    """Every story Claude called Critical/Notable, plus n_random of the rest (seeded)."""
    crit = sorted(i for i, v in claude.items() if v["label"] in ("T1", "T2"))
    rest = sorted(i for i, v in claude.items() if v["label"] not in ("T1", "T2"))
    rnd = random.Random(seed).sample(rest, min(n_random, len(rest)))
    ids = crit + sorted(rnd)
    random.Random(seed + 1).shuffle(ids)
    return {"seed": seed, "ids": ids, "critical_notable": crit, "random": sorted(rnd)}


def read_review(path: str | Path) -> dict[str, dict[str, str]]:
    """story id -> {"blind": label, "final": label}: the latest click per phase."""
    out: dict[str, dict[str, str]] = {}
    for r in read_labels(path):
        out.setdefault(r["story_id"], {})[r["phase"]] = r["label"]
    return out


def agreement(claude: dict[str, dict[str, str]], review: dict[str, dict[str, str]], ids: list[str]) -> dict[str, Any]:
    done = [i for i in ids if "blind" in review.get(i, {})]
    same = [i for i in done if review[i]["blind"] == claude[i]["label"]]
    return {"n": len(ids), "reviewed": len(done), "agree": len(same),
            "pct": round(100 * len(same) / len(done), 1) if done else None}


def _jl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def key_labels(blind_dir: str | Path) -> dict[str, dict[str, str]]:
    """The answer key. Source of each label:
    owner      - the owner's final answer wherever reviewed (first-round review, top-up review, spot-check);
    claude     - the first 150: Claude's single label;
    claude_ab  - top-up: A and B agree;
    claude_adj - top-up: A and B differ, the adjudicator decided.
    With no claude_labels.jsonl this falls back to the owner's labels.jsonl (the owner labelled everything)."""
    d = Path(blind_dir)
    has_ab = (d / "claude_labels_a.jsonl").exists() and (d / "claude_labels_b.jsonl").exists()
    if not has_ab and not (d / "claude_labels.jsonl").exists():
        order = json.loads((d / "order.json").read_text(encoding="utf-8"))
        return {i: {"label": lab, "source": "owner"} for i, lab in final_labels(order, read_labels(d / "labels.jsonl")).items()}
    key: dict[str, dict[str, str]] = {}
    if (d / "claude_labels.jsonl").exists():
        for i, c in claude_key(_jl(d / "claude_labels.jsonl")).items():
            key[i] = {"label": c["label"], "source": "claude"}
    if has_ab:
        for i, c in topup_key(d).items():
            if c["label"] is not None:  # A/B split with no adjudication yet: left out, so the split refuses
                key[i] = {"label": c["label"], "source": c["source"]}
    for review_file, set_file in ((d / "review_labels.jsonl", d / "review_set.json"),
                                  (d / "review_labels_topup.jsonl", d / "review_set_topup.json"),
                                  (d / "review_labels_spotcheck.jsonl", d / "review_set_spotcheck.json")):
        if not (review_file.exists() and set_file.exists()):
            continue
        wanted = set(json.loads(set_file.read_text(encoding="utf-8"))["ids"])
        for i, r in read_review(review_file).items():
            if i in wanted and "blind" in r:
                key[i] = {"label": r.get("final", r["blind"]), "source": "owner"}
    return key


def _jl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---------------------------------------------------- top-up: two independent labellers

TOPUP_BATCH = 25


def topup_ids(blind_dir: str | Path) -> list[str]:
    d = Path(blind_dir)
    return [s["id"] for s in _jl(d / "pool.jsonl") if s.get("pool_source") == "topup"]


def make_topup_batches(blind_dir: str | Path, tag: str, seed: int, all_stories: bool = False) -> int:
    """claude_batches_<tag>/batch_NN.jsonl in a seeded order of its own (no repeats). Items map in
    claude_items_<tag>.json (kept out of the folder the labeller reads)."""
    d = Path(blind_dir)
    stories = {s["id"]: s for s in _jl(d / "pool.jsonl")}
    ids = list(stories) if all_stories else topup_ids(d)
    random.Random(seed).shuffle(ids)
    out = d / f"claude_batches_{tag}"
    out.mkdir(exist_ok=True)
    (d / f"claude_items_{tag}.json").write_text(json.dumps([{"item": n, "story_id": i} for n, i in enumerate(ids)]), encoding="utf-8")
    for b in range(0, len(ids), TOPUP_BATCH):
        write_jsonl(out / f"batch_{b // TOPUP_BATCH + 1:02d}.jsonl", [
            {"item": n, "source": stories[i]["feed_name"], "date": stories[i]["published_at"][:10],
             "title": stories[i]["title"], "opening": opening(stories[i]["text"])}
            for n, i in enumerate(ids[b:b + TOPUP_BATCH], start=b)])
    return -(-len(ids) // TOPUP_BATCH)


def merge_labeller(blind_dir: str | Path, tag: str, out_dir: str | Path | None = None) -> list[dict[str, Any]]:
    d = Path(blind_dir)
    meta = {m["item"]: m["story_id"] for m in json.loads((d / f"claude_items_{tag}.json").read_text(encoding="utf-8"))}
    got: dict[int, dict] = {}
    for f in sorted(Path(out_dir or d / f"claude_batches_{tag}").glob("out_*.jsonl")):
        for r in _jl(f):
            got[int(r["item"])] = r
    missing = sorted(set(meta) - set(got))
    if missing:
        raise ValueError(f"labeller {tag}: no label for items {missing[:10]} ({len(missing)} missing)")
    ts = datetime.now(UTC).isoformat(timespec="seconds")
    rows = []
    for n in sorted(meta):
        if got[n]["label"] not in LABELS:
            raise ValueError(f"bad label {got[n]['label']!r} at item {n}")
        rows.append({"item": n, "id": meta[n], "label": got[n]["label"], "reason": str(got[n].get("reason", "")), "ts": ts})
    write_jsonl(d / f"claude_labels_{tag}.jsonl", rows)
    return rows


def ab_key(blind_dir: str | Path) -> dict[str, dict[str, Any]]:
    """id -> {label (None while A and B differ), a, b, reason_a, reason_b}."""
    d = Path(blind_dir)
    a = {r["id"]: r for r in _jl(d / "claude_labels_a.jsonl")}
    b = {r["id"]: r for r in _jl(d / "claude_labels_b.jsonl")}
    return {i: {"label": a[i]["label"] if a[i]["label"] == b[i]["label"] else None,
                "a": a[i]["label"], "b": b[i]["label"], "reason_a": a[i]["reason"], "reason_b": b[i]["reason"]}
            for i in a if i in b}


def make_topup_review_set(ab: dict[str, dict[str, Any]], seed: int) -> dict[str, Any]:
    cn = sorted(i for i, v in ab.items() if v["a"] in ("T1", "T2") or v["b"] in ("T1", "T2"))
    dis = sorted(i for i, v in ab.items() if v["a"] != v["b"])
    ids = sorted(set(cn) | set(dis))
    random.Random(seed).shuffle(ids)
    return {"seed": seed, "ids": ids, "critical_notable_either": cn, "ab_disagree": dis}


def ab_stats(ab: dict[str, dict[str, Any]]) -> dict[str, Any]:
    n = len(ab)
    agree = sum(v["a"] == v["b"] for v in ab.values())
    return {"n": n, "agree": agree, "pct": round(100 * agree / n, 1) if n else None,
            "a_counts": dict(Counter(v["a"] for v in ab.values())), "b_counts": dict(Counter(v["b"] for v in ab.values()))}


# ------------------------------------------------ adjudication of A/B disagreements


def make_adj_batches(blind_dir: str | Path, seed: int) -> int:
    """claude_batches_adj/batch_NN.jsonl: each A/B disagreement with both candidate labels and reasons,
    in a seeded random order so the labeller can't tell which is A and which B."""
    d = Path(blind_dir)
    stories = {s["id"]: s for s in _jl(d / "pool.jsonl")}
    ab = ab_key(d)
    ids = sorted(i for i, v in ab.items() if v["a"] != v["b"])
    rng = random.Random(seed)
    rng.shuffle(ids)
    out = d / "claude_batches_adj"
    out.mkdir(exist_ok=True)
    (d / "claude_items_adj.json").write_text(json.dumps([{"item": n, "story_id": i} for n, i in enumerate(ids)]), encoding="utf-8")
    rows = []
    for n, i in enumerate(ids):
        opts = [(ab[i]["a"], ab[i]["reason_a"]), (ab[i]["b"], ab[i]["reason_b"])]
        rng.shuffle(opts)
        s = stories[i]
        rows.append({"item": n, "source": s["feed_name"], "date": s["published_at"][:10], "title": s["title"],
                     "opening": opening(s["text"]),
                     "candidate_1": {"label": opts[0][0], "reason": opts[0][1]},
                     "candidate_2": {"label": opts[1][0], "reason": opts[1][1]}})
    for b in range(0, len(rows), TOPUP_BATCH):
        write_jsonl(out / f"batch_{b // TOPUP_BATCH + 1:02d}.jsonl", rows[b:b + TOPUP_BATCH])
    return -(-len(rows) // TOPUP_BATCH)


def topup_key(blind_dir: str | Path) -> dict[str, dict[str, Any]]:
    """id -> {label, reason, source}: A=B -> claude_ab; otherwise the adjudicator -> claude_adj
    (label None until it exists)."""
    d = Path(blind_dir)
    adj = {r["id"]: r for r in _jl(d / "claude_labels_adj.jsonl")} if (d / "claude_labels_adj.jsonl").exists() else {}
    out = {}
    for i, v in ab_key(d).items():
        if v["a"] == v["b"]:
            out[i] = {"label": v["a"], "reason": f"A and B agree: {v['reason_a']}", "source": "claude_ab"}
        elif i in adj:
            out[i] = {"label": adj[i]["label"], "reason": f"adjudicated: {adj[i]['reason']}", "source": "claude_adj"}
        else:
            out[i] = {"label": None, "reason": "", "source": "claude_adj"}
    return out


def make_spotcheck_set(blind_dir: str | Path, seed: int, n: int = 15, min_critical: int = 5) -> dict[str, Any]:
    """Seeded random n from top-up stories whose key is Critical or Notable, at least min_critical Critical."""
    d = Path(blind_dir)
    tk = topup_key(d)
    crit = sorted(i for i, v in tk.items() if v["label"] == "T1")
    note = sorted(i for i, v in tk.items() if v["label"] == "T2")
    rng = random.Random(seed)
    take_c = rng.sample(crit, min(len(crit), min_critical))
    rest = [i for i in crit + note if i not in take_c]
    take_r = rng.sample(rest, min(len(rest), n - len(take_c)))
    ids = take_c + take_r
    rng.shuffle(ids)
    return {"seed": seed, "ids": ids, "n_critical_in_key": len(crit), "n_notable_in_key": len(note)}


def merge_adj(blind_dir: str | Path, out_dir: str | Path | None = None) -> list[dict[str, Any]]:
    d = Path(blind_dir)
    meta = {m["item"]: m["story_id"] for m in json.loads((d / "claude_items_adj.json").read_text(encoding="utf-8"))}
    got: dict[int, dict] = {}
    for f in sorted(Path(out_dir or d / "claude_batches_adj").glob("out_*.jsonl")):
        for r in _jl(f):
            got[int(r["item"])] = r
    missing = sorted(set(meta) - set(got))
    if missing:
        raise ValueError(f"adjudicator: no label for {len(missing)} items, e.g. {missing[:10]}")
    ts = datetime.now(UTC).isoformat(timespec="seconds")
    rows = []
    for n in sorted(meta):
        if got[n]["label"] not in LABELS:
            raise ValueError(f"bad label {got[n]['label']!r} at item {n}")
        rows.append({"item": n, "id": meta[n], "label": got[n]["label"], "reason": str(got[n].get("reason", "")), "ts": ts})
    write_jsonl(d / "claude_labels_adj.jsonl", rows)
    return rows


# ------------------------------------------------------- tier text from a file or git ref


TIER_RULE_NUMBERS = (1, 2, 13, 14)  # the numbered prompt rules that govern tiers (not format, tags, sentiment)


def tiers_from_texts(profile_yaml: str, template: str, with_rules: bool = False) -> dict[str, str]:
    """The tier rules as the enrichment prompt gives them to the model: T1/T2/T3 from the profile's
    `tiers`, NOISE from the template's "- NOISE...:" paragraph, and with_rules=True also the numbered
    prompt rules that govern tiers (1, 2, 13, 14), verbatim, under "RULES"."""
    import yaml

    t = (yaml.safe_load(profile_yaml) or {})["tiers"]
    m = re.search(r"^- NOISE[^:\n]*: (.*?)\n\nRules:", template, re.S | re.M)
    if not m:
        raise ValueError("no '- NOISE...:' paragraph followed by 'Rules:' in the prompt template")
    out = {"T1": str(t["T1"]).strip(), "T2": str(t["T2"]).strip(), "T3": str(t["T3"]).strip(),
           "NOISE": re.sub(r"\s*\n\s*", " ", m.group(1)).strip()}
    if with_rules:
        sect = template.split("\nRules:\n", 1)[1]
        parts = re.split(r"^(?=\d{1,2}\. )", sect, flags=re.M)
        keep = [re.sub(r"[ \t]*\n[ \t]*", " ", p).strip() for p in parts
                if p.strip() and int(re.match(r"(\d+)\.", p).group(1)) in TIER_RULE_NUMBERS]
        if len(keep) != len(TIER_RULE_NUMBERS):
            raise ValueError(f"expected prompt rules {TIER_RULE_NUMBERS}, found {len(keep)}")
        out["RULES"] = "\n".join(keep)
    return out


def git_rev(ref: str, cwd: str | Path | None = None) -> str:
    return subprocess.run(["git", "rev-parse", ref], capture_output=True, text=True, check=True, cwd=cwd).stdout.strip()


def git_show(ref: str, path: str, cwd: str | Path | None = None) -> str:
    return subprocess.run(["git", "show", f"{ref}:{path}"], capture_output=True, text=True, check=True,
                          encoding="utf-8", cwd=cwd).stdout


def load_tiers(*, ref: str | None = None, with_rules: bool = False, profile: str | Path | None = None,
               template: str | Path | None = None, json_file: str | Path | None = None,
               profile_path: str = "configs/profiles/daily-briefing.yaml",
               template_path: str = "prompts/enrichment.md") -> dict[str, str]:
    """Tier text from (in order) a ready JSON file, a git ref (profile and template read with
    `git show`), explicit profile/template files, or the working tree's own copies."""
    if json_file:
        d = json.loads(Path(json_file).read_text(encoding="utf-8"))
        if not {"T1", "T2", "T3", "NOISE"} <= set(d) <= {"T1", "T2", "T3", "NOISE", "RULES"}:
            raise ValueError("tiers JSON needs the keys T1, T2, T3, NOISE (and may have RULES)")
        return d
    if ref:
        return tiers_from_texts(git_show(ref, profile_path), git_show(ref, template_path), with_rules)
    prof = Path(profile or profile_path)
    tmpl = Path(template or template_path)
    return tiers_from_texts(prof.read_text(encoding="utf-8-sig"), tmpl.read_text(encoding="utf-8-sig"), with_rules)


def key_matrix(old: dict[str, dict[str, str]], new: dict[str, dict[str, str]]) -> dict[str, dict[str, int]]:
    """{old label: {new label: count}} over stories present in both keys."""
    m: dict[str, dict[str, int]] = {}
    for i in old.keys() & new.keys():
        row = m.setdefault(old[i]["label"], {})
        row[new[i]["label"]] = row.get(new[i]["label"], 0) + 1
    return m
