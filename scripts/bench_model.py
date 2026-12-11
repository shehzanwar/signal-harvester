"""Benchmark one llama-server model: golden set x N runs + a real-batch sample.
usage: bench_model.py <label> <port> <golden_runs> <batch_n>
Never touches Discord/ntfy (only EnrichmentClient is used); live DB opened read-only.

BENCH_PAUSE_SECS (default 0) waits between stories, as the daily run's other work does.
Results are saved after each pass. If nvidia-smi stops answering, the run is cut off with
exit code 3 and the report says so under "aborted"."""

import glob
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import threading
import time

os.environ["DISCORD_BRIEFING_WEBHOOK_URL"] = ""
os.environ["NTFY_TOPIC"] = ""
sys.path.insert(0, ".")
import httpx

import harvester.enrich.client as client_mod
from harvester.config import load_profile
from harvester.enrich.client import EnrichmentClient

if len(sys.argv) != 5:
    sys.exit(
        "usage: python scripts/bench_model.py <label> <llama-server port> <golden runs> <real-batch size>"
    )
label, port, golden_runs, batch_n = (
    sys.argv[1],
    int(sys.argv[2]),
    int(sys.argv[3]),
    int(sys.argv[4]),
)
os.makedirs("output/bench", exist_ok=True)
out_path = f"output/bench/bench_{label}.json"
pause_secs = float(os.environ.get("BENCH_PAUSE_SECS") or 0)
GPU_TIMEOUT_SECS = 15

cfg = load_profile("configs/profiles/daily-briefing.yaml")
cfg.llm.base_url = f"http://127.0.0.1:{port}/v1"
if os.environ.get("BENCH_T2_GATE") == "1":  # benchmark the T2 second pass without editing the profile
    cfg.tiers.T2_gate_enabled = True
client = EnrichmentClient(cfg)

# ---- capture llama-server timings from every completion call
calls = []
_orig_post = httpx.post


def _post(url, *a, **k):
    t0 = time.monotonic()
    r = _orig_post(url, *a, **k)
    try:
        j = r.json()
        t = j.get("timings", {})
        u = j.get("usage", {})
        calls.append(
            {
                "elapsed": time.monotonic() - t0,
                "pred_n": t.get("predicted_n", u.get("completion_tokens")),
                "pred_ps": t.get("predicted_per_second"),
                "prompt_n": t.get("prompt_n", u.get("prompt_tokens")),
                "prompt_ps": t.get("prompt_per_second"),
                "cached": t.get("cache_n"),
            }
        )
    except Exception:
        pass
    return r


client_mod.httpx.post = _post

# ---- VRAM sampler, which also notices a card that has gone away
vram = []
stop = threading.Event()
report = {"label": label, "golden_runs": [], "batch": None}
save_lock = threading.Lock()


def save():
    with save_lock:
        report["vram_peak_mib"] = max(vram) if vram else None
        report["vram_samples"] = len(vram)
        with open(out_path + ".tmp", "w") as f:
            json.dump(report, f, indent=1)
        os.replace(out_path + ".tmp", out_path)


def read_vram():
    """MiB in use, or None when there are no NVIDIA tools to ask."""
    try:
        v = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            timeout=GPU_TIMEOUT_SECS,
        )
    except FileNotFoundError:
        return None
    return int(float(v.strip().splitlines()[0]))


def sample():
    misses = 0
    while not stop.wait(2):
        try:
            vram.append(read_vram())
            misses = 0
        except Exception as ex:
            misses += 1
            if misses < 2:  # one slow answer is not a lost card
                continue
            report["aborted"] = f"nvidia-smi stopped answering ({type(ex).__name__})"
            save()
            print(
                f"[{label}] STOPPED: the graphics card stopped responding. "
                f"Finished results are in {out_path}",
                file=sys.stderr,
                flush=True,
            )
            os._exit(3)  # the main thread may be minutes deep in request retries


try:
    first_sample = read_vram()
except Exception as ex:
    sys.exit(f"[{label}] the graphics card is not responding ({type(ex).__name__}); nothing run")
if first_sample is not None:
    vram.append(first_sample)
    threading.Thread(target=sample, daemon=True).start()


def load_golden():
    items = []
    for f in sorted(glob.glob("tests/golden/*.json")):
        a = json.load(open(f, encoding="utf-8-sig"))
        exp = a.pop("expected", {})
        a.pop("notes", None)
        if not exp.get("tier") or exp["tier"].upper() == "TODO":
            continue
        items.append((os.path.basename(f), a, exp))
    return items


