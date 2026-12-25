@echo off
REM End-to-end publish: run pipeline -> export data -> push it to data-briefing
REM The site itself is built and deployed by .github/workflows/deploy.yml.
REM
REM Prerequisites:
REM   1. git init && git remote add origin <your-github-url>
REM   2. GitHub Pages set to deploy from GitHub Actions
REM
REM Usage:
REM   scripts\publish.cmd                         (uses default profile)
REM   scripts\publish.cmd configs\profiles\foo.yaml

SET PROJECT_DIR=%~dp0..
SET VENV=%PROJECT_DIR%\.venv
SET PROFILE=%~1
IF "%PROFILE%"=="" SET PROFILE=configs\profiles\daily-briefing.yaml

CD /D "%PROJECT_DIR%"

IF NOT EXIST "%VENV%\Scripts\activate.bat" (
    ECHO ERROR: Virtual environment not found. Run: python -m venv .venv ^&^& .venv\Scripts\pip install -e .[dev]
    EXIT /B 1
)

CALL "%VENV%\Scripts\activate.bat"

REM Root cause, found by actually isolating it rather than guessing further
REM (two earlier attempts here — a timestamped file inside logs\, then
REM %TEMP% instead — both still failed intermittently, which ruled out
REM "something external watches the logs\ folder"): the health-check step
REM and the pipeline step were both appending to the SAME log file back to
REM back. PowerShell's file handle on that shared file isn't always fully
REM released by the time cmd.exe opens it again a moment later for the
REM very next command's `>>` redirect — a plain race condition between two
REM processes, not an external lock at all. Proven by direct isolation:
REM the exact pipeline command run standalone (no preceding writer to the
REM same file) succeeded every time; only the back-to-back sequence into
REM one shared file failed. Fix: give each step its OWN log file, so
REM there's never a shared handle to race on. Still timestamped (not a
REM fixed name) and still retried below as cheap, harmless defense in
REM depth — but the separate-files change is what actually fixes this.
SET LOGSTAMP=
FOR /F "usebackq delims=" %%T IN (`powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss"`) DO SET LOGSTAMP=%%T
IF "%LOGSTAMP%"=="" SET LOGSTAMP=unknown-%RANDOM%
SET HEALTHTEMPLOG=%TEMP%\signalharvester-healthcheck-%LOGSTAMP%.log
SET PIPETEMPLOG=%TEMP%\signalharvester-pipeline-%LOGSTAMP%.log
SET HEALTHLOGFILE=logs\healthcheck-%LOGSTAMP%.log
SET LOGFILE=logs\pipeline-run-%LOGSTAMP%.log

REM Bring this checkout up to the latest merged main before anything else, so a
REM merged PR goes live on the next run without a manual `git pull`. Only a
REM fast-forward pull, only on main with no uncommitted changes; otherwise it logs a
REM warning and the run carries on with the current code. It never resets, stashes or
REM installs anything. Exit code 10 means this very file changed: cmd.exe reads batch
REM files as it runs, so start the new copy and stop this one (the guard stops a loop).
REM The CALL and the EXIT are one line on purpose, so cmd never reads the old file again.
IF NOT EXIST "logs" MKDIR "logs" >NUL 2>&1
python -m harvester update-code >> "logs\update-%LOGSTAMP%.log" 2>&1
IF ERRORLEVEL 10 IF NOT "%SH_RELAUNCHED%"=="1" (SET SH_RELAUNCHED=1& CALL "%~f0" %*& EXIT /B)

REM The missed-run alert (docs\operations.md): the run has started, so cancel today's
REM "not started" alert. It gives up after 5 seconds and never stops the run.
python -m harvester --profile "%PROFILE%" run-alert started >> "logs\run-alert-started-%LOGSTAMP%.log" 2>&1

REM Feedback and follow taps from the private site. A failure here is harmless:
REM the taps wait on the site for the next run.
python -m harvester --profile "%PROFILE%" pull-taps >> "logs\taps-%LOGSTAMP%.log" 2>&1

