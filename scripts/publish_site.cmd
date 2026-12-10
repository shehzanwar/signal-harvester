@echo off
REM Re-export the public demo's data from the CURRENT database and push it,
REM without re-running the pipeline (fetch/extract/enrich). Use this after a
REM config or export change. A frontend-only change needs no script: merging it
REM to main rebuilds the site (.github/workflows/deploy.yml).
REM
REM For a full cycle (pipeline + publish), use publish.cmd instead.
REM
REM Usage:
REM   scripts\publish_site.cmd                         (uses default profile)
REM   scripts\publish_site.cmd configs\profiles\foo.yaml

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

ECHO.
ECHO [1/2] Exporting data to output\site-data...
python -m harvester --profile "%PROFILE%" export --out output\site-data
IF ERRORLEVEL 1 (
    ECHO Export failed. Aborting publish.
    EXIT /B 1
)

ECHO.
ECHO [2/2] Pushing data to the data-briefing branch...
python -m harvester --profile "%PROFILE%" publish-data --dir output\site-data
IF ERRORLEVEL 1 (
    ECHO Publish failed. Check your remote is configured.
    EXIT /B 1
)

ECHO.
ECHO Site published.
DEACTIVATE
