# Operations

How the daily run works, what happens when something fails, and how each site is updated. For a first install, see [setup.md](setup.md).

## The daily run

`scripts\publish.cmd` runs once a day from Windows Task Scheduler:

1. **Update the code.** `update-code` pulls the latest `main`, only as a fast-forward and only from a clean checkout of `main`. Otherwise it logs a warning and the run uses the code it has. It never installs packages. Then `run-alert started` cancels today's "not started" alert ([Missed-run alert](#missed-run-alert)).
2. **Collect feedback** from the private site (`pull-taps`).
3. **Start the model server** if it isn't answering ([ensure_llamaserver.ps1](../scripts/ensure_llamaserver.ps1)), waiting up to 2 minutes for the model to load.
4. **Run the pipeline,** then stop the server if step 3 started it, which frees the GPU. A server you started by hand is left alone.
5. **Publish the demo's data** to the `data-briefing` branch.
6. **Upload the private site,** if it is set up. If that worked, `run-alert finished` cancels today's alerts and sets the next ones.
7. **Back up** the database and private files to Google Drive, if set up ([backup.md](backup.md)).

If today's run already finished, steps 3 and 4 are skipped. `HARVESTER_FORCE=1` overrides that.

### Schedule it

In a Command Prompt, from the project folder:

```cmd
schtasks /Create /TN "SignalHarvester\DailyBriefing" ^
  /TR "cmd.exe /c \"%CD%\scripts\publish.cmd\"" ^
  /SC DAILY /ST 06:00 /RU %USERNAME% /F
```

Keep the `cmd.exe /c "..."` wrapper: `schtasks` silently splits a bare path that contains a space. To run a missed job when the PC next wakes, turn on `StartWhenAvailable` in the task's settings, or import a task XML (UTF-16).

```cmd
schtasks /Query /TN "SignalHarvester\DailyBriefing" /V /FO LIST
schtasks /Run /TN "SignalHarvester\DailyBriefing"
```

Each run writes its own files in `logs\`, such as `pipeline-run-<time>.log` and `private-site-<time>.log`.

## When something fails

| Problem | What happens |
|---|---|
| A feed is down or malformed | It is skipped. Three failed runs in a row send one alert per outage |
| A feed goes quiet | A warning after 48 hours without a story |
| The model server is unreachable | Enrichment is skipped and stories stay untouched, so no retries are wasted |
| The model's answer is invalid | One retry with the error added to the prompt, then the story is marked `failed_llm` |
| The model returns too many tags or names | The list is shortened instead of rejected |
| The prompt nears the context limit | A warning at 90% of `num_ctx` |
| A score or trade source is down | The rest of the private site still uploads |
| The run is repeated | Stories already stored are not duplicated or summarized again |
| The PC is off, asleep or signed out, or the run stops partway | The [missed-run alert](#missed-run-alert) arrives, if it is set up |
| ntfy can't be reached when the run sets or cancels that alert | The run carries on. An alert already held stays, so you may get a false alarm |

**Redo failed stories:** `python -m harvester backfill --status failed_llm`. Only stories whose text is still stored can be redone, 7 days by default. The old summary stays until the new one is saved.

**Prompt changes:** each run stores a hash of the prompt file. `python -m harvester prompt-stats` flags a prompt edited without a new `PROMPT_VERSION`.

**Unchanged feeds:** feeds are asked only for changes (`ETag`, `Last-Modified`) and read in full at least once a week. A new feed's entries from more than three days before it was added are skipped.

## Notifications

Both are optional and set in `.env`.

- **`NTFY_TOPIC`** ([ntfy](https://ntfy.sh)): alerts for an unreachable or restarted model server, a run where at least 5 stories and over 20% fail, a dead feed, and private-site problems.
- **`DISCORD_BRIEFING_WEBHOOK_URL`**: a short written briefing after each run with new stories, and a separate alert for a new Critical story with a social score above 500.

`python -m harvester run` reads `.env`, so a test run posts to the real channels. Set both to empty for that run to prevent it.

### Missed-run alert

The alerts above are sent by the PC, so a PC that is off says nothing. This one is written in advance: ntfy holds it and sends it at its time unless a run cancels it. It needs `NTFY_TOPIC` and a time in `.env` (this PC's time, `HH:MM`). It is off until you set one.

| Setting | Alert | When it arrives |
|---|---|---|
| `SH_RUN_ALERT_AT`, for example `07:15` | "The morning run hasn't finished" | No run finished, or the private site didn't upload |
| `SH_START_ALERT_AT`, for example `06:12` | "The morning run hasn't started", urgent. Its text names a 6:29 pilot deadline | `publish.cmd` didn't start |

After a good run, alerts are held for the next two mornings. After two missed mornings no more are held until a run finishes. A run more than three hours before an alert's time, say just after midnight, leaves that morning's alert held. A late run doesn't clear an alert that was already sent.

Only `scripts\publish.cmd` uses it. By hand:

| Command | What it does |
|---|---|
| `python -m harvester run-alert test` | Sends a message that arrives in 2 minutes |
| `python -m harvester run-alert finished` | Holds the next alerts now, if a run finished today. It starts no news run |
| `python -m harvester run-alert off` | Cancels everything held, for a holiday or a day off. The next good run holds alerts again |

**Turning it off:** empty the setting, then run `run-alert off`, or an alert already held may still arrive. If you keep the other alert, run `run-alert finished` to hold it again.

**What it won't catch:** ntfy being down, the phone being offline or silenced, or a run that finishes with poor results. Let the ntfy app's urgent alerts through Do Not Disturb. Its log files are `logs\run-alert-started-<time>.log` and `run-alert-finished-<time>.log`.

## What is kept

| Data | Default |
|---|---|
| Critical stories | Always |
| Notable stories | 90 days |
| Background stories | 21 days |
| Noise | 3 days |
| Article text and raw model output | 7 days |

Change these under `retention:` in the profile. Saved stories are not deleted.

```
output/daily-briefing/
  daily-briefing.db        SQLite database and search index
  digests/2026-12-22.md    Readable daily digest, useful if the app is down
  articles/                One JSON file per story, only if `formats` includes json
