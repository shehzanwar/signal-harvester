# signal-harvester

**A self-hosted, configurable intelligence pipeline that turns any set of RSS feeds into a tiered, sentiment-scored daily briefing. The LLM runs on your own GPU, and your reading habits never leave your browser.**

---

## Why this exists

Most news aggregators optimize for volume. This pipeline optimizes for **signal**: every article is classified by urgency tier (T1/T2/T3/Noise) and by editorial tone using a locally-run LLM. The result is a daily briefing that tells you what to act on, what to note, and what to skip, before you've opened a single link.

**Private by design:**
- Article text is summarized and tiered by a model running on your own hardware. No LLM API, no API keys, no per-token bill.
- Personalization ("For You" ranking, saves, mutes, reading stats) lives only in the browser's `localStorage`. There is no analytics and no account.
- The only outbound traffic is fetching public feeds and public social counters (HN, Lemmy, Mastodon), plus the optional Discord/ntfy notifications you configure.

---

## Multiple domains, one engine

The pipeline is domain-agnostic. All domain knowledge lives in a single YAML profile file.

| Profile | Feeds | Use case |
|---|---|---|
| `daily-briefing` (live) | 39 across technology, finance, politics, sports, world (incl. 5 Reddit subreddits) | General daily intelligence briefing: the profile running in production |
| `personal-finance` | 12 across banking, investing, policy, general | Tax policy, Fed rate decisions, retirement rules, credit card changes, filtered for personal financial impact rather than market news |
| `soccer-intel` | 9 | Transfer market, injury reports, tactical analysis |
| `ai-research` | 12 (arXiv cs.AI/LG/CL, lab blogs, and more) | Foundation model releases, benchmark results, policy |

Adding a new domain: copy a YAML file, edit feeds and tier criteria. Zero code changes. ([Guide →](docs/adding-a-domain.md))

---

## Architecture

```
RSS feeds ──► fetch ──► extract ──► enrich ──► cluster ──► social ──► export ──► prune ──► briefing
              │          │           │           │            │          │                      │
              │          │           │           │            │          │                      └─ LLM-written Discord morning briefing
              │          │           │           │            │          └─ JSON archive + Markdown digest + SQLite
              │          │           │           │            └─ HN / Lemmy / Mastodon score + comment counts
              │          │           │           └─ embedding-based near-duplicate clustering
              │          │           └─ local llama.cpp LLM: tier, summary, tags, entities, editorial tone, predicted reaction
              │          └─ trafilatura article text
              └─ conditional GET (ETag / Last-Modified), per-article dedup in SQLite

                                  ▼
          FastAPI + React dashboard  (or a static export published to GitHub Pages)
```

Each stage lives in its own module under `harvester/stages/` and shares one `RunContext`; `harvester/pipeline.py` only wires them together. The SQLite store is split by area under `harvester/store/` (articles, queries, stats, signals, feeds, runs, retention).

**Stack rationale:**