REM Skip the (45-60 min, GPU-heavy) health check + pipeline when today's run
REM already completed, e.g. the 06:00 task ran and someone then double-clicks
REM this script, or a catch-up start (StartWhenAvailable) overlaps a manual run.
REM `briefing-exists` exits 0 only if a productive run finished today (local
REM date); any other outcome -- including an error -- falls through and runs.
REM Export and push below still run, so a day where the pipeline succeeded but
REM the push failed can be recovered by simply re-running this script.
REM Set HARVESTER_FORCE=1 to run the pipeline regardless.
SET SKIP_PIPELINE=0
IF NOT "%HARVESTER_FORCE%"=="1" (
    python -m harvester --profile "%PROFILE%" briefing-exists >NUL 2>&1
    IF NOT ERRORLEVEL 1 SET SKIP_PIPELINE=1
)
IF "%SKIP_PIPELINE%"=="1" (
    ECHO.
    ECHO Today's briefing already exists -- skipping steps 1-2 ^(health check + pipeline^). Set HARVESTER_FORCE=1 to override.
    GOTO PUBLISH
)

ECHO.
ECHO [1/4] Checking llama-server is up... (log: %HEALTHTEMPLOG%)
REM Replaces the old every-5-minutes watchdog scheduled task (which polled
REM whether the backend was healthy 24/7, whether or not a run was about
REM to happen) with a single check right before the one time per day it
REM actually matters. Same script, same restart-if-down logic — just
REM invoked here instead of on its own recurring trigger. If llama-server
REM was down and needs a fresh model load, this blocks until it's back
REM (or gives up) so the pipeline run right after doesn't start against a
REM backend still warming up.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_DIR%\scripts\ensure_llamaserver.ps1" >> "%HEALTHTEMPLOG%" 2>&1

ECHO.
ECHO [2/4] Running pipeline...
REM Task Scheduler's "Start a Program" action does not capture stdout/stderr
REM on its own -- without this redirect, a scheduled run's pipeline output
REM (including stage-by-stage social/comments logging) is discarded entirely
REM and unrecoverable after the fact. See %PIPETEMPLOG%.
REM
REM Retried up to 3x with a short pause -- cheap defense in depth in case
REM of a genuine transient issue. A failed `>>` redirect setup doesn't run
REM the command AND doesn't set a nonzero ERRORLEVEL, so this class of
REM failure needs its own detection (log file missing/empty), not just
REM `IF ERRORLEVEL 1` -- that check alone let this run silently for 3 days
REM straight the first time this was investigated. `ping -n` is used for
REM the delay, not TIMEOUT -- Git for Windows' own `timeout` (GNU
REM coreutils, incompatible /T flag) can shadow cmd's built-in on PATH
REM depending on how this script is invoked.
SET PIPELINE_ATTEMPT=0
:RETRY_PIPELINE
SET /A PIPELINE_ATTEMPT+=1
REM The private staged plan stays dormant until explicitly promoted to the active filename.
IF EXIST "%LOCALAPPDATA%\SignalHarvester\T1Audit\Plan\pilot-active.json" (
    python -m harvester --profile "%PROFILE%" run --audit-plan "%LOCALAPPDATA%\SignalHarvester\T1Audit\Plan\pilot-active.json" >> "%PIPETEMPLOG%" 2>&1
) ELSE (
    python -m harvester --profile "%PROFILE%" run >> "%PIPETEMPLOG%" 2>&1
)
REM Save the exit code NOW: every SET and IF below would otherwise clear it (SET
REM resets ERRORLEVEL to 0), which made the old `IF ERRORLEVEL 1` check dead code.
SET PIPELINE_RC=%ERRORLEVEL%
SET PIPELINE_OK=1
IF NOT EXIST "%PIPETEMPLOG%" SET PIPELINE_OK=0
IF "%PIPELINE_OK%"=="1" FOR %%S IN ("%PIPETEMPLOG%") DO IF %%~zS EQU 0 SET PIPELINE_OK=0
IF "%PIPELINE_OK%"=="0" (
    IF %PIPELINE_ATTEMPT% LSS 3 (
        ECHO Pipeline did not run ^(attempt %PIPELINE_ATTEMPT%/3, log missing or empty^) -- retrying in 20s...
        ping -n 21 127.0.0.1 >NUL
        GOTO RETRY_PIPELINE
    )
    ECHO Pipeline did not run after 3 attempts -- %PIPETEMPLOG% was never created or stayed empty. Aborting publish.
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_DIR%\scripts\stop_llamaserver.ps1" >NUL 2>&1
    EXIT /B 1
)
REM The pipeline is done with the GPU: unload llama-server (only if the health
REM check above started it) so the model does not sit in VRAM all day.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_DIR%\scripts\stop_llamaserver.ps1" >NUL 2>&1
IF NOT "%PIPELINE_RC%"=="0" (
    ECHO Pipeline failed with exit code %PIPELINE_RC%. Aborting publish. Log: %PIPETEMPLOG%
    IF NOT EXIST "logs" MKDIR "logs" >NUL 2>&1
    COPY /Y "%PIPETEMPLOG%" "%LOGFILE%" >NUL 2>&1
    EXIT /B 1
)

