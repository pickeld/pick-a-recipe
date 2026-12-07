# Pick-a-Recipe Web UI

A modern web interface for the Pick-a-Recipe video recipe extractor.

## Features

- 🔐 **Local accounts or single sign-on (OIDC)** — chosen with `AUTH_MODE`
- 📹 **URL Input** - Paste video URLs from TikTok, YouTube, Instagram, etc.
- 📊 **Real-time Progress** - Watch the extraction process with live updates
- ⚙️ **Configuration Management** - Save all settings through the web interface
- 🎨 **shadcn/ui design system** — dark-first theming with light mode, React + Tailwind v4
- 📱 **PWA** — installable, Android share-target, web push notifications

## Architecture

The frontend is a React SPA (`frontend/`, Vite + TypeScript + Tailwind CSS v4 +
shadcn/ui components) talking to the Flask backend over its JSON API and
Socket.IO. Flask serves the compiled SPA from `frontend/dist/` and falls back
to the legacy Jinja templates in `templates/` when no build exists, so older
deployments keep working without Node.

Caching of the build: `index.html` and every route that serves it are sent
with `Cache-Control: no-cache`, so a browser or a mobile WebView without a
service worker revalidates the shell on each load. Files in `dist/assets/`
named the way Vite names them, `<name>-<8-char base64url hash>.<ext>` (for
example `index-Cym_ksCI.js`), are sent as
`public, max-age=31536000, immutable`. Every other file in `dist/`, such as
`push-sw.js`, `workbox-*.js` or `manifest.webmanifest`, gets `no-cache`. The
match is on the name pattern alone, so do not add a `public/assets/` folder:
its files would land in `dist/assets/` unhashed, and one named like
`logo-original.svg` would be cached for a year. If you change
`build.assetsDir` or the bundler's output file names in `vite.config.ts`,
update `_HASHED_ASSET` in `app.py` to match, or hashed files will lose their
long cache lifetime.

Design tokens follow the shadcn convention (CSS custom properties on `:root`
and `.dark`), which keeps the palette portable for future native apps.

## Frontend development

```bash
cd ui/frontend
npm install
npm run dev        # dev server on :5173, proxies API/socket/auth to :5006
npm run build      # production build into dist/
```

Run the Flask server alongside it during development:

```bash
cd ui && python app.py   # serves API on :5006
```

Conventions live in `frontend/FRONTEND_SPEC.md`.

## Installation

1. Install the required dependencies:

```bash
pip install -r requirements.txt
```

2. Run the UI server:

```bash
cd ui
python app.py
```

3. Open your browser and navigate to: `http://localhost:5006`

Or run via Docker:

```bash
docker run -d -p 5006:5006 -v pick-a-recipe-data:/app/data pickeld/pick-a-recipe:latest
```

## Authentication

Sign-in is always required. `AUTH_MODE` picks where accounts come from:

- `local` (default) — username and password accounts stored by this app, hashed
  with Argon2id. No identity provider needed: with no account yet, every page
  redirects to `/setup`, which closes for good once one exists. Only an admin
  can add further accounts; there is no self-registration. Admins manage accounts
  from the settings page: add, promote, demote, set a password, delete. You
  cannot demote yourself or the last admin.
- `oidc` — single sign-on through any OpenID Connect provider (Authentik,
  Authelia, Keycloak, Pocket ID, …). Needs `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`
  and `OIDC_CLIENT_SECRET`. Password sign-in is refused in this mode. The old
  `AUTH_MODE=authentik` and `AUTHENTIK_*` names still work.

`AUTH_MODE=none` is gone. Instances still setting it boot with a warning as
`local`, and setup adopts the old passwordless account so its data survives.

The Android app in `../mobile/` uses JWT bearer tokens instead of cookies,
enabled by setting `JWT_SECRET_KEY`. Bearer and cookie auth run side by side on
the existing endpoints, with cookies taking precedence. It picks its sign-in from
`/api/auth/status`: `POST /api/mobile/auth/login` for local accounts, or the
browser handshake for single sign-on. Both modes are covered, so the published APK
works against an instance with no identity provider.

With `JWT_SECRET_KEY` set, admins get an **App devices** card in Settings, in
both auth modes. It lists each account's app sign-ins and can end one; that
device is signed out on its next request. Resetting a password ends all of the
account's app sign-ins but leaves its browser sessions signed in.

See the [authentication guide](../docs/authentication.md) for the full setup.

## Configuration

All settings can be configured through the web interface by clicking the gear icon (⚙️) in the sidebar:

### LLM Provider
- Choose between OpenAI and Google Gemini
- Configure API keys and model names

### Recipe Output
- Select output target (Tandoor or Mealie)
- Set recipe language preferences

### Mealie Settings
- Mealie server URL
- API key

### Tandoor Settings
- Tandoor server URL
- API key

### Whisper Transcription
- Choose transcription model size (tiny, base, small, medium, large-v3)

## File Structure

```
ui/
├── app.py                 # Flask app: routes, OIDC auth, REST API, Socket.IO, SPA serving
├── database.py            # SQLite persistence (jobs, history, config, push subs)
├── job_manager.py         # Job queue, concurrency, approval flow
├── frontend/              # React SPA (Vite + TS + Tailwind v4 + shadcn/ui)
│   ├── FRONTEND_SPEC.md   # Frontend conventions & API contract notes
│   ├── src/pages/         # login / home / job / tasks / settings
│   ├── src/components/    # shared UI (JobCard, RecipeView, ImagePicker) + ui/* primitives
│   ├── src/lib/           # typed API client + Socket.IO hooks
│   └── dist/              # production build served by Flask (generated)
├── templates/             # Legacy Jinja fallback (used only when dist/ is absent)
└── static/                # Legacy CSS/JS/icons (same fallback)
```

## Database

The UI uses SQLite for data storage. A single database file is created in the project root:

- `data/pick-a-recipe.db` - SQLite database containing:
  - `users` table - accounts; `password_hash` for local accounts, `oidc_sub` for
    single-sign-on ones
  - `config` table - Configuration key-value pairs

## WebSocket Progress Events

The UI uses Socket.IO for real-time progress updates. The stages are:

1. `info` - Getting video information
2. `download` - Downloading video
3. `transcribe` - Transcribing audio
4. `visual` - Extracting on-screen text
5. `image` - Extracting dish image
6. `evaluate` - Creating recipe with AI
7. `upload` - Uploading to recipe manager
8. `complete` / `error` - Final status

## Security Notes

- Authentication cannot be switched off; Settings holds third-party API keys
- Reading or writing config, importing/exporting settings and uploading cookies
  require an admin; a plain account gets a 403
- In `local` mode the session is resolved against the `users` table on every
  request, so deleting or demoting an account revokes it immediately instead of
  when its cookie expires
- Account lifecycle events (creation, deletion, admin changes, password changes,
  sign-in successes and failures) are logged; usernames rejected if they contain
  control characters, which would otherwise let one forge log lines
- Local passwords are Argon2id hashes with a per-account salt, rehashed on login
  when cost parameters change; failed sign-ins are progressively delayed per
  (IP, username) rather than locking the account
- Wrong password and unknown username give the same response, so the login form
  does not reveal which accounts exist
- With OIDC, access requires membership in the configured user group (unless
  `OIDC_USER_GROUP` is empty); admin features require the admin group
- Session management uses Flask's secure sessions
- API keys are stored in the local configuration file
