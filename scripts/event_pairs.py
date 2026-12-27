"""How often are stories joined wrongly, and how many repeats are found? For harvester/events.py.

Compares today's grouping (the app's own code, run with node) with the event list on
story pairs labelled blind. Only pairs from one day are used: that is what Home shows.

  pool   pick 150 pairs that either method joins, or nearly joins. Writes pairs.jsonl
         (all the labeller sees) and private.json (ids and the half each pair is in).
  label  ask about each pair in the terminal; safe to stop and run again.
  score  choose the floor on one half, then score it once on the other.

It reads an export's data folder and a vectors.db, and changes neither. The output holds
stories from that export: keep it out of git (output/ is ignored).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from contextlib import closing
from itertools import combinations
from pathlib import Path
from typing import Any

from harvester import events
from harvester.config import load_profile
from harvester.match_test import confusion
from harvester.related import Vectors

ROOT = Path(__file__).resolve().parent.parent
SEED = 20261225
FLOORS = [round(0.30 + 0.01 * n, 2) for n in range(41)]
LOOSE = 0.38  # what "nearly joins" means when picking pairs
MAX_WRONG = 0.05
ANSWERS = {"y": "same", "n": "different", "u": "unsure"}

Pair = tuple[str, str]

_NODE = """
import { group } from %s;
let text = "";
for await (const part of process.stdin) text += part;
console.log(JSON.stringify(JSON.parse(text).map((day) => group(day).map((g) => g.map((a) => a.id)))));
"""


def pairs_of(groups: Iterable[Sequence[str]]) -> set[Pair]:
    return {(min(p), max(p)) for g in groups for p in combinations(g, 2)}


class Week:
    def __init__(self, data: Path, vectors: Path, profile: str) -> None:
        def read(name: str) -> Any:
            return json.loads((data / name).read_text(encoding="utf-8"))

        self.cards = [c for c in read("index-7d.json")["items"] if c["tier"] != "NOISE"]
        if any(c.get("grouped") for c in self.cards):
            raise SystemExit("This export already uses the event list; run it with events.enabled: false.")
        self.day = {c["id"]: c["fetched_at"][:10] for c in self.cards}
        self.by_id = {c["id"]: c for c in self.cards}
        entities = {i: d.get("entities") or [] for day in sorted(set(self.day.values()))
                    for i, d in read(f"detail/{day}.json").items()}
        with closing(Vectors(vectors)) as store:
            self.held = store.read(self.day)
        lost = len(self.cards) - len(self.held)
        if lost:
            raise SystemExit(f"{lost} of {len(self.cards)} stories have no vector")
        self.reports = events.reports(self.cards, entities, load_profile(profile).joined_names)
        self.vectors = [self.held[c["id"]] for c in self.cards]

    def alike(self, pair: Pair) -> float:
        return math.sumprod(self.held[pair[0]], self.held[pair[1]])

    def one_day(self, pairs: Iterable[Pair]) -> set[Pair]:
        return {p for p in pairs if self.day[p[0]] == self.day[p[1]]}

    def app(self) -> set[Pair]:
        """What the app joins today, each day on its own, as Home does."""
        days = defaultdict(list)
        for c in self.cards:
            days[self.day[c["id"]]].append(c)
        code = _NODE % json.dumps((ROOT / "frontend/src/lib/home.ts").as_uri())
        done = subprocess.run(
            ["node", "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", code],
            input=json.dumps(list(days.values())), capture_output=True, text=True, encoding="utf-8", check=True)
        return pairs_of(g for day in json.loads(done.stdout) for g in day)

    def new(self, floor: float) -> set[Pair]:
        found = events.group(self.reports, self.vectors, floor)
        return self.one_day(pairs_of([self.cards[i]["id"] for i in g] for g in found))


def choose(candidates: Iterable[Pair], size: int, rng: random.Random, each: int = 2) -> list[Pair]:
    """A random pick with no story in more than `each` pairs, so one big event can't fill it."""
    pool = sorted(candidates)
    rng.shuffle(pool)
    used: Counter[str] = Counter()
    chosen: list[Pair] = []
    for pair in pool:
        if len(chosen) < size and all(used[i] < each for i in pair):
            chosen.append(pair)
            used.update(pair)
    return chosen


def halves(chosen: Sequence[Pair], rng: random.Random) -> dict[Pair, str]:
    """Two halves of about the same size that share no story."""
    linked: list[set[str]] = []
    for pair in chosen:
        touching = [s for s in linked if s & set(pair)]
        linked = [s for s in linked if s not in touching] + [set(pair).union(*touching)]
    rng.shuffle(linked)
    count: Counter[str] = Counter({"tune": 0, "final": 0})
    half: dict[Pair, str] = {}
    for stories in sorted(linked, key=len, reverse=True):
        side = "tune" if count["tune"] <= count["final"] else "final"
        inside = [p for p in chosen if p[0] in stories]
        count[side] += len(inside)
        half.update(dict.fromkeys(inside, side))
    return half


