# Reception R1: the hourly headline collector

Reads the public feeds of the extra outlets in `configs/reception_outlets.yaml` once an
hour and keeps **headline, link and time only** in its own file,
`output\reception\reception.db` (14 days, then deleted). No article text, no AI, no GPU.
Nothing here enters the briefing, the export or either site.

Every reading is logged in the `readings` table with its result (`ok`, `not_modified`,
`empty`, `blocked`, `http_error`, `timeout`, `network_error`, `parse_error`), so "didn't
cover it" can be told apart from "couldn't check".

An outlet that refuses (403, 429 and the like) is recorded as `blocked` and should be taken
off the list. The collector never logs in, imitates a browser or retries around a block.

## Run it by hand

```powershell
.\.venv\Scripts\python.exe -m harvester.reception collect --ignore-quiet-hours
.\.venv\Scripts\python.exe -m harvester.reception status
```

The collector itself does nothing between 05:30 and 07:00 local, even if started by hand
(`--ignore-quiet-hours` is for manual tests only; the task never uses it).

## Install the hourly task (owner runs this; from the main checkout after the merge)

The task runs at 07:00 and then every hour through 05:00. It has no run at 06:00, so it
cannot touch the daily run. Task Scheduler needs a UTF-16 file, and `schtasks /TR` splits
paths with spaces, so this imports an XML instead:

```powershell
$p = (Get-Location).Path
(Get-Content scripts\reception-task.xml -Raw).Replace('@PROJECT_DIR@', $p) | Set-Content "$env:TEMP\reception-task.xml" -Encoding Unicode
schtasks /Create /TN "SignalHarvester\ReceptionHeadlines" /XML "$env:TEMP\reception-task.xml" /F
```

Check, test once, and remove:

```powershell
schtasks /Query /TN "SignalHarvester\ReceptionHeadlines" /V /FO LIST
schtasks /Run /TN "SignalHarvester\ReceptionHeadlines"
schtasks /Delete /TN "SignalHarvester\ReceptionHeadlines" /F
```

It runs at below-normal priority, hidden, one run at a time, with a 10-minute cap. A run
takes seconds. If the PC is off at a run time, that hour is simply missed (no catch-up),
and the `readings` table shows the gap.

## Measuring "done"

```powershell
.\.venv\Scripts\python.exe -m harvester.reception status
```

Per outlet: successful readings over readings in the last 24 hours, and headlines stored.
