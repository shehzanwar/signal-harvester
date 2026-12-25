# Nightly backup

After each morning's upload, `scripts\publish.cmd` runs `python -m harvester backup`. It writes one dated zip, `ShehzNews-backup-YYYY-MM-DD.zip`, to a folder in Google Drive through the Drive desktop app.

## Set it up

1. Install Google Drive for desktop and sign in.
2. Make a folder for the zips in **My Drive**. Keep it private: never share it or make a link.
3. Add its full path to `.env`:

```
SH_BACKUP_DIR=X:\My Drive\ShehzNews-backup
```

4. Make a first copy and look at it:

```powershell
.venv\Scripts\python -m harvester backup
```

```powershell
.venv\Scripts\python -m harvester backup --check
```

The command never creates the folder. If the drive letter changes or Drive isn't running, you get one alert and nothing is written anywhere else. Fix the path or start Drive; the next good copy resets the alert.

`Copied to Drive` means the file is in the Drive folder on this PC. It does not mean Google has finished uploading it. Check the Drive app's activity, or drive.google.com, if that matters.

## What is in the zip

| In it | |
|---|---|
| `output/daily-briefing/daily-briefing.db` | stories, summaries, taps, saves, runs |
| `output/history/daily.db` | daily totals, once that file exists |
| `output/related/archive.db` | older stories for previous coverage, and Background stories about your follows, both kept a year, including ones the story database has deleted |
| `configs/library.local.yaml`, `docs/prd/`, `docs/research/`, `PRODUCT.md`, `DESIGN.md` | private, not in git |
| `output/{house_trades,senate_trades,open_cabinet,insiders,funds}/state.json` | trades and funds already read |
| `output/eval/` | labels and results (`.json`, `.jsonl`, `.md`, `.txt`, `.html`) |
| `env-keys.txt` | the names of the `.env` settings, without values |
| `manifest.json` | when it was made, the story count, the files |

Not in it: `.env`, article text folders, site builds, logs, the week's vectors (`output/related/vectors.db`) and code (code is on GitHub). A file that holds the value of a key, token, topic or webhook from `.env` is left out, and you get an alert that names it.

The zip is **not encrypted**. Anyone who gets into the Google account can read it.

## Which copies are kept

The last 7 days, then one a week for 4 weeks, then one a month for 6 months: at most 17. Old copies are removed only after the new one has passed its checks.

If the story count falls more than 20% below the last backup, **nothing is removed** and you get an alert. That stays so, morning after morning, until the count recovers. If you know the lower count is right, run once:

```powershell
.venv\Scripts\python -m harvester backup --accept
```

While copies are being held, a second run on one day adds `-2` to the name instead of writing over the first.

## Restore

Restoring is always done by hand. Do it outside 05:30 to 07:00, so the daily run isn't using the database.

1. **Choose a copy.** `python -m harvester backup --check` names the newest good one. After data loss, pick one from before it happened, not just the newest. Deleted files stay in Google Drive's trash for 30 days.
2. **Unzip into an empty folder,** never straight over the project:

```powershell
Expand-Archive "X:\My Drive\ShehzNews-backup\ShehzNews-backup-2026-12-23.zip" -DestinationPath "$env:TEMP\restore"
```

3. **Check the database:**

```powershell
.venv\Scripts\python -c "import sqlite3,sys; d=sqlite3.connect(sys.argv[1]); print(d.execute('pragma integrity_check').fetchone()[0], d.execute('select count(*) from articles').fetchone()[0])" "$env:TEMP\restore\output\daily-briefing\daily-briefing.db"
```

It should print `ok` and the story count.

4. **Stop anything using the database:** the local dashboard (`serve`) and any run.
5. **Move the current files aside** instead of deleting them. In `output\daily-briefing\`, rename `daily-briefing.db`, and `daily-briefing.db-wal` and `daily-briefing.db-shm` if they are there. An old `-wal` file left beside a restored database can damage it.
6. **Copy the files you need** from the restore folder to the same paths in the project. For a new PC, clone the repository, install it ([setup.md](setup.md)), then copy everything except `env-keys.txt` and `manifest.json`.
7. **Recreate `.env`** from `.env.example`. `env-keys.txt` lists the names you had; get new values from each service.
8. **Check** with `python -m harvester validate-config`, then open the dashboard.
