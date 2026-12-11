<div align="center">

<img src="assets/brand/icon-1024.png" alt="Pick-a-Recipe logo" width="128" height="128">

# Pick-a-Recipe

**Turn any cooking video or recipe page into a clean, structured recipe, on a server you own.**

Paste a TikTok, YouTube or Instagram link. Pick-a-Recipe watches it, listens to it,
reads the text on screen, and hands you a recipe with real ingredient amounts,
steps, a dish photo and nutrition. Then it helps you plan the week and shop for it.

[![CI](https://github.com/pickeld/pick-a-recipe/actions/workflows/ci.yml/badge.svg)](https://github.com/pickeld/pick-a-recipe/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/pickeld/pick-a-recipe?sort=date&logo=github)](https://github.com/pickeld/pick-a-recipe/releases)
[![Docker Hub](https://img.shields.io/docker/v/pickeld/pick-a-recipe?label=docker&logo=docker&sort=date)](https://hub.docker.com/r/pickeld/pick-a-recipe)
[![Docker Pulls](https://img.shields.io/docker/pulls/pickeld/pick-a-recipe?logo=docker)](https://hub.docker.com/r/pickeld/pick-a-recipe)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)

[Quick start](#-quick-start) ·
[Features](#-features) ·
[Docs](#-documentation) ·
[Contributing](#-contributing) ·
[Report a bug](https://github.com/pickeld/pick-a-recipe/issues/new?template=bug_report.yml)

</div>

---

## ✨ Features

### From video to recipe

- 🎥 **Any video site yt-dlp supports**: TikTok, YouTube, Instagram Reels, Facebook, X and [hundreds more](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md). Or upload the video file yourself.
- 🎙️ **Speech to text** with Whisper running on your server (no audio leaves it), or any provider with an OpenAI-compatible audio endpoint.
- 👁️ **Reads the screen**: ingredients and steps shown as on-screen text are picked up by a vision model.
- 🔗 **Follows the creator's own recipe**: when the video description links a written recipe, its exact amounts win over what was said out loud.
- 🌐 **Web pages, photos and PDFs too**: Schema.org recipe pages, cookbook photos, PDFs, Paprika exports, and imports from Mealie and Tandoor.
- 🖼️ **Picks the dish photo** from the video frames, and lets you choose another.

### A kitchen, not just a parser

- 📚 **Recipe library** with search, tags, ingredient filters, collections, favorites, ratings, private notes and share links.
- ⚖️ **Scale servings** and switch between metric and US units.
- 🥗 **Nutrition** per serving, summed from each ingredient's weight. Values found in a built-in food table or [Open Food Facts](https://world.openfoodfacts.org/) are looked up; for a food neither knows, the AI estimates, and the recipe counts those separately. Without a serving count there is no per-serving figure.
- 🗓️ **Meal planner** with week and month views, drag and drop, leftovers, and a private calendar (ICS) feed.
- 🛒 **Shopping list** built from a recipe or the whole week, merged, grouped by aisle (it learns where you put things), synced live, and usable offline.
- 🍽️ **Event menus** for a holiday or a dinner party, scaled to the guest count.
- 👨‍🍳 **Cook mode**: full screen, screen kept awake, step by step with tap-to-start timers.
- 🤖 **Sous Chef**: find recipes for the ingredients you have, invent new ones, suggest substitutions, and plan the week.

### Yours to run

- 🧠 **Bring your own model**: OpenAI, Anthropic, Google Gemini, or any OpenAI-compatible endpoint (OpenRouter, Groq, a local Ollama or vLLM). Nothing is tied to one vendor.
- 🔐 **Sign-in always on**: local accounts with Argon2id passwords, or single sign-on with any OpenID Connect provider (Authentik, Authelia, Keycloak, Pocket ID…).
- 📤 **Optional export** to [Mealie](https://mealie.io/) or [Tandoor](https://tandoor.dev/), or to Cooklang and JSON files. Uploads and downloads use the units chosen in your account settings: a converted amount keeps the original in its note ("540 ml flour (2 1/4 cups)"), and spoons, counts and pinches stay as written. The library, pending approvals and history keep the recipe as written. A recipe uploaded by a job goes out in the units of the job's owner; a re-upload from history uses the sender's.
- 📱 **Installable PWA** with a share target and push notifications, plus a native Android app (iOS on the way).
- 🌍 **English and Hebrew**, right-to-left layout included.
- 🐳 **One container**, published for `linux/amd64` and `linux/arm64` (a Raspberry Pi 4 or 5 works).

## 🧭 How it works

```mermaid
flowchart LR
    A[🔗 Video or page link] --> B[yt-dlp download]
    B --> C[🎙️ Whisper transcript]
    B --> D[👁️ On-screen text<br/>and dish photo]
    A -. description link .-> E[📝 Creator's written recipe]
    C & D & E --> F[🧠 Your LLM builds<br/>a structured recipe]
    F --> G[🥗 Nutrition and units]
    G --> H[📚 Library · Planner · Shopping list]
    G -.-> I[Mealie / Tandoor]
```

Progress streams live to the browser over Socket.IO. With **Confirm before upload**
turned on you review and edit the recipe before it is saved.

## 🚀 Quick start

You need Docker and an API key for a language model (or a local one, such as Ollama).

```bash
docker run -d \
  --name pick-a-recipe \
  -p 5006:5006 \
  -e FLASK_SECRET_KEY="$(openssl rand -hex 32)" \
  -v pick-a-recipe-data:/app/data \
  --restart unless-stopped \
  pickeld/pick-a-recipe:latest
```

1. Open **http://localhost:5006**. The first visit lands on the setup page, where you
   choose the admin username and password. That page closes for good once an account
   exists, so create it before you expose the port.
2. Go to **Settings → AI Providers** and add a provider with its key and model.
3. Paste a video link on the home page and watch it cook. 🍳

<details>
<summary><b>Docker Compose</b></summary>

```yaml
services:
  pick-a-recipe:
    image: pickeld/pick-a-recipe:latest
    container_name: pick-a-recipe
    restart: unless-stopped
    ports:
      - "5006:5006"
    environment:
      - FLASK_SECRET_KEY=change-me-to-a-random-secret-key
      - LOG_LEVEL=info            # debug when a bug report needs every step
      # - JWT_SECRET_KEY=...      # needed for the mobile apps to sign in
    volumes:
      - pick-a-recipe-data:/app/data

volumes:
  pick-a-recipe-data:
```

```bash
docker compose up -d
```

The repository's [`docker-compose.yml`](docker-compose.yml) has the same setup with comments.

</details>

### Manual Installation

<details>
<summary>Run from source, without Docker (Python 3.11+ and FFmpeg)</summary>

```bash
git clone https://github.com/pickeld/pick-a-recipe.git
cd pick-a-recipe

# FFmpeg: `brew install ffmpeg` on macOS, `sudo apt-get install ffmpeg` on Debian/Ubuntu

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Optional: lets the mobile apps sign in. Keep it the same across restarts,
# since a new value signs every app out.
export JWT_SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")

# Run from the repository root: ui/app.py imports the root modules by name.
PYTHONPATH="$PWD" python ui/app.py
```

Then open **http://localhost:5006** and create your account.

Without `PYTHONPATH` the app stops with `ModuleNotFoundError: No module named 'config'`.
Without `JWT_SECRET_KEY` the web app works, but the handshake reports
`mobile_auth: false` and the `/api/mobile/*` sign-in endpoints answer 503.

</details>

## 📱 On your phone

- **Android**: install the native app from the APK on the [latest release](https://github.com/pickeld/pick-a-recipe/releases/latest) (Android 10 and later); a Google Play listing is on the way. It asks for your server's address on first launch. See [docs/mobile.md](docs/mobile.md).
- **Any phone, as a PWA**: open your server in Chrome (Android) or Safari (iOS), then choose **Add to Home Screen**. Now **Share → Pick-a-Recipe** works straight from TikTok, Instagram or YouTube.

PWA install and push notifications need HTTPS; `localhost` is the only exception.

## 💻 Command line

For scripts and batch jobs:

```bash
python main.py "https://www.tiktok.com/@user/video/1234567890"
python main.py --no-upload "https://www.youtube.com/watch?v=VIDEO_ID"   # print the recipe JSON only
```

## 📖 Documentation

| Guide | What's in it |
|---|---|
| [Configuration](docs/configuration.md) | Settings, AI providers, nutrition, every environment variable, push notifications |
| [Authentication](docs/authentication.md) | Local accounts and admins, single sign-on (OIDC) with provider examples, mobile app sign-in |
| [Deployment](docs/deployment.md) | The Docker image and its tags, building from source, how yt-dlp stays current |
| [Open source and the cloud](docs/cloud.md) | What this repo contains and what the paid cloud adds, the extension seams, and how a change flows between them |
| [Mobile apps](docs/mobile.md) | The Android and iOS apps, the session contract, release lanes |
| [Troubleshooting](docs/troubleshooting.md) | Instagram downloads and other known issues |
| [Web UI](ui/README.md) | Frontend architecture and development |
| [Android](mobile/android/README.md) · [iOS](mobile/ios/README.md) | Building and testing each app |
| [Push relay](push-relay/README.md) | The optional relay for native push |

## 🧱 Tech stack

**Backend:** Python, Flask, Socket.IO, SQLite, yt-dlp, faster-whisper, FFmpeg ·
**Web:** React, TypeScript, Vite, Tailwind CSS, shadcn/ui, PWA ·
**Mobile:** Kotlin (Android), Swift (iOS), sharing one server-delivered navigation contract

<details>
<summary><b>Repository layout</b></summary>

```text
pick-a-recipe/
├── main.py, pipeline.py     # CLI entry point and the extraction pipeline
├── chef.py                  # Builds the structured recipe with the configured LLM
├── ai_providers.py          # Provider registry, one client per API dialect
├── video_downloader.py      # yt-dlp downloads
├── transcriber.py           # Whisper transcription
├── frame_selector.py        # Picks the dish photo
├── web_recipe_fetcher.py    # Recipe pages (Schema.org first)
├── nutrition.py, units.py   # Nutrition and unit handling
├── kitchen/                 # Library, planner, shopping, events, Sous Chef
├── mealie.py, tandoor.py    # Optional recipe manager uploads
├── ui/                      # Flask app, API and auth
│   └── frontend/            # React PWA
├── mobile/                  # Android (Kotlin) and iOS (Swift) apps
├── contracts/               # Bridge and navigation contracts shared with the apps
├── push-relay/              # Optional push relay service
├── tests/                   # Server tests
└── docs/                    # Guides
```

</details>

## 🤝 Contributing

Contributions are welcome, from a typo fix to a new importer.

1. Look through the [open issues](https://github.com/pickeld/pick-a-recipe/issues), or open one first to talk through a larger change.
2. Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks and the project's rules.
3. Open a pull request. The [PR template](.github/pull_request_template.md) lists what a review looks for.

Found a security problem? Please don't open a public issue. See [SECURITY.md](SECURITY.md).

## 🙏 Acknowledgements

Pick-a-Recipe stands on [yt-dlp](https://github.com/yt-dlp/yt-dlp),
[faster-whisper](https://github.com/SYSTRAN/faster-whisper),
[FFmpeg](https://ffmpeg.org/), [Flask](https://flask.palletsprojects.com/),
[React](https://react.dev/), [shadcn/ui](https://ui.shadcn.com/) and
[models.dev](https://models.dev). Nutrition data comes from
[Open Food Facts](https://world.openfoodfacts.org/), published under the
[Open Database License](https://opendatacommons.org/licenses/odbl/1-0/).

## 📄 License

[MIT](LICENSE) © pickeld and Pick-a-Recipe contributors

<div align="center">
<sub>Made with 🍳 for people who save recipes faster than they cook them.</sub>
</div>