```

## The three sites

| | Local dashboard | Public demo | Private site |
|---|---|---|---|
| Where | `localhost:8001` | GitHub Pages | Cloudflare Pages behind a login |
| Build | `npm run build` | `npm run build:static`, in CI | `npm run build:private`, by `private-deploy` |
| Output folder | `frontend/dist` | `frontend/dist-static` | `frontend/dist-private` |
| Data | FastAPI, live | JSON on the `data-briefing` branch | JSON uploaded from the PC |

Don't build a static target into `frontend/dist`: the local dashboard would look for JSON files that don't exist there.

**To update the demo**
- Frontend change: merge it to `main`. [deploy.yml](../.github/workflows/deploy.yml) rebuilds the site.
- New data without a pipeline run: `scripts\publish_site.cmd`.

The data branch always holds a single force-pushed commit, so `main` gets no data commits.

**To update the private site:** `python -m harvester private-deploy`. Setup, scores and Markets are in [private-site.md](private-site.md).

**Docker:** `docker compose up -d api` serves the dashboard. `frontend/dist` is mounted, so a frontend build shows at once. The Python code is copied into the image, so changes to `harvester/` need a rebuild. Without one, the container keeps serving the old code and shows no error:

```bash
docker compose build api && docker compose up -d api
```

## Changing the model or prompt

1. Score it: `python -m harvester eval --golden-set tests/golden`.
2. Compare each tier, not only the total. The golden set is mostly Background, so a model can score well while missing Critical stories.
3. Try it on a real day: `python scripts/bench_model.py <label> <port> 3 60`.
4. Raise `PROMPT_VERSION` if the prompt changed.

After an intended change in pipeline behavior, refresh the snapshot by running `pytest tests/test_pipeline_e2e.py` with `UPDATE_SNAPSHOT=1` set.

## Known limits

- **Reddit:** its `.rss` addresses have returned 404 since November 2026, so the main profile no longer uses them.
- **GPU sharing:** loading the model takes GPU memory from a game running at the same time.
