# Operations

How the daily run works, what happens when something fails, and how each site is updated. For a first install, see [setup.md](setup.md).

## The daily run

`scripts\publish.cmd` runs once a day from Windows Task Scheduler:

1. **Update the code.** `update-code` pulls the latest `main`, only as a fast-forward and only from a clean checkout of `main`. Otherwise it logs a warning and the run uses the code it has. It never installs packages.
2. **Cancel today's "not started" alert,** if [missed-run alerts](#missed-run-alerts) are on, then **collect feedback** from the private site (`pull-taps`).
3. **Start the model server** if it isn't answering ([ensure_llamaserver.ps1](../scripts/ensure_llamaserver.ps1)), waiting up to 2 minutes for the model to load.
4. **Run the pipeline,** then stop the server if step 3 started it, which frees the GPU. A server you started by hand is left alone.
5. **Publish the demo's data** to the `data-briefing` branch.
6. **Upload the private site,** if it is set up. If that works, set the missed-run alerts for the next two mornings and cancel today's.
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

**Redo failed stories:** `python -m harvester backfill --status failed_llm`. Only stories whose text is still stored can be redone, 7 days by default. The old summary stays until the new one is saved.

**Prompt changes:** each run stores a hash of the prompt file. `python -m harvester prompt-stats` flags a prompt edited without a new `PROMPT_VERSION`.

**Unchanged feeds:** feeds are asked only for changes (`ETag`, `Last-Modified`) and read in full at least once a week. A new feed's entries from more than three days before it was added are skipped.

## Notifications

Both are optional and set in `.env`.

- **`NTFY_TOPIC`** ([ntfy](https://ntfy.sh)): alerts for an unreachable or restarted model server, a run where at least 5 stories and over 20% fail, a dead feed, and private-site problems.
- **`DISCORD_BRIEFING_WEBHOOK_URL`**: a short written briefing after each run with new stories, and a separate alert for a new Critical story with a social score above 500.

`python -m harvester run` reads `.env`, so a test run posts to the real channels. Set both to empty for that run to prevent it.

### Missed-run alerts

These reach your phone when the morning run doesn't start or doesn't finish, even if the PC is off. Each good run leaves alerts with ntfy for the next two mornings, and the next good run cancels them. Set the times in `.env`, in the PC's own time. Empty means off.

| Setting | Alert |
|---|---|
| `SH_RUN_ALERT_AT=07:15` | No good run by then: the pipeline finished and the private site uploaded |
| `SH_START_ALERT_AT=06:12` | The run had not started by then. Urgent, and only for Dec 28, 2026 to Jan 3, 2027 |

```cmd
python -m harvester run-alert test
python -m harvester run-alert finished
python -m harvester run-alert off
```

- `test` sends one alert that arrives 2 minutes later.
- `finished` sets the next two mornings, if today's run is done. `publish.cmd` does this each day, so run it by hand only to start right away or after changing a time.
- `off` cancels every alert ntfy holds. To stop them for good, empty both settings too.

A few things to know:

- After two missed mornings in a row there are no more alerts until a good run. ntfy holds a message for 3 days at most.
- A late run can cause an alert first. When that run starts or finishes, it asks ntfy to remove the alert from the phone.
- If ntfy can't be reached, the run carries on. `logs\run-alert-started-<time>.log` and `logs\run-alert-finished-<time>.log` say what happened.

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