def pool(week: Week, out: Path, size: int) -> None:
    if (out / "pairs.jsonl").exists():
        raise SystemExit(f"{out} already holds a set of pairs; use another folder.")
    rng = random.Random(SEED)
    candidates = week.app() | week.new(LOOSE)
    chosen = choose(candidates, size, rng)
    half = halves(chosen, rng)
    shown, private = [], {}
    for n, pair in enumerate(chosen, 1):
        name = f"p{n:03d}"
        private[name] = {"ids": pair, "half": half[pair]}
        sides = rng.sample(pair, 2)
        shown.append({"pair": name, **{
            side: {k: week.by_id[i].get(k) for k in ("title", "enrich_summary", "feed_name", "published_at")}
            for side, i in zip("ab", sides, strict=True)}})
    out.mkdir(parents=True, exist_ok=True)
    (out / "pairs.jsonl").write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in shown), encoding="utf-8")
    (out / "private.json").write_text(json.dumps(private), encoding="utf-8")
    print(f"{len(chosen)} pairs from {len(candidates)} candidates, {Counter(half.values())}")


def read_labels(out: Path) -> dict[str, str]:
    path = out / "labels.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return {row["pair"]: row["label"] for row in map(json.loads, lines)}


def label(out: Path) -> None:
    done = read_labels(out)
    for line in (out / "pairs.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["pair"] in done:
            continue
        for side in "ab":
            s = row[side]
            print(f"\n{s['feed_name']}, {s['published_at']}\n{s['title']}\n{s['enrich_summary']}")
        answer = ""
        while answer not in (*ANSWERS, "q"):
            answer = input(f"\n{row['pair']}: one event? y, n, u (unsure), q (stop): ").strip().lower()
        if answer == "q":
            return
        with (out / "labels.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps({"pair": row["pair"], "label": ANSWERS[answer]}) + "\n")


def line(name: str, c: dict[str, float]) -> str:
    joined = int(c["tp"] + c["fp"])
    return (f"{name:<22} joins {joined:>3}, wrong {int(c['fp']):>2} ({1 - c['precision']:.0%}), "
            f"repeats found {int(c['tp'])} of {int(c['tp'] + c['fn'])}")


def pick_floor(results: dict[float, dict[str, float]]) -> float:
    """The floor that finds the most repeats with at most 1 in 20 joins wrong; of equals the highest.
    With none that good, the one with the fewest wrong."""
    good = {f: c for f, c in results.items() if c["tp"] and 1 - c["precision"] <= MAX_WRONG}
    if good:
        return max(good, key=lambda f: (good[f]["tp"], f))
    return max(results, key=lambda f: (results[f]["precision"] if results[f]["tp"] else 0, f))


def score(week: Week, out: Path, final: bool) -> None:
    private = json.loads((out / "private.json").read_text(encoding="utf-8"))
    labels = read_labels(out)
    missing = private.keys() - labels.keys()
    if missing:
        raise SystemExit(f"{len(missing)} pairs are not labelled yet")
    truth: dict[str, dict[Pair, bool]] = {"tune": {}, "final": {}}
    for name, p in private.items():
        if labels[name] != "unsure":
            truth[p["half"]][tuple(p["ids"])] = labels[name] == "same"
    app = week.app()
    joined = {f: week.new(f) for f in FLOORS}

    def result(found: set[Pair], half: str) -> dict[str, float]:
        return confusion({p: p in found for p in truth[half]}, truth[half])

    tuned = {f: result(joined[f], "tune") for f in FLOORS}
    print(f"Tuning half, {len(truth['tune'])} pairs\n{line('app today', result(app, 'tune'))}")
    for f in FLOORS[::5]:
        print(line(f"event list at {f:.2f}", tuned[f]))
    best = pick_floor(tuned)
    print(line(f"chosen: {best:.2f}", tuned[best]))
    if not final:
        print("\nRun it with --final to score that floor once on the other half.")
        return
    now, new = result(app, "final"), result(joined[best], "final")
    print(f"\nFinal half, {len(truth['final'])} pairs\n{line('app today', now)}\n{line(f'event list at {best:.2f}', new)}")
    ship = new["tp"] > 0 and 1 - new["precision"] <= MAX_WRONG and new["tp"] >= now["tp"]
    print("PASS" if ship else "FAIL", "(at most 1 in 20 joins wrong, and at least as many repeats as the app)")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=("pool", "label", "score"))
    p.add_argument("--data", type=Path, default=ROOT / "output/private-site/data")
    p.add_argument("--vectors", type=Path, default=ROOT / "output/related/vectors.db")
    p.add_argument("--profile", default=str(ROOT / "configs/profiles/daily-briefing.yaml"))
    p.add_argument("--out", type=Path, default=ROOT / "output/eval/events-v1")
    p.add_argument("--size", type=int, default=150)
    p.add_argument("--final", action="store_true")
    a = p.parse_args()
    if a.step == "label":
        label(a.out)
    elif a.step == "pool":
        pool(Week(a.data, a.vectors, a.profile), a.out, a.size)
    else:
        score(Week(a.data, a.vectors, a.profile), a.out, a.final)


if __name__ == "__main__":
    main()
