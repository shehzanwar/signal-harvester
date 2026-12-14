"""Local labelling page for the blind set. Standard library only.

Shows one story at a time: source, date, headline and the first ~150 words of the
article's own text (or the feed's description). Nothing from any model is read or
served: the server only loads pool.jsonl (no tiers) and tiers.json (the written
tier rules). Every click is appended to labels.jsonl at once, so you can stop and resume.
"""

from __future__ import annotations

import json
import random
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from harvester.blind_eval import (
    LABELS,
    ab_key,
    claude_key,
    opening,
    read_labels,
    read_review,
    topup_key,
)

N_REPEATS = 10
MIN_GAP = 25  # a repeat shows at least this many stories after its first showing


def build_order(ids: list[str], seed: int, n_repeats: int = N_REPEATS, min_gap: int = MIN_GAP) -> list[dict[str, Any]]:
    """Seeded shuffle, then n_repeats stories shown a second time, spread out."""
    rng = random.Random(seed)
    base = list(ids)
    rng.shuffle(base)
    n_repeats = min(n_repeats, max(0, len(base) - min_gap))
    total = len(base) + n_repeats
    if n_repeats == 0:
        return [{"id": i, "repeat": False} for i in base]
    span = (total - min_gap - 1) / n_repeats
    slots = sorted({min(total - 1, int(min_gap + 1 + k * span + rng.random() * span * 0.9)) for k in range(n_repeats)})
    order: list[dict[str, Any]] = []
    queue = iter(base)
    repeated: set[str] = set()
    for pos in range(total):
        if pos in slots:
            cands = [o["id"] for o in order[: max(0, pos - min_gap + 1)] if not o["repeat"] and o["id"] not in repeated]
            if cands:
                pick = rng.choice(cands)
                repeated.add(pick)
                order.append({"id": pick, "repeat": True})
                continue
        nxt = next(queue, None)
        if nxt is not None:
            order.append({"id": nxt, "repeat": False})
    order.extend({"id": i, "repeat": False} for i in queue)
    return order