REM Archive both logs into the repo's logs\ folder, best-effort -- a
REM failure here means the run still succeeded, just isn't archived.
IF NOT EXIST "logs" MKDIR "logs" >NUL 2>&1
COPY /Y "%HEALTHTEMPLOG%" "%HEALTHLOGFILE%" >NUL 2>&1
COPY /Y "%PIPETEMPLOG%" "%LOGFILE%" >NUL 2>&1

:PUBLISH
ECHO.
ECHO [3/4] Exporting data to output\site-data...
python -m harvester --profile "%PROFILE%" export --out output\site-data
IF ERRORLEVEL 1 (
    ECHO Export failed. Aborting publish.
    EXIT /B 1
)

ECHO.
ECHO [4/4] Pushing data to the data-briefing branch...
REM One force-pushed commit on its own branch: nothing is committed to main.
REM The push is retried once if it fails.
python -m harvester --profile "%PROFILE%" publish-data --dir output\site-data
SET PUBLISH_RC=%ERRORLEVEL%

REM The private site goes from this PC straight to Cloudflare, after the GitHub
REM push and whether or not that push worked. Failures send an ntfy alert and do
REM not fail the run. Does nothing until Cloudflare is set up in .env.
ECHO.
ECHO Uploading the private site... (log: logs\private-site-%LOGSTAMP%.log)
python -m harvester --profile "%PROFILE%" private-deploy >> "logs\private-site-%LOGSTAMP%.log" 2>&1
REM Save it now, as above. A crash gives a negative code, which IF ERRORLEVEL 1 misses.
SET DEPLOY_RC=%ERRORLEVEL%
IF NOT "%DEPLOY_RC%"=="0" ECHO Private site upload failed. See the log.
REM Only a good upload stands today's alerts down and holds the next ones (30 seconds at most).
IF "%DEPLOY_RC%"=="0" python -m harvester --profile "%PROFILE%" run-alert finished >> "logs\run-alert-finished-%LOGSTAMP%.log" 2>&1
REM The private briefing for your AI assistant reads what the upload above just made.
REM It does nothing unless agent_briefing is on in the profile.
python -m harvester --profile "%PROFILE%" agent-briefing >> "logs\agent-briefing-%LOGSTAMP%.log" 2>&1 || ECHO Agent briefing failed. See the log.
python -m harvester --profile "%PROFILE%" backup >> "logs\backup-%LOGSTAMP%.log" 2>&1 || ECHO Backup failed. See the log.

IF NOT "%PUBLISH_RC%"=="0" (
    ECHO Publish failed. Check your remote is configured.
    EXIT /B 1
)

ECHO.
ECHO Publish complete.
DEACTIVATE
