# Setup guide

Signal Harvester reads news feeds you choose, and a language model on your own PC ranks and summarizes every story. This guide takes you from nothing to your first edition.

## Will it work for me?

| You need | Details |
|---|---|
| A Windows 11 PC | The only system the whole guide has been tried on |
| An NVIDIA graphics card with 12 GB of memory | The only card size tested. Without a strong card it is far too slow for daily use |
| About 6 GB of downloads for the model | Plus the model server (llama.cpp), Python and Node.js |
| Graphics-card time every day | About 5.5 seconds a new story on an RTX 5070: 100 stories take about 10 minutes. With many topics it can be about half an hour |
| The PC switched on when the news is collected | Nothing runs in the cloud |

While the model is running it holds most of a 12 GB card's memory, so games and video editing will struggle. Close the model server's window to give the memory back.

**Untested, with no promises:** macOS, Linux, AMD and Intel cards, NVIDIA cards with less than 12 GB, and running without a graphics card. An automatic check installs the program on Windows and Linux with a pretend model, so it does not show that a real model works there.

No account, key or payment is needed.

## 1. Install the programs

1. **Python 3.12 or newer** from [python.org](https://www.python.org/downloads/). In the installer, tick **Add python.exe to PATH**.
2. **Node.js 22 or newer** from [nodejs.org](https://nodejs.org/). It builds the dashboard.
3. **Signal Harvester.** On [its GitHub page](https://github.com/shehzanwar/signal-harvester), choose **Code**, then **Download ZIP**, and unpack it to a folder you will keep, for example `C:\signal-harvester`. If you use Git, clone it instead.

Then open the project folder in File Explorer, click the address bar, type `cmd` and press Enter. This opens a **Command Prompt** in that folder. The commands below are for Command Prompt, not PowerShell.

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -e .
cd frontend
npm ci
npm run build
cd ..
```

Each time you open a new window later, run `.venv\Scripts\activate` in it first.

## 2. Get the model and its server

1. **llama.cpp**, the program that runs the model. From its [releases page](https://github.com/ggml-org/llama.cpp/releases), download **both** Windows CUDA zips of the same release: `llama-...-bin-win-cuda-...-x64.zip` and `cudart-llama-bin-win-cuda-...-x64.zip`. Unpack both into one folder, `C:\llama.cpp`. Without the second one the model runs on the processor, very slowly. More help: [llamacpp-backend.md](llamacpp-backend.md).
2. **The model**, Qwen3-8B (about 6 GB). Download `Qwen3-8B-Q5_K_M.gguf` from [Qwen's page on Hugging Face](https://huggingface.co/Qwen/Qwen3-8B-GGUF) into `C:\llama.cpp`.

Start the model server in **a second Command Prompt window** and leave that window open:

```bat
C:\llama.cpp\llama-server.exe -m C:\llama.cpp\Qwen3-8B-Q5_K_M.gguf -c 16384 -np 1 -ngl 999 --host 127.0.0.1 --port 11435 --flash-attn on -ctk q8_0 -ctv q8_0
```

It is ready when it says it is listening. Only your own PC can reach it.

## 3. Choose your news

Back in the first window:

```bat
copy configs\my-settings.example.yaml configs\my-settings.yaml
notepad configs\my-settings.yaml
```

Choose your topic packs, save, and close Notepad. The file explains each setting.

| Pack | What it covers |
|---|---|
| `world` | Big international news |
| `us-politics` | Congress, the White House, courts and elections |
| `tech-and-ai` | Technology, software, security and artificial intelligence |
| `finance` | Markets, the economy and business |
| `football` | Football (soccer): matches, transfers and injuries |
| `us-sports` | NFL, NBA, MLB and more |
| `formula-1` | Races, teams and drivers |
| `film-and-tv` | Films, shows and streaming |
| `games` | Video games and consoles |

The feeds belong to their publishers and have their own terms. This program is for your own reading: don't republish what it makes.

Your file is never changed by an update. While it exists, it is used instead of the author's profile (`configs/profiles/daily-briefing.yaml`).

## 4. Check the setup

```bat
python -m harvester doctor
```

It changes nothing. It checks Python, Node.js, your settings, the model server, the graphics card, every feed and the output folder, and gives a fix for each problem. Its report has no keys, user names or private folders, so you can paste it into a [GitHub issue](https://github.com/shehzanwar/signal-harvester/issues).

## 5. Your first edition

```bat
python -m harvester run --first
python -m harvester serve
```

The first command reads about 30 recent stories from your packs. Expect about four minutes on a 12 GB card. Then `serve` starts the dashboard: open <http://127.0.0.1:8001> in your browser. Press Ctrl+C in that window to stop it.

Your next normal run picks up the stories the first one skipped:

```bat
python -m harvester run
```

A run reads up to 15 new stories from each feed, so the first full one takes longer than the ones that follow.

## 6. Run it every day

The model server must be running when the daily run starts. The simplest way is to leave its window open. Otherwise the run stops without summaries, and the stories are picked up next time.

Set up the daily run in Windows **Task Scheduler**:

1. Press Start, type **Task Scheduler** and open it.
2. Choose **Create Basic Task**. Name it `Signal Harvester`.
3. Choose **Daily** and a time when the PC is on.
4. Choose **Start a program**, and fill in the three boxes, using your own folder:
   - Program/script: `C:\signal-harvester\.venv\Scripts\python.exe`
   - Add arguments: `-m harvester run`
   - Start in: `C:\signal-harvester`
5. Finish. Then open the task's properties and, under **Settings**, tick **Run task as soon as possible after a scheduled start is missed**.

To try it now, right-click the task and choose **Run**. Do not use `scripts\run_harvester.cmd` or `scripts\publish.cmd`: they are for the author's own setup.

## Updating

Your `configs\my-settings.yaml` and your stories (in `output\my-news`) stay where they are. With Git, run `git pull`. With a ZIP, unpack the new one over the old folder. Then, in the project folder:

```bat
.venv\Scripts\activate
pip install -e .
cd frontend
npm ci
npm run build
cd ..
```

## If something goes wrong

Run `python -m harvester doctor` first. A run also writes what it did to the window it runs in.

| You see | Try |
|---|---|
| `python` is not recognized | Install Python again and tick **Add python.exe to PATH**, then open a new window |
| `No module named harvester` | Run `.venv\Scripts\activate` in this window, from the project folder |
| The model server is not answering | Start it (step 2) and leave its window open |
| Summaries take very long | Check that both llama.cpp zips are unpacked in the same folder |
| The dashboard page is empty or missing | Build it: `cd frontend`, `npm ci`, `npm run build`, `cd ..` |

## Extras, for advanced users

These work for the author but are not part of this guide, with no promises:

- [The morning briefing file](agent-briefing.md) for your own AI assistant. In `my-settings.yaml`, set `morning_briefing: enabled: true` and every run writes it. The times in it are US Pacific time.
- [The private site, scores and Markets](private-site.md)
- [Backups](backup.md) and [the author's daily publishing](operations.md)
- Your own profile, with your own level rules: [adding-a-domain.md](adding-a-domain.md). Run it with `python -m harvester --profile <file> run`.
- Docker: `docker compose up -d api` serves the dashboard, `docker compose run --rm pipeline` runs once. Untested with `my-settings.yaml`.

### Add your own topic pack

A pack is one short file in `configs/packs/`; no code is needed. Copy one, rename it, and change its name, description, interest tags and feeds. Then use its file name (without `.yaml`) under `packs` in your settings.

```yaml
name: Space
about: Rockets, missions and astronomy.
section: technology      # world, politics, technology, finance, sports, entertainment or games
tags: [spaceflight, astronomy]
feeds:
  - {name: Example Space News, url: "https://example.com/feed.xml"}
```

### Limits worth knowing

- **Mutes** hide stories on the dashboard and in the morning briefing file. The written digest in `output\my-news\digests` and a Discord message still include them.
- **Levels** (Critical, Notable, Background) come from one general set of rules in `configs/level-rules.yaml`. Its accuracy on a mix of topics has not been measured, so expect mistakes, and use the link to the source.
