# Signal Harvester

**A self-hosted news pipeline that turns 50 RSS feeds into one short morning edition. A language model on my own GPU reads, ranks and summarizes every story.**

[**Live demo**](https://shehzanwar.github.io/signal-harvester/) · [Setup](docs/setup.md) · [Operations](docs/operations.md) · [Private site](docs/private-site.md)

[![CI](https://github.com/shehzanwar/signal-harvester/actions/workflows/ci.yml/badge.svg)](https://github.com/shehzanwar/signal-harvester/actions/workflows/ci.yml)

<table>
<tr>
<td width="33%" valign="top"><img src="docs/images/today.png" alt="Today screen with four Critical stories"><br><b>A short front page</b><br>What matters first, ranked by how many outlets covered it.</td>
<td width="33%" valign="top"><img src="docs/images/briefing.png" alt="Five-minute briefing screen"><br><b>A 5-minute briefing</b><br>Unread Critical and Notable stories, then you are done.</td>
<td width="33%" valign="top"><img src="docs/images/story.png" alt="Story page with a summary and other outlets"><br><b>One story, every outlet</b><br>Reports of the same event become one page, with who had it first.</td>
</tr>
<tr>
<td width="33%" valign="top"><img src="docs/images/teams.png" alt="Your teams with a final score and a fixture"><br><b>Your teams, with scores</b><br>Results, fixtures and news for the teams you follow. <i>Private site</i></td>
<td width="33%" valign="top"><img src="docs/images/trades.png" alt="Reported trades on a story page"><br><b>Who traded the company</b><br>Disclosed trades beside the news, with both dates. <i>Private site</i></td>
<td width="33%" valign="top"><img src="docs/images/markets.png" alt="Markets screen with the top traders"><br><b>Markets without the noise</b><br>The largest traders, not every filing. <i>Private site</i></td>
</tr>
</table>

<sub>Screenshots use made-up stories, teams, people and trades. The <a href="https://shehzanwar.github.io/signal-harvester/">live demo</a> shows the real edition.</sub>

---

## What it does

Every morning at 6:00 it reads the feeds, sorts each new story by how much it matters, groups reports of the same event, and publishes an edition with an end to it. A typical day is 230 to 350 new stories and takes about half an hour on a 12 GB consumer GPU.

| Tier | Shown as | Meaning |
|---|---|---|
| T1 | Critical | Changes something now: a government falls, a law passes, a major market move |
| T2 | Notable | Important, but nothing has to happen today |
| T3 | Background | Context, opinion, routine updates |
| Noise | Hidden | Filtered out of the edition |

When the model is unsure it is told to choose the lower tier, because small models tend to call everything critical.

**Highlights**

- **Local AI.** Summaries, tiers, tags and tone come from Qwen3-8B running in llama.cpp. No hosted model and no per-token cost.
- **Checked output.** Every model answer is validated against a schema, retried once with the error explained, and set aside if it is still wrong.
- **Built to run unattended.** A dead feed, a bad article or a source that is down never stops the run.
- **Phone first.** An installable web app with offline editions, swipes and full keyboard control on a computer.
- **One engine, any subject.** Pick topic packs, or write all your subject knowledge in one YAML file.

---

## The app

The app is one React codebase with three builds: a public demo, a private site behind a login, and a local dashboard.

**Today** is short on purpose:

1. **Must know:** five stories, up to four Critical and the best Notable, ranked by how many outlets covered them.
2. **Your teams:** news about followed teams, players and competitions.
3. **For you:** ten stories matching your interests, at most three from any one.
4. **You're caught up.**

Around it are section tabs, a 5-minute briefing, search, trends, On This Day, and a list of important stories only one outlet has reported. Each story page shows the summary, who else covered it, a free link when the original is paywalled, and why it ranked where it did. A bar at the bottom opens the next story in the list, stories mark themselves read, and the text size is adjustable.

**The private site adds:**

- **Reading and feedback:** the text of free articles, library links for paywalled ones, saved stories, follows, mutes and tier corrections.
- **Followed stories:** one line a day on a subject, kept after the original articles are deleted.
- **Scores and fixtures:** football, NBA, NFL and Formula 1 for followed teams, with live scores while a team plays.
- **Markets:** reported stock trades by members of Congress, the executive branch and company insiders, plus quarterly changes at ten large funds. Every trade links to its filing, and a story about a traded company shows the trades. Information only, not investment advice.

---

## How it works

```mermaid
flowchart TD
    F[RSS feeds] --> A[Fetch and extract text]
    A --> B["Enrich with a local model<br/>tier, summary, tags, names, tone"]
    B --> C[Group reports of the same event]
    C --> D["Add discussion counts<br/>Hacker News, Lemmy, Mastodon"]
    D --> E[(SQLite)]
    E --> L["Local dashboard<br/>FastAPI"]
    E --> P["Public demo<br/>GitHub Pages"]
    E --> S["Private site<br/>Cloudflare, behind a login"]
    E --> M["Markdown digest and<br/>optional Discord briefing"]
    X["Scores, trade filings,<br/>fund holdings"] --> S
    S -->|follows, saves, feedback| E
```

| Layer | Choice | Why |
|---|---|---|
| Ingestion | `feedparser`, `httpx` | Conditional requests, so unchanged feeds cost almost nothing |
| Extraction | `trafilatura` | Reliable article text without a browser |
| Model | llama.cpp (`llama-server`), Qwen3-8B Q5_K_M | About 83 tokens a second on an RTX 5070, through an OpenAI-compatible API |
| Validation | Pydantic v2 | One tool for the config and the model's output |
| Grouping | IDF-weighted title and tag similarity | Fast, explainable, and needs no second model |
| Storage | SQLite (WAL, FTS5) | One file, no server, full-text search |
| API | FastAPI | Local dashboard and JSON |
| Frontend | React 18, TypeScript, Vite | One codebase, three builds |
| Private site | Cloudflare Pages, Functions, D1, Access | Works on a phone with the PC off |
| Scheduling | Windows Task Scheduler | Survives reboots and catches up on missed runs |

Each pipeline stage is its own module in `harvester/stages/`, and `harvester/pipeline.py` only connects them. Storage is split by area in `harvester/store/`.

---

## Privacy

- **Article text** is read and summarized on the PC. It is never sent to a hosted model.
- **The public demo** gets headlines, summaries and links. The export names every field it may publish, and a deploy fails if article text or personal fields appear. Reads, saves and learned interests stay in the visitor's browser, with no analytics.
- **The private site** goes straight from the PC to Cloudflare, never through GitHub, and nothing is uploaded unless the login check passes. Follows, saves and feedback pass through its own database back to the PC.
- **Outbound requests** go to the feeds and articles, the public discussion sites above, Wikipedia for On This Day, and any optional source or notification you turn on.

---

## Quickstart

**New here? Follow the [setup guide](docs/setup.md).** It starts with "Will it work for me?": it is tested on Windows 11 with a 12 GB NVIDIA card, and everything else is untested.

In short, in a Windows Command Prompt, with Python 3.12+, Node.js 22 and [llama.cpp](docs/llamacpp-backend.md) installed:

```bat
rem 1. In its own window, start the model server and leave it open
llama-server -m C:\llama.cpp\Qwen3-8B-Q5_K_M.gguf -c 16384 -np 1 -ngl 999 --host 127.0.0.1 --port 11435 --flash-attn on

rem 2. Install
git clone https://github.com/shehzanwar/signal-harvester.git
cd signal-harvester
python -m venv .venv
.venv\Scripts\activate
pip install -e .
cd frontend && npm ci && npm run build && cd ..

rem 3. Pick your topics, check, and make a first edition
copy configs\my-settings.example.yaml configs\my-settings.yaml
notepad configs\my-settings.yaml
python -m harvester doctor
python -m harvester run --first
python -m harvester serve
```

Then open <http://127.0.0.1:8001>.

Notifications, scores, Markets and the private site are optional extras for advanced users, explained in [docs/private-site.md](docs/private-site.md) and [docs/operations.md](docs/operations.md).

---

## Make it yours

**Topic packs** are the easy way: World, US politics, Tech and AI, Finance, Football (soccer), US sports, Formula 1, Film and TV, and Games. List the ones you want in `configs/my-settings.yaml`, with any extra feeds, follows and mutes. Each pack is a short file in [configs/packs/](configs/packs/), and adding one needs no code. The feeds belong to their publishers and have their own terms.

**Profiles** are the advanced way, when you want to write your own level rules and interests. A profile sets everything in one YAML file, used with `--profile`.

| Profile | Feeds | Covers |
|---|---|---|
| `daily-briefing` | 50 | The author's own edition. Used when there is no `my-settings.yaml` |
| `personal-finance` | 12 | Tax, interest rates, retirement and credit card changes |
| `ai-research` | 12 | Papers, model releases and policy |
| `soccer-intel` | 9 | Transfers, injuries and tactics |

```yaml
profile: personal-finance
feeds:
  - name: Federal Reserve Press
    url: https://www.federalreserve.gov/feeds/press_all.xml
    trust: high
    category: policy
tiers:
  T1: "Tax law enacted; Fed rate decision affecting mortgages or savings"
  T2: "Proposed legislation; mortgage rate move above 0.5% in a week"
  T3: "Product reviews, general advice, routine bank earnings"
```

Guide: [docs/adding-a-domain.md](docs/adding-a-domain.md)

---

## Quality checks

- **Golden set:** 50 hand-labeled articles score any change of model or prompt with `python -m harvester eval`. Results are read tier by tier. One larger model scored slightly higher overall but demoted every Critical story in a real day's sample, so it was not adopted.
- **Provenance:** every summary records its model and prompt version, and a prompt edited without a version change is flagged.
- **Tests:** more than 700 Python tests, plus frontend and Cloudflare tests. One runs the whole pipeline against a fake network and model and compares the result with a saved snapshot.
- **CI:** tests, `ruff`, `mypy`, `eslint`, type checks and a secret scan run on code changes. A separate workflow checks the golden set's format when prompts or profiles change.

```bash
pytest tests/ -m "not slow"        # no model server needed
cd frontend && npm test
```

---

## Commands

| Command | What it does |
|---|---|
| `run` | Run the pipeline (`--first`: a quick first edition) |
| `doctor` | Check the setup and say how to fix problems |
| `serve` | Start the local dashboard |
| `validate-config` | Check a profile |
| `eval` | Score the current model and prompt on the golden set |
| `backfill` | Redo summaries for a date range or for failed stories |
| `weekly-digest` | Write a week in review |
| `obsidian` | Export stories to an Obsidian vault |
| `export`, `publish-data` | Build and push the public demo's data |
| `private-deploy`, `private-check` | Upload the private site, and check its login |

Run `python -m harvester --help` for the rest.

---

## Limits

- One reader, one PC. It is not a hosted or multi-user service.
- It is a daily edition. Only scores update during the day.
- News comes from feeds you choose. It does not crawl the web.
- Summaries and tiers come from a small model and can be wrong, so every story links to its source.

## Next

Longer briefings with claims checked against their sources, fewer false Criticals, better For you picks, and a view of how different outlets framed the same story.

Later: feeds in other languages with English summaries, then grouping the same event across languages, then a choice of output language ([#12](https://github.com/shehzanwar/signal-harvester/issues/12)).

## License

MIT
