# Rules for coding agents

Signal Harvester is a news pipeline that one person runs on a Windows PC. A scheduled run updates itself from `main` every morning, so a merge goes live the same day. `README.md` explains what it does, and `docs/operations.md` how it runs.

If a task's own instructions differ from this file, follow the task.

## Before you write

- Read the code you will touch, and find every caller with a search.
- For a bug, reproduce it first, ideally with a failing test. Fix the cause in the shared code, not in one caller.
- If the request can mean two things, say which one you chose. If a wrong guess would be costly, ask.

## Make the smallest complete change

- Look for an existing helper first, then the standard library, then an installed package. Ask before adding a package.
- Add only what was asked: no extra options, layers or settings for later.
- Finish the job: update the callers, tests and docs that the change affects.
- Don't tidy code nearby. Mention what you noticed instead.
- New logic needs a test that fails without it.
- Never cut input checks, error handling that prevents data loss, security or accessibility to save lines.
- Comment only what the code can't show.

## Check your work

Use the project's `.venv`. A worktree has none of its own, so use the main checkout's, and check that `harvester.__file__` points at your worktree. A worktree also lacks the private config and data, so results can differ from the main checkout's.

```bash
pytest tests/ -m "not slow" -q --ignore=tests/test_golden.py
ruff check .
mypy harvester
cd frontend && npm run lint && npx tsc -b && npm test
node --test cloudflare/test/functions.test.js
```

- A worktree has no `frontend/node_modules`: run `npm ci` in its `frontend` folder first. It installs its own copy from the lock file, so don't link to the main checkout's.
- `tests/test_golden.py` needs the live model and the GPU. Run it only when asked.
- Run the checks for the parts you changed, then read the output before you say it passes. Report every failure, even one that passes on a second try.
- Say what you did not check.

## Things that reach the real world

- `python -m harvester run` loads `.env` and posts to the real Discord and phone alerts. For a test run, set `DISCORD_BRIEFING_WEBHOOK_URL`, `NTFY_TOPIC`, `SH_BACKUP_DIR` and `SH_BRIEFING_DIR` to empty, and write to a scratch folder.
- `private-deploy`, `publish-data`, `backup` and the scripts in `scripts/` change live sites, backups or the model server. Run them only when asked.
- Ask before anything that uses the GPU.
- The daily run starts at 06:00 and uses the main checkout. From 05:30 to 07:00, don't merge, pull into the main checkout or start heavy work.
- Stop only processes you started.

## Private data

- This repository is public. Never commit keys, `.env`, email addresses, `output/`, or `*.local.yaml` and `my-settings.yaml` files. Never print a secret's value.
- The private site, the morning briefing and the owner's follows must not reach the public demo or the `data-briefing` branch.
- Never send personal details to an outside service, including in a User-Agent.

## Code that has extra rules

- **Prompt:** an edit to the prompt needs a new `PROMPT_VERSION` in `harvester/enrich/prompts.py`.
- **Audit files:** the files in `_CODE_FILES` in `harvester/audit_schedule.py`, the model settings and the prompt are locked while an audit runs. Change them only if the task says so.
- **Trades:** show facts from filings only. No scores, returns or advice, and keep "Information only, not investment advice".

## Git

- Work on a branch. Don't push, open a pull request or merge unless asked.
- Never skip the hooks. In a worktree, put the main checkout's `.venv` on `PATH` so they find Python.
- Don't use `git stash` in a worktree: all worktrees share one stash.

## Writing

Use short sentences and everyday words in the app, docs, commits and reports. Start with the result. Say plainly what failed or is unknown.
