# Setup Guide

## Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12+ | Use `python --version` to check |
| Node.js | 22 | For the dashboard frontend |
| llama.cpp (`llama-server`) | Recent release | From [github.com/ggml-org/llama.cpp/releases](https://github.com/ggml-org/llama.cpp/releases) |
| GPU | Strongly recommended | A 12 GB card (RTX 5070) runs the 8B model at about 80 t/s; CPU-only works but is far too slow for a daily run |

---

## Step 1 — Clone and install

```bash
git clone https://github.com/shehzanwar/signal-harvester.git
cd signal-harvester

python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux

pip install -e ".[dev]"
```

---

## Step 2 — Start a local llama-server

The pipeline talks to a standalone `llama-server` over its OpenAI-compatible API. See
[llamacpp-backend.md](llamacpp-backend.md) for the Windows CUDA install (which zips to download,
which DLLs to co-locate). Then download a GGUF (the production model is Qwen3-8B, Q5_K_M, about
5.4 GB) and start the server:

```bash
llama-server -m /path/to/Qwen3-8B-Q5_K_M.gguf -c 16384 -np 1 -ngl 999 \
  --host 127.0.0.1 --port 11435 --flash-attn on
```

Verify it is up and on the GPU:

```bash
curl http://127.0.0.1:11435/v1/models      # should return JSON
nvidia-smi                                  # llama-server should hold several GB of VRAM
```

`-np` must match `llm.concurrency` in the profile (1 by default). For scheduled runs you don't need to
keep the server running: `scripts/ensure_llamaserver.ps1` starts it (or restarts it after a crash) as
the first step of `publish.cmd` and `run_harvester.cmd`. Edit the paths at the top of that script first.

---

## Step 3 — Validate your config

```bash
python -m harvester validate-config
# Config valid:
#   profile       : daily-briefing
#   feeds         : 50
#   watch_topics  : ['breaking news', ...]
#   model         : harvester-enrich
#   output.root   : output/daily-briefing
```

---

## Step 4 — Run the pipeline

```bash
python -m harvester run
# [daily-briefing] Run a3f8c2d1 — fetched=360 new=357 enriched=357 failed=0
```

Output is written to `output/daily-briefing/`:
- `articles/YYYY/MM/<id>.json` — one file per article, only if `output.formats` includes `json`
- `digests/YYYY-MM-DD.md` — human-readable daily briefing
- `daily-briefing.db` — SQLite state database

---

## Step 5 — Start the dashboard

### Option A — Docker (recommended for always-on use)

```bash
# Build and start
docker compose up -d api

# Dashboard: http://localhost:8001
# API docs:  http://localhost:8001/api/docs
```

The `output/` directory (database, digests) and `configs/` are bind-mounted so
data persists and profile edits take effect on container restart. The
`frontend/dist/` directory is also bind-mounted, so:

```bash
# After any frontend code change — no Docker rebuild needed:
cd frontend && npm run build
# Changes are live immediately at http://localhost:8001
```

**When you DO need to rebuild the image** (Python package changes, new
`harvester/` backend code, `pyproject.toml` changes):

```bash
docker compose build api && docker compose up -d api
```

The pipeline can be run as a one-shot container:

```bash
docker compose run --rm pipeline
```

### Option B — native Python

```bash
# Build the frontend first (only needed once, or after frontend changes)
cd frontend && npm run build && cd ..

# Then serve everything as one process
python -m harvester serve
# Dashboard: http://127.0.0.1:8001
# API docs:  http://127.0.0.1:8001/api/docs
```

During development, run the API and frontend dev server separately:

```bash
# Terminal 1:
python -m harvester serve

# Terminal 2:
cd frontend && npm run dev
# Dashboard at http://localhost:5173 (proxies /api to :8001)
```

> **Port note:** The default serve port is `8001`. Port `8000` is reserved for
> other local services. Change with `--port N` if needed.

---

## Step 6 — Schedule daily runs (Windows Task Scheduler)

Run once from the project root in a Command Prompt (not PowerShell):

```cmd
schtasks /Create /TN "SignalHarvester\DailyBriefing" ^
  /TR "\"%CD%\scripts\run_harvester.cmd\"" ^
  /SC DAILY /ST 06:00 /RU %USERNAME% /F
```

`%CD%` captures the project root at registration time. Change `/ST 06:00` to your preferred wake-up time.

Verify it registered:

```cmd
schtasks /Query /TN "SignalHarvester\DailyBriefing" /V /FO LIST
```

Test without waiting:

```cmd
schtasks /Run /TN "SignalHarvester\DailyBriefing"
# then check logs\scheduler.log
```

**NAS output:** Use a UNC path in your YAML (`\\NAS\intel\...`), not a mapped drive letter — Task Scheduler runs under a different user context and mapped drives may not be visible.

**Full publish cycle** (pipeline, then the public demo and private site): use the `publish.cmd` command in [operations.md](operations.md#schedule-it). It needs a configured git remote.

---

## Running multiple profiles

Each profile gets its own scheduled task invocation:

```bash
# Profile flag selects the config
python -m harvester --profile configs/profiles/soccer-intel.yaml run
python -m harvester --profile configs/profiles/ai-research.yaml run

# Or from the Task Scheduler cmd wrapper:
scripts\run_harvester.cmd configs\profiles\soccer-intel.yaml
```

Each profile writes to its own output directory and SQLite database.