class Session:
    def __init__(self, blind_dir: str | Path, tiers_file: str = "tiers.json"):
        self.dir = Path(blind_dir)
        self.lock = threading.Lock()
        self.stories = {s["id"]: s for s in
                        (json.loads(x) for x in (self.dir / "pool.jsonl").read_text(encoding="utf-8").splitlines() if x.strip())}
        self.tiers = json.loads((self.dir / tiers_file).read_text(encoding="utf-8"))
        self.order_path = self.dir / "order.json"
        if self.order_path.exists():
            self.order = json.loads(self.order_path.read_text(encoding="utf-8"))
        else:
            seed = json.loads((self.dir / "pool_manifest.json").read_text(encoding="utf-8"))["seed"]
            self.order = build_order(list(self.stories), seed)
            self.order_path.write_text(json.dumps(self.order), encoding="utf-8")
        self.labels_path = self.dir / "labels.jsonl"

    def current_labels(self) -> dict[int, str]:
        return {int(r["pos"]): r["label"] for r in read_labels(self.labels_path)}

    def first_open(self) -> int:
        done = self.current_labels()
        return next((i for i in range(len(self.order)) if i not in done), len(self.order))

    def story(self, pos: int | None) -> dict[str, Any]:
        with self.lock:
            done = self.current_labels()
            if pos is None:
                pos = self.first_open()
            base = {"pos": pos, "total": len(self.order), "done": len(done)}
            if pos >= len(self.order):
                return {**base, "finished": True}
            s = self.stories[self.order[pos]["id"]]
            return {**base, "finished": False, "source": s["feed_name"], "date": s["published_at"][:10],
                    "title": s["title"], "opening": opening(s["text"]), "label": done.get(pos)}

    def label(self, pos: int, label: str) -> int:
        if label not in LABELS or not 0 <= pos < len(self.order):
            raise ValueError("bad label or position")
        rec = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), "pos": pos,
               "story_id": self.order[pos]["id"], "label": label}
        with self.lock:
            with self.labels_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
                f.flush()
        return pos + 1


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Label stories</title>
<style>
body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f6f5f2;color:#1d1d1b}
.wrap{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:24px;max-width:1300px;margin:0 auto;padding:20px}
@media(max-width:900px){.wrap{grid-template-columns:1fr}}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:20px}
.meta{color:#666;font-size:14px}h1{font-size:24px;margin:.3em 0}
.body{white-space:pre-wrap;font-size:17px}
.btns{display:flex;flex-wrap:wrap;gap:8px;margin-top:20px}
button{font:inherit;padding:10px 14px;border:1px solid #888;border-radius:6px;background:#fff;cursor:pointer}
button kbd{font-size:12px;color:#666;margin-right:6px}
button.sel{background:#1d1d1b;color:#fff}button.sel kbd{color:#ccc}
.defs{font-size:13px;max-height:88vh;overflow:auto}.defs h3{margin:.8em 0 .2em;font-size:14px}
.defs p{margin:0;white-space:pre-wrap}.hint{background:#fff6d6;border:1px solid #e0c96a;border-radius:6px;padding:10px;margin-bottom:12px;font-size:15px}.prog{margin-top:14px;color:#666;font-size:14px}
</style>
<div class="wrap"><div class="card" id="main"><p>Loading…</p></div>
<div class="card defs" id="defs"></div></div>
<script>
const KEYS={"1":"T1","2":"T2","3":"T3","4":"NOISE","5":"NOT_ARTICLE"};
const NAMES=[["T1","Critical"],["T2","Notable"],["T3","T3"],["NOISE","Noise"],["NOT_ARTICLE","Not a real article"]];
let cur=null;
const esc=s=>s.replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
async function api(path,body){
  for(let t=0;;t++){
    try{const r=await fetch(path,body?{method:"POST",body:JSON.stringify(body)}:{});return await r.json();}
    catch(e){if(t>=4)throw e;await new Promise(r=>setTimeout(r,150*(t+1)));}  // a dropped connection: retry (labels are idempotent)
  }}
async function show(pos){
  cur=await api("/api/story"+(pos==null?"":"?pos="+pos));
  const m=document.getElementById("main");
  if(cur.finished){m.innerHTML="<h1>All done</h1><p>"+cur.done+" labels saved. Press Save and quit, then tell Claude.</p><div class='btns'><button onclick='quit()'>Save and quit</button> <button onclick='back()'><kbd>B</kbd>Back</button></div>";return;}
  const hint=cur.claude?"<div class='hint'>Second look. You said <b>"+esc(cur.mine)+"</b>; Claude said <b>"+esc(cur.claude.label)+"</b>: "+esc(cur.claude.reason)+"<br>Pick the final tier.</div>":"";
  m.innerHTML=hint+"<div class='meta'>"+esc(cur.source)+" &middot; "+esc(cur.date)+"</div><h1>"+esc(cur.title)+"</h1><div class='body'>"+esc(cur.opening)+"</div><div class='btns'>"+
   NAMES.map(([k,n],i)=>"<button data-k='"+k+"' class='"+(cur.label===k?"sel":"")+"' onclick=\\"pick('"+k+"')\\"><kbd>"+(i+1)+"</kbd>"+n+"</button>").join("")+
   "<button onclick='back()'><kbd>B</kbd>Back</button><button onclick='quit()'><kbd>Q</kbd>Save and quit</button></div><div class='prog'>Story "+(cur.pos+1)+" of "+cur.total+" &middot; "+cur.done+" saved. Saved after every click.</div>";
}
async function pick(k){if(!cur||cur.finished)return;await api("/api/label",{pos:cur.pos,label:k});await show(cur.pos+1);}
async function back(){if(cur&&cur.pos>0)await show(cur.pos-1);}
async function quit(){await api("/api/quit",{});document.getElementById("main").innerHTML="<h1>Saved. You can close this tab.</h1>";}
document.addEventListener("keydown",e=>{if(e.ctrlKey||e.metaKey||e.altKey)return;
  if(KEYS[e.key])pick(KEYS[e.key]);else if(e.key==="b"||e.key==="B"||e.key==="ArrowLeft")back();else if(e.key==="q"||e.key==="Q")quit();});
(async()=>{const t=await api("/api/tiers");
 document.getElementById("defs").innerHTML="<b>Tier definitions</b>"+[["T1 (critical)",t.T1],["T2 (notable)",t.T2],["T3 (background)",t.T3],["NOISE",t.NOISE]].map(([h,x])=>"<h3>"+h+"</h3><p>"+esc(x)+"</p>").join("")+"(t.RULES?"<h3>Tier rules from the prompt</h3><p>"+esc(t.RULES)+"</p>":"")+"<h3>Not a real article</h3><p>Not a news story at all (an ad, a stub, a page with no article).</p>";
 show();})();
</script></html>"""


class OneServer(ThreadingHTTPServer):
    """Refuses to share a port. On Windows the default SO_REUSEADDR lets a second copy bind the same
    port, and the browser then talks to whichever copy answers (stale pages, dropped connections)."""

    allow_reuse_address = False

    def server_bind(self) -> None:
        import socket

        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _bind(host: str, port: int, handler: Any) -> HTTPServer:
    try:
        return OneServer((host, port), handler)
    except OSError as e:
        raise SystemExit(f"Port {port} is already in use ({e.strerror}). Close the other page (press Q on it) "
                         f"or pick another port with --port.") from None


def make_handler(session: Session | ReviewSession, server_ref: list[HTTPServer]):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_GET(self) -> None:
            path, _, query = self.path.partition("?")
            if path == "/":
                self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            elif path == "/api/tiers":
                self._json(session.tiers)
            elif path == "/api/story":
                pos = None
                for kv in query.split("&"):
                    if kv.startswith("pos=") and kv[4:].isdigit():
                        pos = int(kv[4:])
                self._json(session.story(pos))
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            try:
                data = json.loads(body or b"{}")
                if self.path == "/api/label":
                    self._json({"next": session.label(int(data["pos"]), str(data["label"]))})
                elif self.path == "/api/quit":
                    self._json({"ok": True})
                    threading.Thread(target=server_ref[0].shutdown, daemon=True).start()
                else:
                    self._json({"error": "not found"}, 404)
            except (ValueError, KeyError, TypeError) as e:
                self._json({"error": str(e)}, 400)

    return H


def serve(blind_dir: str | Path, host: str = "127.0.0.1", port: int = 8765, tiers_file: str = "tiers.json") -> None:
    session = Session(blind_dir, tiers_file)
    ref: list[HTTPServer] = []
    srv = _bind(host, port, make_handler(session, ref))
    ref.append(srv)
    print(f"Labelling page: http://{host}:{port}/  ({session.first_open()} of {len(session.order)} done). "
          "Press Q on the page, or Ctrl+C here, to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


NAMES = {"T1": "Critical", "T2": "Notable", "T3": "T3", "NOISE": "Noise", "NOT_ARTICLE": "Not a real article"}


class ReviewSession:
    """Owner reviews Claude's labels. Pass 1: label each review story blind (Claude's label is
    never sent). Pass 2: only where the owner differs, show Claude's label and reason; the owner
    picks the final tier. Saved to review_labels.jsonl on every click."""

    def __init__(self, blind_dir: str | Path, round_: str = "", tiers_file: str = "tiers.json"):
        """round_ "" = the first 150 (one Claude label); "topup" = labellers A and B."""
        self.dir = Path(blind_dir)
        self.lock = threading.Lock()
        self.stories = {s["id"]: s for s in
                        (json.loads(x) for x in (self.dir / "pool.jsonl").read_text(encoding="utf-8").splitlines() if x.strip())}
        self.tiers = json.loads((self.dir / tiers_file).read_text(encoding="utf-8"))
        self.round = round_
        sfx = f"_{round_}" if round_ else ""
        if round_ == "topup":
            self.claude = ab_key(self.dir)
        elif round_ == "spotcheck":
            self.claude = topup_key(self.dir)  # the key's label and reason (A=B, or the adjudicator's)
        else:
            rows = [json.loads(x) for x in (self.dir / "claude_labels.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
            self.claude = claude_key(rows)
        self.base = json.loads((self.dir / f"review_set{sfx}.json").read_text(encoding="utf-8"))["ids"]
        self.labels_path = self.dir / f"review_labels{sfx}.jsonl"

    def agrees(self, sid: str, blind: str) -> bool:
        c = self.claude[sid]
        return blind == c["a"] == c["b"] if self.round == "topup" else blind == c["label"]

    def hint(self, sid: str) -> dict[str, str]:
        c = self.claude[sid]
        if self.round == "topup":
            return {"label": f"A: {NAMES[c['a']]} / B: {NAMES[c['b']]}",
                    "reason": f"A: {c['reason_a']} B: {c['reason_b']}"}
        return {"label": NAMES[c["label"]], "reason": c["reason"]}

    def items(self) -> list[tuple[str, str]]:
        """[(story_id, phase)]: all blind items, then (once those are done) the disagreements."""
        rev = read_review(self.labels_path)
        out = [(i, "blind") for i in self.base]
        if all("blind" in rev.get(i, {}) for i in self.base):
            out += [(i, "final") for i in self.base if not self.agrees(i, rev[i]["blind"])]
        return out

    @property
    def order(self) -> list[tuple[str, str]]:
        return self.items()

    def first_open(self) -> int:
        rev = read_review(self.labels_path)
        return next((n for n, (i, ph) in enumerate(self.items()) if ph not in rev.get(i, {})), len(self.items()))

    def story(self, pos: int | None) -> dict[str, Any]:
        with self.lock:
            items, rev = self.items(), read_review(self.labels_path)
            if pos is None:
                pos = next((n for n, (i, ph) in enumerate(items) if ph not in rev.get(i, {})), len(items))
            base = {"pos": pos, "total": len(items), "done": sum(ph in rev.get(i, {}) for i, ph in items)}
            if pos >= len(items):
                return {**base, "finished": True}
            sid, phase = items[pos]
            s = self.stories[sid]
            out = {**base, "finished": False, "source": s["feed_name"], "date": s["published_at"][:10],
                   "title": s["title"], "opening": opening(s["text"]), "label": rev.get(sid, {}).get(phase)}
            if phase == "final":
                out["claude"] = self.hint(sid)
                out["mine"] = NAMES[rev[sid]["blind"]]
            return out

    def label(self, pos: int, label: str) -> int:
        items = self.items()
        if label not in LABELS or not 0 <= pos < len(items):
            raise ValueError("bad label or position")
        sid, phase = items[pos]
        rec = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), "pos": pos, "story_id": sid,
               "phase": phase, "label": label}
        with self.lock:
            with self.labels_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
                f.flush()
        return pos + 1


def serve_review(blind_dir: str | Path, host: str = "127.0.0.1", port: int = 8766, round_: str = "",
                 tiers_file: str = "tiers.json") -> None:
    session = ReviewSession(blind_dir, round_, tiers_file)
    ref: list[HTTPServer] = []
    srv = _bind(host, port, make_handler(session, ref))
    ref.append(srv)
    print(f"Review page: http://{host}:{port}/  ({len(session.base)} stories first, then only the ones we differ on). "
          "Press Q on the page, or Ctrl+C here, to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def review_cli(blind_dir: str | Path, round_: str = "", tiers_file: str = "tiers.json",
               input_fn: Any = input, print_fn: Any = print) -> None:
    """The same review flow in the terminal, with no web server (for when the page won't load).
    1-5 label, b back, q save and quit. Every answer is appended to the same review file."""
    import textwrap

    session = ReviewSession(blind_dir, round_, tiers_file)
    names = [("T1", "Critical"), ("T2", "Notable"), ("T3", "T3"), ("NOISE", "Noise"), ("NOT_ARTICLE", "Not a real article")]
    def show_rules() -> None:
        for k, label in (("T1", "T1 (critical)"), ("T2", "T2 (notable)"), ("T3", "T3 (background)"), ("NOISE", "NOISE"), ("RULES", "Rules")):
            if session.tiers.get(k):
                print_fn(f"\n## {label}\n" + textwrap.fill(session.tiers[k], 100))

    if input_fn is input:
        print_fn("Type r at any prompt to show the written tier rules.")
    pos = session.first_open()
    while True:
        st = session.story(pos)
        if st["finished"]:
            print_fn(f"\nAll done: {st['done']} answers saved. You can close this window.")
            return
        print_fn("\n" + "=" * 78)
        if st.get("claude"):
            print_fn(f"SECOND LOOK. You said: {st['mine']}. Claude's side: {st['claude']['label']}: {st['claude']['reason']}")
        print_fn(f"[{st['pos'] + 1}/{st['total']}] {st['source']}  {st['date']}")
        print_fn(textwrap.fill(st["title"].upper(), 78))
        print_fn(textwrap.fill(st["opening"], 78))
        if st.get("label"):
            print_fn(f"(your saved answer: {NAMES[st['label']]})")
        print_fn("1 Critical  2 Notable  3 T3  4 Noise  5 Not a real article  |  r rules  b back  q save and quit")
        while True:
            ans = input_fn("> ").strip().lower()
            if ans in "12345" and ans:
                pos = session.label(pos, names[int(ans) - 1][0])
                break
            if ans == "b" and pos > 0:
                pos -= 1
                break
            if ans == "r":
                show_rules()
            if ans == "q":
                print_fn("Saved. Run the same command to resume.")
                return
