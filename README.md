# Workout Tracker: backend and web page

Your training log, on your own computer. This is the server the
[Workout Tracker app](https://github.com/Johboh/workout-tracker) for Android syncs with, and a web page
for looking at your training on a bigger screen.

- **Backend**: a REST API with everything in one SQLite file: workouts done, workouts planned, and an
  exercise library of more than 700 exercises with instructions and muscles.
- **Web page** (optional): statistics, records, calendar, muscles worked, a workout editor, the exercise
  library, and import and export of CSV files.
- **Chat** (optional): ask an AI model about your training, or let it make a workout. Google Gemini, Claude,
  OpenAI, or a model on your own computer.

**[See an example](https://workout-tracker-demo.johboh.dev/)** of the web page, with made-up workouts.

## The app

Workouts are logged with the **[Workout Tracker app](https://github.com/Johboh/workout-tracker)** for Android,
also without a connection; it syncs when it can reach this server.
[Pictures](https://github.com/Johboh/workout-tracker#readme) ·
[Download](https://github.com/Johboh/workout-tracker/releases/latest) ·
[An address for the app](#an-address-for-the-app)

## No cloud, and no login

The point of this project is to depend on nobody else's servers. Your data stays in a folder on your own
machine, and everything but the chat works without the internet once it is installed (the chat too, with a
model of your own).

> [!WARNING]
> **There is no login.** Everyone who can reach the server can read, change and delete everything. Run it
> only where you trust everyone: at home, or behind a VPN such as WireGuard or Tailscale when you are out.
> Never open its ports to the internet.

This is a choice, to keep it simple for one person or a household in a place they trust. A login can be added
later if it is needed. Until then, a reverse proxy with a login of its own can protect the web page, but the
app cannot sign in to one.

Another storage, such as Firebase, could be considered one day for those who don't want to run a server. It
would be an addition: running it all yourself, without the cloud, stays the main way.

## Start

You need [Docker](https://docs.docker.com/engine/install/) with Compose.

```sh
git clone https://github.com/Johboh/workout-tracker-backend.git
cd workout-tracker-backend
cp .env.example .env        # set your time zone in it
docker compose up -d
```

The web page is now at `http://<your computer>:8080`.

### An address for the app

The app only connects to an address that starts with `https://`, with a certificate that Android trusts, so
one you signed yourself will not do. Two ways to get one, without opening anything to the internet:

- **[Tailscale](https://tailscale.com/docs/features/tailscale-serve)**, with the phone and the computer in the same
  network: run `tailscale serve --bg 8080` on the computer. It answers with the address, such as
  `https://my-computer.tail1234.ts.net`.
- **A reverse proxy with a domain of your own**, such as [Caddy](https://caddyserver.com/docs/quick-starts/reverse-proxy),
  that passes everything on to port 8080. The name can point to an address on your home network; the proxy then
  has to prove that the domain is yours through its DNS records (a DNS challenge).

The web page's address answers for the backend as well, so one address is enough for both. Without the web page,
use port 8000 instead of 8080.

### Without the web page

```sh
docker compose up -d backend
```

The app needs only the backend. It listens on port 8000.

### Without AI

Do nothing: without a key there is no chat, and neither the web page nor the app shows it. The backend then
never contacts an AI service. "I feel lucky", replacing an exercise and the suggested weights are ordinary
code, not AI, and always work.

### With AI

Put **one** of these in `.env`, then run `docker compose up -d` again:

| Provider | In `.env` | Model, unless you set `AI_MODEL` |
|---|---|---|
| [Google Gemini](https://aistudio.google.com/apikey) | `GEMINI_API_KEY=…` | `gemini-helium` |
| [Claude](https://platform.claude.com/settings/keys) | `ANTHROPIC_API_KEY=…` | `claude-opus-5-6` |
| [OpenAI](https://platform.openai.com/api-keys) | `OPENAI_API_KEY=…` | `gpt-6.2-sol` |
| Your own, or another service | `OPENAI_BASE_URL=…` and `AI_MODEL=…` | none: you have to choose |

The last one is for any server that speaks OpenAI's Chat Completions: Ollama, LM Studio, llama.cpp, vLLM,
OpenRouter and others. For Ollama on another computer: `OPENAI_BASE_URL=http://192.168.1.10:11434/v1`. If the
server wants a key, put it in `OPENAI_API_KEY`. The model has to be one that can use tools.

With several keys, `AI_PROVIDER` says which to use: `gemini`, `claude`, `openai`, `compatible`, or `none`.

What you ask, and the parts of your training the model looks up to answer, is sent to the provider you
choose. You pay the provider for what you use. `claude-opus-5-6` needs an account where Anthropic may keep
data for 30 days; with zero data retention, set `AI_MODEL=claude-opus-5-5`.

## Settings

All in `.env`, all optional:

| | Default | |
|---|---|---|
| `TZ` | `Etc/UTC` | Your time zone. It decides which day a workout was on. |
| `DATA_FOLDER` | `./data` | Where your data is kept. |
| `BACKEND_PORT` | `8000` | |
| `WEB_PORT` | `8080` | |
| `AI_…`, `…_API_KEY`, `OPENAI_BASE_URL` | | See above. |

## Your data

Everything is in the [data folder](data/README.md):

| | |
|---|---|
| `workout-tracker.db` | The database: workouts, your own exercises, chats |
| `media/provided/` | Exercise videos, if you add any |
| `media/youtube/` | Pictures for the YouTube videos you have linked |
| `app/` | A release of the app to offer as an update, if you put one there |
| `logs/` | Diagnostics logs you have sent from the app, the last 20 |

**Backup**: stop the backend, copy the folder, start it again.

```sh
docker compose stop backend
cp -a data ../workout-tracker-backup-$(date +%F)
docker compose start backend
```

**Move to another computer**, or use a database you already have: with the backend stopped, put the files
above in the new data folder, and start it.

**Update**: make a backup, then

```sh
git pull
docker compose pull
docker compose up -d
```

**Workouts from another app**: the web page imports CSV files (*Workout history*, *Import…*), and shows what
is in the file before anything is saved.

**Rowing machine, SkiErg or BikeErg from Concept2**: the same button takes `LogBook.csv`, which the Concept2 Utility
makes from the monitor's USB stick. It fills in time, distance, calories, pace, strokes per minute and heart rate in
the workouts you have, and can add the rest as new workouts. You choose what to import, and an entry is never
imported twice. The logbook does not say which machine was used, so the page asks when it cannot tell.

## Videos

None are included, and nothing needs them. To show your own, make a folder per exercise:

```
data/media/provided/Bench Press/Side view.mp4
data/media/provided/Bench Press/From above.mp4
```

The folder has the exercise's name, and the files can be called anything (`.mp4`, `.webm`, `.m4v` or `.gif`).
They show up within seconds. [More about the files](data/media/provided/README.md). You can also link YouTube videos to an exercise, in the app or on the web page.

## What contacts the internet

- The chat, if you have turned it on: the provider you chose, when you write to it.
- YouTube, when you link a video: its title and picture are fetched once, by the backend. Playing it opens YouTube.

Nothing else: no statistics are sent to anyone, and the web page loads nothing from elsewhere.

## For your own programs

- **The API** is described in plain text at `/doc` ([api.txt](backend/api.txt)), and has an OpenAPI page at `/docs`
  (your browser loads that one page's scripts from a CDN).
- **MCP**: `/mcp` gives the chat's tools to any MCP client on your network, so that it can read your
  training and make workouts. For Claude Code:
  `claude mcp add --transport http workout-tracker http://<your computer>:8080/mcp`
- `/health` gives the version, and whether there is a chat.

## Development

| Folder | |
|---|---|
| [backend/](backend) | The API: Python, FastAPI, SQLite |
| [web/](web) | The web page: plain HTML, CSS and JavaScript without a build step, served by nginx |
| [library/](library) | The exercises, one JSON file each. [How to add or change one](library/README.md) |
| [demo/](demo) | Makes the example page from the real web page and made-up workouts |

```sh
docker compose up -d --build            # run what is in this folder
backend/test.sh                         # the tests
python3 library/check.py                # checks the exercise files
pip install -r requirements-dev.txt
./format.sh                             # formats the code: ruff for Python, clang-format for JavaScript
demo/build.sh                           # makes the example page in demo/site
```

GitHub runs the same for every push. To release a version: set it in [version.py](backend/version.py) and
[docker-compose.yaml](docker-compose.yaml), describe it in [CHANGELOG.md](CHANGELOG.md), and push a tag with
its number (`v0.1.0`). GitHub then builds the images and makes the release.

## Licence

[AGPL-3.0](LICENSE): you may use, change and share it. If you share a changed version, or let others use one
over a network, you have to share its source code under the same licence. Parts made by others are listed in
[THIRD_PARTY.md](THIRD_PARTY.md).

This is a log, not medical advice.