def load_batch(n):
    con = sqlite3.connect("file:output/daily-briefing/daily-briefing.db?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    pinned = os.environ.get("BENCH_BATCH_IDS")  # json file: list or dict of article ids to use as the batch
    if pinned:
        ids = list(json.load(open(pinned, encoding="utf-8")))
        marks = ",".join("?" * len(ids))
        rows = con.execute(
            f"SELECT id,title,url,feed_name,published_at,summary,extracted_text FROM articles WHERE id IN ({marks}) ORDER BY id",
            ids,
        ).fetchall()
        return "pinned", [dict(r) for r in rows]
    day = con.execute(
        "SELECT date(started_at) d FROM runs ORDER BY started_at DESC LIMIT 1"
    ).fetchone()["d"]
    rows = con.execute(
        """SELECT id,title,url,feed_name,published_at,summary,extracted_text FROM articles
                          WHERE extracted_text IS NOT NULL AND length(extracted_text) > 300 AND date(fetched_at) = ?
                          ORDER BY id LIMIT ?""",
        (day, n * 4),
    ).fetchall()
    rows = [dict(r) for r in rows][:: max(1, len(rows) // n)][
        :n
    ]  # deterministic spread across the day
    return day, rows


def enrich_all(items, tag):
    res = []
    report["partial"] = {"set": tag, "results": res}  # kept if the run is cut off
    for i, (name, art, exp) in enumerate(items):
        if i and pause_secs:
            time.sleep(pause_secs)  # outside the story's timing
        r_before = client.retry_stats()[0]
        c_before = len(calls)
        t0 = time.monotonic()
        err = None
        pred = None
        try:
            e = client.enrich(art, cfg)
            pred = {
                "tier": e["tier"],
                "sent": e["editorial_tone"]["label"],
                "n_entities": len(e.get("entities", [])),
                "n_tags": len(e["tags"]),
                # T2 second pass outcome (None when the story was not a first-pass T2)
                "gate": e.get("_t2_gate"),
            }
        except Exception as ex:
            err = f"{type(ex).__name__}: {str(ex)[:160]}"
        res.append(
            {
                "item": name,
                "exp": exp,
                "pred": pred,
                "error": err,
                "secs": time.monotonic() - t0,
                "retried": client.retry_stats()[0] - r_before,
                "calls": len(calls) - c_before,
            }
        )
    return res


def summarize(res, tag):
    ok = [r for r in res if r["pred"]]
    n = len(res)
    s = {
        "set": tag,
        "n": n,
        "failed_after_retry": n - len(ok),
        "first_attempt_invalid": sum(1 for r in res if r["retried"] > 0 or r["error"]),
        "total_secs": round(sum(r["secs"] for r in res), 1),
        "avg_secs": round(statistics.mean(r["secs"] for r in res), 2),
    }
    s["first_attempt_invalid_pct"] = round(100 * s["first_attempt_invalid"] / n, 1)
    s["failed_pct"] = round(100 * s["failed_after_retry"] / n, 1)
    labeled = [r for r in ok if r["exp"].get("tier")]
    if labeled and "tier" in labeled[0]["exp"]:
        order = {"T1": 0, "T2": 1, "T3": 2, "NOISE": 3}
        s["tier_exact"] = sum(r["pred"]["tier"] == r["exp"]["tier"] for r in labeled)
        s["tier_adjacent"] = sum(
            abs(order.get(r["pred"]["tier"], 9) - order.get(r["exp"]["tier"], 9)) <= 1
            for r in labeled
        )
        s["tier_exact_pct"] = round(100 * s["tier_exact"] / n, 1)  # failures count as wrong
    return s


report["pause_secs"] = pause_secs
golden = load_golden()
print(f"[{label}] golden articles: {len(golden)}", flush=True)
for i in range(golden_runs):
    t0 = time.monotonic()
    c0 = len(calls)
    res = enrich_all(golden, "golden")
    s = summarize(res, f"golden run {i + 1}")
    s["wall_secs"] = round(time.monotonic() - t0, 1)
    gen = [c for c in calls[c0:] if c.get("pred_ps")]
    s["gen_tok_per_s"] = (
        round(sum(c["pred_n"] for c in gen) / sum(c["pred_n"] / c["pred_ps"] for c in gen), 1)
        if gen
        else None
    )
    s["avg_completion_tokens"] = (
        round(statistics.mean(c["pred_n"] for c in gen), 0) if gen else None
    )
    report["golden_runs"].append({"summary": s, "results": res})
    report.pop("partial", None)
    save()
    print(json.dumps(s), flush=True)

if batch_n:
    day, items = load_batch(batch_n)
    batch = [(a["id"], a, {}) for a in items]
    t0 = time.monotonic()
    c0 = len(calls)
    res = enrich_all(batch, "batch")
    s = summarize(res, f"real batch ({day}, {len(batch)} articles)")
    s["wall_secs"] = round(time.monotonic() - t0, 1)
    gen = [c for c in calls[c0:] if c.get("pred_ps")]
    s["gen_tok_per_s"] = (
        round(sum(c["pred_n"] for c in gen) / sum(c["pred_n"] / c["pred_ps"] for c in gen), 1)
        if gen
        else None
    )
    s["avg_prompt_tokens"] = round(
        statistics.mean(c["prompt_n"] for c in calls[c0:] if c.get("prompt_n")), 0
    )
    report["batch"] = {"summary": s, "results": res}
    report.pop("partial", None)
    print(json.dumps(s), flush=True)

stop.set()
save()
print(f"[{label}] peak VRAM {report['vram_peak_mib']} MiB -> {out_path}", flush=True)
