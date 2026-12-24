"""Fresh-install check: follow the setup guide with a fake model server and saved feeds.

For a THROWAWAY copy of the project only: it points the topic packs at itself and
writes configs/my-settings.yaml. .github/workflows/fresh-install.yml runs it after
installing the project and building the dashboard. It needs no graphics card, no
model and no internet. To run it by hand, copy the project somewhere else first,
then: python scripts/fresh_install_check.py --scratch
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FEED = (ROOT / "tests" / "fixtures" / "fresh_install" / "feed.xml").read_text(encoding="utf-8")
STORIES_PER_FEED = 20

ANSWER = {
    "summary": "The council voted to add bus lanes on Main Street, with work due in spring.",
    "tier": "T3",
    "tier_rationale": "A routine local decision with nothing to act on today.",
    "editorial_tone": {"label": "neutral", "score": 0.0, "rationale": "Plain reporting of the vote."},
    "predicted_reaction": {"label": "neutral", "score": 0.0, "rationale": "Mild local interest."},
    "tags": ["transport", "city council"],
}


class FakeServer(BaseHTTPRequestHandler):
    """The two llama-server addresses the program uses, plus feeds and articles."""

    protocol_version = "HTTP/1.1"  # keep connections open, as real servers do

    def log_message(self, *args: object) -> None:
        pass

    def _send(self, body: str, kind: str, status: int = 200) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        base = f"http://127.0.0.1:{self.server.server_address[1]}"
        if self.path == "/v1/models":
            self._send(json.dumps({"data": [{"id": "harvester-enrich"}]}), "application/json")
        elif match := re.fullmatch(r"/feed/([\w-]+)\.xml", self.path):
            head, rest = FEED.split("<item>", 1)
            item, tail = rest.split("</item>", 1)
            now = datetime.now(UTC)
            items = "".join(
                f"<item>{item}</item>".replace("{n}", str(n)).replace(
                    "{date}", format_datetime(now - timedelta(minutes=10 * n)))
                for n in range(STORIES_PER_FEED)
            )
            xml = (head + items + tail).replace("{feed}", match[1]).replace("{base}", base)
            self._send(xml, "application/rss+xml")
        elif self.path.startswith("/article/"):
            words = "The council voted to add bus lanes on Main Street this spring. " * 8
            self._send(f"<html><body><article><p>{words}</p></article></body></html>", "text/html")
        else:
            self._send("not found", "text/plain", 404)

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path != "/v1/chat/completions":
            self._send("not found", "text/plain", 404)
            return
        reply = {"choices": [{"message": {"content": json.dumps(ANSWER)}}], "usage": {}}
        self._send(json.dumps(reply), "application/json")


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # many stories are asked for at once


def point_packs_at(base: str) -> int:
    count = 0
    for path in sorted((ROOT / "configs" / "packs").glob("*.yaml")):
        def local(match: re.Match[str], key: str = path.stem) -> str:
            nonlocal count
            count += 1
            return f"url: {base}/feed/{key}-{count}.xml"

        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"url: https?://[^\s}]+", local, text), encoding="utf-8")
    return count


def step(title: str, command: list[str], env: dict[str, str]) -> str:
    print(f"\n=== {title}: {' '.join(command[1:])}", flush=True)
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=600)
    print(done.stdout)
    if done.returncode:
        print(done.stderr[-4000:])
        raise SystemExit(f"FAILED: {title}")
    return done.stdout


def fetch(url: str) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=10) as resp:
        return resp.read().decode("utf-8")


def stories(dashboard: str) -> int:
    return json.loads(fetch(f"{dashboard}/api/articles?limit=1"))["total"]


def free_port() -> int:
    """A port nothing else is using, so the check never reads another program's pages."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def check_dashboard(env: dict[str, str], port: int) -> int:
    server = subprocess.Popen([sys.executable, "-m", "harvester", "serve", "--port", str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL)
    try:
        dashboard = f"http://127.0.0.1:{port}"
        for _ in range(60):
            if server.poll() is not None:
                raise SystemExit("FAILED: the dashboard server stopped while starting")
            try:
                fetch(f"{dashboard}/api/profile")
                break
            except OSError:
                time.sleep(0.5)
        if "<div id=\"root\"" not in fetch(f"{dashboard}/"):
            raise SystemExit("FAILED: the dashboard page did not load. Was the frontend built?")
        return stories(dashboard)
    finally:
        server.terminate()
        server.wait(timeout=30)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scratch", action="store_true", help="This copy may be thrown away")
    args = parser.parse_args()
    mine = ROOT / "configs" / "my-settings.yaml"
    if not (args.scratch or os.environ.get("GITHUB_ACTIONS")):
        raise SystemExit("This changes the topic packs. Run it on a throwaway copy with --scratch.")
    if mine.exists() or (ROOT / ".env").exists():
        raise SystemExit("This copy has your settings or .env. Use a fresh, throwaway copy.")

    server = Server(("127.0.0.1", 0), FakeServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"Fake model server and {point_packs_at(base)} saved feeds at {base}")
    shutil.copy(ROOT / "configs" / "my-settings.example.yaml", mine)

    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "LLM_BASE_URL": f"{base}/v1",
        # Nothing may leave this machine: the reaction lookups then simply fail.
        "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
        "NO_PROXY": "127.0.0.1,localhost",
        "DISCORD_BRIEFING_WEBHOOK_URL": "", "NTFY_TOPIC": "",
        "SH_BRIEFING_DIR": "", "SH_BACKUP_DIR": "",
    }
    program = [sys.executable, "-m", "harvester"]
    step("Check the setup", [*program, "doctor"], env)
    step("First edition", [*program, "run", "--first"], env)
    first = check_dashboard(env, free_port())
    if first != 30:
        raise SystemExit(f"FAILED: the first edition shows {first} stories, expected about 30")
    print(f"\nThe dashboard shows {first} stories.")
    step("The next normal run", [*program, "run"], env)
    after = check_dashboard(env, free_port())
    if after <= first:
        raise SystemExit("FAILED: the next run did not pick up the stories the first one skipped")
    print(f"\nThe dashboard shows {after} stories.")

    every = [p.stem for p in sorted((ROOT / "configs" / "packs").glob("*.yaml"))]
    mine.write_text(f"packs: [{', '.join(every)}]\n", encoding="utf-8")
    step("All packs together", [*program, "validate-config"], env)
    server.shutdown()
    print("\nFresh-install check passed.")


if __name__ == "__main__":
    main()