| Layer | Choice | Why |
|---|---|---|
| Ingestion | `feedparser` + `httpx` | De-facto RSS standard; httpx for timeouts, retries and conditional GET |
| Extraction | `trafilatura` | Best open-source article text extraction |
| LLM | **llama.cpp** (`llama-server`, local) | OpenAI-compatible `/v1/chat/completions`; ~80 t/s on a Blackwell GPU with `--flash-attn on`. See [docs/llamacpp-backend.md](docs/llamacpp-backend.md) |
| Social signals | HN (Algolia), Lemmy, Mastodon public APIs | Keyless; score and comment counts shown next to each article |
| Validation | Pydantic v2 | Config schema and LLM output schema, one tool for both |
| State | SQLite WAL + FTS5 | Zero-ops, single file, inspectable, idempotent by design; full-text search |
| Scheduling | Windows Task Scheduler / cron | External scheduler beats an in-process daemon: survives reboots and runs missed jobs on wake |
| API | FastAPI | Dashboard endpoints, static JSON export, auto OpenAPI docs |
| Frontend | React 18 + Vite + TypeScript + Tailwind | Modern and fast; static build target for GitHub Pages |
| Deployment | Docker Compose (always-on API) + GitHub Pages (static snapshot) | Two separate Vite build targets, see [Deployment](#deployment) |

---

## Quickstart

```bash
# 1. Set up a local llama.cpp server (see docs/llamacpp-backend.md for the
#    full Windows CUDA setup: DLLs, model download, launch flags)
llama-server -m /path/to/Qwen3-8B-Q5_K_M.gguf -c 16384 -np 1 -ngl 999 \
  --host 127.0.0.1 --port 11435 --flash-attn on

# 2. Clone and install Python dependencies
git clone https://github.com/shehzanwar/signal-harvester.git
cd signal-harvester
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"

# 3. Validate your profile (optional but recommended)
python -m harvester validate-config

# 4. Run the pipeline
python -m harvester run

# 5. Build the frontend and start the dashboard
cd frontend && npm run build && cd ..
python -m harvester serve
# → http://localhost:8001
```

**Docker (always-on):** `docker compose up -d api`. The frontend is live-mounted, so `npm run build` updates the site without a container rebuild. `llama-server` runs natively on the host GPU; the container reaches it via `host.docker.internal`. See [Deployment](#deployment) below and [docs/setup.md](docs/setup.md).

Full setup guide: [docs/setup.md](docs/setup.md)

### Command line

| Command | What it does |
|---|---|
| `run` | Fetch, extract, enrich, cluster, write today's digest |
| `serve` | Start the dashboard (API + frontend) |
| `backfill` | Re-enrich articles by date range or status class |
| `weekly-digest` | Week-in-review Markdown digest |
| `prune` | Delete old articles per the retention policy |
| `prompt-stats` | Prompt version coverage and stale-article count |
| `validate-config` | Validate the profile YAML and exit |
| `eval` | Score a model/prompt combo against the golden set |
| `export` | Export the public demo's data files |
| `publish-data` | Force-push the exported data to the `data-briefing` branch |
| `private-deploy` | Build and upload the private site, then check it asks for a login |
| `private-check` | Check that every private address asks for a login |
| `pull-taps` | Save feedback and follow taps from the private site |
| `obsidian` | Export articles to an Obsidian vault |
| `briefing-exists` | Exit 0 if a productive run already finished today (used by `publish.cmd` to skip duplicate work) |

---

## Configuration reference

```yaml
profile: personal-finance
dashboard_title: "Personal Finance"

feeds:
  - name: Federal Reserve Press
    url: https://www.federalreserve.gov/feeds/press_all.xml
    trust: high   # high | medium | low
    category: policy

watch_topics: ["federal reserve interest rate decisions", "tax law changes and IRS guidance", "retirement account rules (401k, IRA, Roth)"]
sentiment_target: "a prudent saver and investor's view of financial developments"

tiers:
  T1: "Tax law enacted; Fed rate decision affecting mortgages/savings; Social Security/Medicare rule change in effect"
  T2: "Credit card fee/rewards change at a major issuer; proposed (not yet enacted) legislation; mortgage rate move >0.5%/week"
  T3: "Routine product reviews; general financial advice; bank earnings; economic data without a policy implication"

llm:
  backend: llamacpp
  model: harvester-enrich            # arbitrary label; llama-server serves whatever GGUF it launched with
  base_url: http://localhost:11435/v1
  num_ctx: 16384
  max_article_tokens: 1500
  concurrency: 1                     # must match llama-server's -np

output:
  root: "output/personal-finance"   # UNC paths work: \\NAS\intel\personal-finance
  formats: [json, markdown]
```

**Key design decision:** the "choose the lower tier when uncertain" rule is baked into the prompt. This intentionally fights small-model tier inflation, where an 8B model might classify everything as T1.

---

## LLM setup

The pipeline talks to a standalone `llama-server` process over its OpenAI-compatible `/v1/chat/completions` endpoint. `llamacpp` is the only backend. Full Windows CUDA setup (DLL sourcing, launch flags, throughput tuning) is in [docs/llamacpp-backend.md](docs/llamacpp-backend.md).

### Model in production: `Qwen3-8B` (Q5_K_M GGUF)

Strong instruction following and JSON reliability for its size, ~80 t/s and about 3.5 s per article on a 12 GB Blackwell GPU with `--flash-attn on`.

```bash
llama-server -m /path/to/Qwen3-8B-Q5_K_M.gguf -c 16384 -np 1 -ngl 999 \
  --host 127.0.0.1 --port 11435 --flash-attn on
```

**Swapping models:** don't adopt on impression alone. Validate against the golden set first (see [Golden set & CI](#golden-set--ci)), and check per-tier recall, not only overall accuracy. A model comparison against Gemma 4 12B had a slightly higher overall score but demoted roughly a third of the T2 stories and every T1 in a real day's sample, because the golden set is mostly T3. Qwen3-8B stayed.

---

## Golden set & CI

`tests/golden/` holds **50 hand-labeled articles** (expected tier, editorial tone, predicted reaction) used to catch prompt and model regressions before they reach production. Three GitHub Actions workflows:

| Workflow | Runs |
|---|---|
| [ci.yml](.github/workflows/ci.yml) | `ruff`, `mypy`, `pytest -m "not slow"` (including a full-pipeline snapshot test with a faked network and LLM), frontend `eslint` and `tsc -b` |
| [golden-validate.yml](.github/workflows/golden-validate.yml) | `scripts/validate_golden.py` plus the unit tests on any change to `configs/profiles/**`, `prompts/**`, `tests/golden/**`, or `harvester/enrich/**` |
| [deploy.yml](.github/workflows/deploy.yml) | Builds the public demo from `main` and the data branch, and deploys it to GitHub Pages |

```bash
python -m harvester eval --golden-set tests/golden   # score a model/prompt combo (needs llama-server)
python scripts/validate_golden.py tests/golden/      # schema-only check (what CI runs)
python scripts/bench_model.py <label> <port> 3 60    # benchmark a server: golden x3 + a real-batch sample
```

---

## Dashboard

The dashboard is a single-page React app served by FastAPI at `localhost:8001` (or exported as a static JSON snapshot for GitHub Pages, see [Deployment](#deployment)).

**Visual hierarchy:**
- **T1** articles: the top 5 always render full-width with a red accent border, fully expanded. The rest collapse behind an "All Critical (N)" toggle, so a heavy news day doesn't bury the top stories under dozens more of the same tier
- **T2**: responsive 3-column card grid
- **T3**: compact collapsible list, headline and metadata only. Full summary on hover (desktop) or tap-through to the detail panel (touch)
- **Noise**: hidden, count shown in the footer ("41 items filtered as noise")
- **KPI strip** (sticky header): today's new articles, T1 count, average sentiment bar, noise count, last run time and a health dot
- **Date grouping:** Today / Yesterday / This Week / Earlier, shown only when a section actually spans more than one bucket
- **5-min mode:** a condensed view of all Critical plus the top 3 Notable stories, for a fast catch-up read

**Two sentiment layers:**
- **Editorial tone:** how the *journalist* frames the story (label, score, rationale)
- **Predicted reaction:** the LLM's estimate of how the general public would react to the news itself, independent of the article's framing

**Social signals:** cards and the detail panel show score and comment counts from Hacker News, Lemmy and Mastodon where a story was found, with a permalink to the discussion. All three are keyless and best-effort. Twitter/X, YouTube and Bluesky were removed in v2: they needed credentials or cookies that expire, and nothing downstream read the comment text.

#### Reddit (RSS, not social API)

Reddit is ingested as regular RSS feeds (subreddit `.rss` endpoints, see the `Reddit r/...` entries in [configs/profiles/daily-briefing.yaml](configs/profiles/daily-briefing.yaml)), not as a social-signal source. reddit.com blocks unauthenticated `.json` API access outright (403, regardless of User-Agent), and OAuth app registration for new personal projects has been locked down since mid-2026, so there is no credentialed path either. This trades comment text and upvote counts (Reddit's Atom feeds have never carried either) for Reddit posts as first-class content: the LLM tiers them on title and content alone, and a post covering a story already caught by another feed usually clusters with it by title similarity rather than duplicating. The feed endpoint rate-limits to about 1 request per minute regardless of auth, so [harvester/sources/rss.py](harvester/sources/rss.py) has a Reddit-specific throttle.

**For You feed:** a learned, cross-tier ranking that personalises the order from your reading behaviour. Signals are collected entirely client-side (opens, dwell time, saves, mutes, and a weak "skip" signal via `IntersectionObserver`: an article visible for 2 s or more without being opened nudges its weight down slightly) and stored in `localStorage`, so nothing is sent anywhere. Category exploration uses real Thompson sampling (a proper Beta draw via the Gamma-ratio method) to occasionally surface a category you haven't engaged with, so the feed doesn't collapse into a filter bubble. Ranking uses Maximal Marginal Relevance (λ=0.7, weighted toward the backend's own cluster grouping over frontend tag overlap) to stay diverse as the model learns. The score breakdown for any article is in its detail panel ("Why ranked here?").

**Navigation:** category chips (feed-derived, deterministic, no LLM involved) filter the whole dashboard. A category with a genuine internal split gets a second-level subcategory row (for example `technology` → `ai`/`security`), shown only when two or more subcategories actually have articles. A separate tag-chip bar surfaces the top trending tags: above the feed on desktop, inside the Filters sheet on mobile. Fully responsive down to phone width, with a single-column layout, bottom nav and 44 px touch targets.

**Batch operations:** multi-select mode lets you mark-read, save, or mute several articles at once from a floating action bar. Every batch action, and every single-article save/read/mute, shows an undo toast rather than committing silently. A "new since last visit" badge (backed by a real `localStorage` timestamp) and a Reading Stats panel round out the session tools.

**Blindspots & On This Day:** the Blindspots panel surfaces T1/T2 stories from the last 2 days covered by exactly one source: important per the enrichment model, but not picked up elsewhere in the feed set. On This Day resurfaces the top T1 story from 7 and 30 days ago (T1 is the one tier exempt from retention pruning, see [Pipeline reliability](#pipeline-reliability)), plus real historical events for today's date from Wikipedia's public on-this-day API (frontend-only, cached in `localStorage` per calendar day). Both panels read the full dataset regardless of the current filter, and both are collapsed by default so they don't compete with the feed on a phone's first screen. The detail panel's cluster section is a chronological story timeline (first-reported marker, one entry per source, current article called out).

**Reading streak:** a small readout in the KPI strip (`🔥 Nd streak · X/50 this week`), backed by `localStorage`. No badges or pop-ups.

### Mobile

Below `640px`, a lightweight headline-card variant replaces `ArticleCard` everywhere in the feed, with swipe-left-to-save and swipe-right-to-read gestures (Pointer Events, so mouse drag works in a desktop browser too). The detail panel adds a drag handle and swipe-down-to-dismiss, and the page supports pull-to-refresh. A first-visit topic picker seeds "For You" with an initial affinity. The bottom nav's Today tab carries an unread badge and a progress ring. The "Background" tier (routinely 70%+ of all articles) is virtualized with `@tanstack/react-virtual`, and the public demo loads today's cards first, the last 7 days next, and older months only on scroll or search, so first paint on a phone doesn't wait on a multi-MB payload.

Implementation notes for the mobile, ranking and feature work: [docs/mobile-perf-plan.md](docs/mobile-perf-plan.md).

---

## Pipeline reliability

- **Idempotent:** re-running never duplicates articles or re-summarizes processed ones
- **Per-article isolation:** one dead feed or malformed article never kills the run
- **LLM output validation:** Pydantic schema check, then one retry that is *different* from the first attempt: the validation error is appended to the prompt so the model can correct itself. Over-long `tags` and `entities` lists are truncated instead of rejected, which removed the single biggest source of failed calls (more than 1,200 in two days). Anything still invalid is quarantined as `failed_llm` and never corrupts storage
- **Retry counters:** first-attempt failures and retries are counted per run, so a prompt or model regression shows up as a number
- **Backfill:** re-enrich any date range or status class after a model upgrade: `python -m harvester backfill --status failed_llm`
- **Provenance:** every enrichment row records the model name and prompt version it was produced by
- **Prompt drift detection:** a sha256 hash of the actual prompt *template file* is logged every run and stored per run. `harvester prompt-stats` flags when the template changed without a `PROMPT_VERSION` bump, which the version string alone can't catch
- **Conditional GET:** feeds are fetched with `If-None-Match` / `If-Modified-Since` from stored validators; a `304` skips the feed. Validators expire after 7 days so a feed is always fully re-read at least weekly
- **Tiered retention:** T1 kept forever; T2/T3/NOISE prune on independent, shorter windows (defaults 90d/21d/3d). Raw `extracted_text` and LLM `raw_response` are cleared 7 days after enrichment (summary, tier, sentiment and tags are untouched). Configurable per profile under `retention:`
- **Feed staleness warning:** logs a warning for any feed that has gone 48 h without returning an article; the dashboard's feed-health tab shows the same data
- **Context budget warning:** the LLM client logs a warning when a call's token usage crosses 90% of `num_ctx`, so context overflow shows up as a log line instead of a silently truncated prompt
- **Backend fast-fail:** before enrichment starts, `EnrichmentClient.health_check()` probes the LLM backend once. If it is unreachable the run skips enrichment immediately instead of discovering it one article at a time, and articles are left untouched (not marked `failed_llm`) so the retry budget isn't spent on attempts that never happened
- **llama-server health check:** [scripts/ensure_llamaserver.ps1](scripts/ensure_llamaserver.ps1) checks whether llama-server is responding, starts it if not, and waits up to 2 minutes for the model to load. `publish.cmd` and `run_harvester.cmd` call it as their first step, so the server runs on demand rather than at login. After the pipeline step, [scripts/stop_llamaserver.ps1](scripts/stop_llamaserver.ps1) stops a server that the check started (it records the process id in `logs/llama-server.pid`; a server you started by hand is left alone), so the model leaves the GPU as soon as the run is done. It exists because a crashed llama-server once stayed down across two scheduled runs (about 800 failed enrichments) before anyone noticed
- **Push notifications (ntfy):** optional, gated on the `NTFY_TOPIC` env var (ntfy.sh, free, no account). Fires on backend-unreachable aborts, high-failure-rate runs (at least 5 failures and over 20%), a failed llama-server start, and a restart of a hung server
- **Morning briefing (Discord):** optional, gated on `DISCORD_BRIEFING_WEBHOOK_URL` (deliberately not `DISCORD_WEBHOOK_URL`, which collides with other webhook automations set as OS-level env vars and silently wins over `.env`). Once per run with new articles, the same local LLM writes a short narrative summary (3-6 paragraphs, under 350 words) over a capped, mixed-tier set of the day's stories and posts it as a Discord embed. A separate breaking-T1 alert fires for any *new* T1 story whose aggregated social score exceeds 500. See [harvester/notify.py](harvester/notify.py) and `summarize_briefing` in [harvester/enrich/client.py](harvester/enrich/client.py)
- **Skips duplicate work:** `publish.cmd` checks `briefing-exists` and skips the health check and pipeline when today's run already completed (`HARVESTER_FORCE=1` overrides)
- **Golden-set gated:** prompt and profile changes run against the 50-article golden set in CI before they can regress production (see [Golden set & CI](#golden-set--ci))

---

## Deployment

There are two surfaces:

| | Public demo | Private site |
|---|---|---|
| Where | GitHub Pages | Cloudflare Pages behind a login ([setup](docs/private-site.md)) |
| Shows | Headlines, AI summaries, tiers, links out | The same, plus free-article text, library links, taste matches, feedback and follow buttons |
| Build | `npm run build:static` (in CI), base `/signal-harvester/` | `npm run build:private` (on the PC), base `/` |
| Data | JSON files pushed to GitHub | JSON files uploaded straight to Cloudflare |

`scripts/publish.cmd` runs the pipeline, exports the demo's data and force-pushes it as a single commit to the orphan `data-briefing` branch. [deploy.yml](.github/workflows/deploy.yml) then builds the frontend from `main`, adds that data and deploys. `main` gets no data commits. The export lists every field it publishes, so article text and personal fields stay on the PC.

The local FastAPI dashboard is separate: `npm run build` into `frontend/dist/`. Building a static target into that folder breaks it, since it would then look for JSON files that don't exist on that server.

**Frontend vs. backend changes need different steps.** `docker-compose.yml` bind-mounts `./frontend/dist` into the `api` container, so `npm run build` updates the live dashboard immediately. It does **not** mount `harvester/`: that Python source is baked into the image at build time, so any change to `harvester/**` (API routes, DB schema, pipeline logic) needs an explicit rebuild:

```bash
docker compose build api && docker compose up -d api
```

Skipping this is a silent failure, not an error: the container keeps serving the old code with no indication anything is stale. If a new API endpoint 404s or a bugfix doesn't seem to apply against the Docker dashboard, rebuild first.

[scripts/publish_site.cmd](scripts/publish_site.cmd) re-exports and pushes the demo's data from the current database *without* re-running the pipeline. A frontend-only change needs neither script: merging it to `main` rebuilds the demo.

## Scheduling

One Windows Scheduled Task, independent of any terminal or logged-in app. **`SignalHarvester\DailyBriefing`** runs the full publish cycle (llama-server health check → pipeline → export → push to the `data-briefing` branch) daily at 6 AM, and runs a missed job when the PC next wakes (`StartWhenAvailable`):

```cmd
schtasks /Create /TN "SignalHarvester\DailyBriefing" ^
  /TR "cmd.exe /c \"%CD%\scripts\publish.cmd\"" ^
  /SC DAILY /ST 06:00 /RU %USERNAME% /F
```

Wrap the target in `cmd.exe /c "..."` as shown: a bare `/TR` with a space in the project path gets silently mis-split by `schtasks`. For `StartWhenAvailable` and other settings `/Create` can't express, import a task XML instead (UTF-16 encoded). `/F` makes re-running idempotent.

The llama-server health check is not a separate recurring task. It is the first step of `publish.cmd` / `run_harvester.cmd`, so the backend is checked once, immediately before the run that needs it. It only does real work when llama-server is actually down: it then loads the GGUF onto the GPU, which competes for VRAM if a game is using the GPU at that moment. [scripts/run_llamaserver_watchdog.cmd](scripts/run_llamaserver_watchdog.cmd) runs the same check manually.

Verify: `schtasks /Query /TN "SignalHarvester\DailyBriefing" /V /FO LIST`. Test immediately: `schtasks /Run /TN "SignalHarvester\DailyBriefing"`, then tail `logs\scheduler.log`.

---

## Output artifacts

Each run produces:

```
output/daily-briefing/
  daily-briefing.db             ← SQLite state (WAL mode, FTS5 search index)
  articles/2026/07/
    a3f8c2d1...json            ← one file per enriched article
  digests/
    2026-07-13.md              ← human-readable daily briefing
```

The Markdown digest is the "dashboard-down" fallback: a complete, readable artifact even if the frontend is unavailable.

---

## Anti-goals

- Not a web crawler: RSS feeds only, never arbitrary crawling
- Not a general social-media aggregator: HN, Lemmy and Mastodon exist solely to show how much discussion a story drew. Reddit is the one exception, ingested as RSS content like any news source (see [Reddit (RSS, not social API)](#reddit-rss-not-social-api))
- Not a multi-user SaaS
- Not real-time. Daily is the product.

---

## Roadmap

**Shipped (v2 so far):** enrichment reliability fixes (truncate-not-reject validators, feedback retry, 16k context); conditional GET for feeds; the pipeline split into per-stage modules and the store into per-area mixins; the frontend's biggest components split into focused components and hooks; ruff, mypy, eslint and a full-pipeline snapshot test in CI; Twitter/X, YouTube, Bluesky and the comment-based perception layer removed; a model comparison and a newer llama.cpp build evaluated against the golden set.

**Planned:**
- **Hybrid execution:** a GitHub Actions deploy so the site builds in the cloud and the PC only pushes data, with catch-up after missed runs
- **Reception signal:** replacing the removed comment layer with signals from votes, market and prediction-market reaction, and cross-outlet framing
- **Smart Money:** insider filings, congressional trade disclosures and 13F positions in their own tab and as a daily-briefing snippet

**Later:** local RAG chat over the archive ("what happened with X this month?"); source reliability indicators (per-source tier distribution); audio briefing and a weekly reflection panel; light theme toggle; LLM-as-judge eval for summary faithfulness.

---

## Tests

```bash
pytest tests/ -m "not slow"     # what CI runs (95 tests), no live LLM server required
make test                       # everything except `live` tests (the `slow` ones need llama-server)
pytest tests/ -m live           # integration tests against a running llama-server
python scripts/validate_golden.py tests/golden/   # golden-set schema check
```

The full-pipeline test (`tests/test_pipeline_e2e.py`) runs every stage against a faked network and LLM and compares the result to `tests/fixtures/pipeline_snapshot.json`. After an intentional behaviour change, regenerate the snapshot with `UPDATE_SNAPSHOT=1 pytest tests/test_pipeline_e2e.py`.

---

## License

MIT
