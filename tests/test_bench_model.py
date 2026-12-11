"""scripts/bench_model.py: a card that stops answering ends the run, keeping finished passes.

No GPU or llama-server: nvidia-smi and the model call are faked in a child process.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).parent.parent

_CHILD = """
import runpy, subprocess, sys, time
from harvester.enrich.client import EnrichmentClient

lost = []

def nvidia_smi(*args, **kwargs):
    assert kwargs["timeout"]
    if lost:
        raise subprocess.TimeoutExpired("nvidia-smi", kwargs["timeout"])
    return "100\\n"

calls = []

def enrich(self, article, cfg):
    calls.append(1)
    if len(calls) > 2:  # the second pass hangs on a dead card
        lost.append(1)
        time.sleep(60)
    return {"tier": "T3", "editorial_tone": {"label": "neutral"}, "tags": []}

subprocess.check_output = nvidia_smi
EnrichmentClient.enrich = enrich
sys.argv = ["bench_model.py", "t", "1", "2", "0"]
runpy.run_path(sys.argv_script, run_name="__main__")
"""


def test_a_lost_card_stops_the_run_and_keeps_the_finished_pass(tmp_path: Path) -> None:
    shutil.copytree(_ROOT / "configs" / "profiles", tmp_path / "configs" / "profiles")
    shutil.copytree(_ROOT / "prompts", tmp_path / "prompts")
    (tmp_path / "tests" / "golden").mkdir(parents=True)
    for source in sorted((_ROOT / "tests" / "golden").glob("*.json"))[:2]:
        shutil.copy(source, tmp_path / "tests" / "golden")
    child = _CHILD.replace("sys.argv_script", repr(str(_ROOT / "scripts" / "bench_model.py")))

    done = subprocess.run(
        [sys.executable, "-c", child], cwd=tmp_path, capture_output=True, text=True, timeout=45,
        env={**os.environ, "PYTHONPATH": str(_ROOT)},
    )

    assert done.returncode == 3, done.stderr
    assert "graphics card stopped responding" in done.stderr
    report = json.loads((tmp_path / "output" / "bench" / "bench_t.json").read_text())
    assert len(report["golden_runs"]) == 1
    assert report["golden_runs"][0]["summary"]["n"] == 2
    assert report["aborted"]
