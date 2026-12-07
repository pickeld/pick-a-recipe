# Configuration

[← Back to README](../README.md)

All configuration is managed through the web UI settings page (`/settings`).
Instance configuration is admin-only: under OIDC, an operator must be in
`OIDC_ADMIN_GROUP` (default `admins`) to change settings.

## Settings

| Setting | Description |
|---------|-------------|
| **AI Providers** | The models this instance can reach — see [AI providers](#ai-providers) |
| **AI Extraction** | Which provider turns video and page content into a recipe |
| **Speech to Text** | Whisper on this server, or a provider with an audio endpoint |
| **Recipe Language** | Target language for recipe output (e.g., `hebrew`, `english`) |
| **Target Language Code** | ISO language code for transcription (e.g., `he`, `en`) |
| **Whisper Model** | Whisper model size (`tiny`, `small`, `medium`, `large`) |
| **Output Target** | Recipe manager: `tandoor` or `mealie` |
| **Tandoor Host** | URL of your Tandoor instance |
| **Tandoor API Key** | API token from Tandoor |
| **Mealie Host** | URL of your Mealie instance |
| **Mealie API Key** | API token from Mealie |
| **Confirm Before Upload** | Show recipe preview before uploading |
| **Nutrition lookup** | Look ingredients the built-in table does not know up in Open Food Facts (on by default; no API key needed) |

### Nutrition

Per-serving nutrition is worked out from the ingredient list, not guessed by the
model. Each ingredient is converted to grams and costed against a built-in table
of per-100 g figures covering the ~180 foods that come up most often, in English
and Hebrew.

Anything the table does not recognise is looked up in
[Open Food Facts](https://world.openfoodfacts.org/) — an open, collaborative food
database with worldwide coverage, which needs no API key or account. Because its
entries are individual branded products, the median of several popular matches is
used rather than the first hit. Results are cached, outbound searches are capped
at ten a minute to stay within what Open Food Facts asks of clients, and a failed
lookup is simply skipped: nutrition is an extra, and never fails an extraction.

Turn **Nutrition lookup** off in Settings for a fully offline instance. The
built-in table keeps working either way.

Open Food Facts data is published under the
[Open Database License](https://opendatacommons.org/licenses/odbl/1-0/).

### AI providers

Nothing is hardcoded to a vendor. Under **Settings -> AI Providers** you add as
many providers as you like, each one a name plus four things:

| Field | What it is |
|-------|------------|
| **API type** | The dialect the endpoint speaks: OpenAI (Responses API), OpenAI-compatible (Chat Completions), Google Gemini, or Anthropic (Claude) |
| **API key** | The provider's key. A local server (Ollama, LM Studio, vLLM) needs none |
| **Model** | Free text, always. Suggestions come from [models.dev](https://models.dev), but a model it has never heard of works just the same |
| **Base URL** | Only for OpenAI-compatible endpoints — `https://openrouter.ai/api/v1`, `https://api.groq.com/openai/v1`, `http://localhost:11434/v1`, whatever you run |

So OpenRouter is no longer a special case in the code: it is one
OpenAI-compatible endpoint among many, distinguished only by its base URL. The
same field reaches Groq, Together, DeepSeek, Mistral, xAI, LiteLLM, a
self-hosted vLLM or an Ollama on your LAN.

The sections below then *choose* from those providers rather than carrying keys
of their own:

- **AI Extraction** turns video and page content into a structured recipe. It
  also reads on-screen text and picks the dish photo, so it needs a model that
  can see images.
- **Speech to Text** either runs Whisper on this server — no API, no network —
  or posts the audio to a provider with an OpenAI-compatible
  `/audio/transcriptions` endpoint. A provider that fails falls back to local
  Whisper rather than losing the audio.

The HuggingFace token under Speech to Text is not an AI provider key: it only
makes the Whisper weights download faster and at a higher rate limit.

If a model is retired, the app fails over to the next known-good model for that
dialect and writes the working one back to that provider. OpenAI-compatible
providers have no such chain — a model name that works on Groq is a 404 on
OpenRouter — so there you get a clear error naming the provider instead.

*Upgrading:* an existing install keeps working untouched. The old
`llm_provider`, `openai_*`, `gemini_*` and `openrouter_*` settings are read as a
provider registry on first load, with the provider you had selected still
selected.

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `HOST` | Host to bind to | `0.0.0.0` |
| `PORT` | Port to listen on | `5006` |
| `FLASK_SECRET_KEY` | Secret key for session cookies | Auto-generated |
| `FLASK_DEBUG` | Enable debug mode | `false` |
| `MAX_CONCURRENT_JOBS` | Parallel extraction workers (1–16) | `3` (or Settings value) |
| `AUTH_MODE` | `local` for accounts stored by this app, or `oidc` for SSO ([details](authentication.md)) | `local` |
| `AUTH_LOCAL_USERNAME` | Prefills the username field on the setup page | `admin` |
| `OIDC_ISSUER_URL` | OIDC issuer URL, the one serving `/.well-known/openid-configuration` (required when `AUTH_MODE=oidc`) | — |
| `OIDC_CLIENT_ID` | OAuth2 client ID (required when `AUTH_MODE=oidc`) | — |
| `OIDC_CLIENT_SECRET` | OAuth2 client secret (required when `AUTH_MODE=oidc`) | — |
| `OIDC_USER_GROUP` | Group required for access; empty admits any authenticated user | `pick-a-recipe-users` |
| `OIDC_ADMIN_GROUP` | Group granting admin rights | `admins` |
| `OIDC_GROUPS_CLAIM` | Claim the group names are read from | `groups` |
| `OIDC_SCOPES` | Scopes requested at the provider | `openid email profile groups` |
| `OIDC_PROVIDER_NAME` | Name shown on the sign-in button | `SSO` |
| `OIDC_REDIRECT_URI` | Callback URL, when `PUBLIC_URL` is not enough | derived |
| `AUTHENTIK_*` | Deprecated aliases for the `OIDC_*` variables above | — |
| `JWT_SECRET_KEY` | Signing key for mobile app tokens; unset disables mobile auth | — |
| `MOBILE_DEEP_LINK_SCHEMES` | Comma-separated URL schemes the app's sign-in callback (`<scheme>://auth/callback`) may use | `par` |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` | Web Push signing pair ([details](#notifications)) | Generated on first use |
| `VAPID_SUBJECT` | Contact URI push services can use to reach you | `mailto:admin@pick-a-recipe.invalid` |
| `PUSH_RELAY_ORIGINS` | Comma-separated HTTPS origins of push relays ([details](#notifications)) | none |
| `PUSH_UNIFIEDPUSH` | Allow the UnifiedPush servers in `UNIFIEDPUSH_ORIGINS` | `false` |
| `UNIFIEDPUSH_ORIGINS` | Comma-separated HTTPS origins of UnifiedPush servers | none |
| `SESSION_COOKIE_SECURE` | Set secure cookie flag (use with HTTPS) | `false` |
| `UPLOAD_MAX_BYTES` | Largest video file `POST /api/jobs/upload` accepts, in bytes (clamped to 1 MiB–2 GiB). The default stays under Cloudflare's 100 MB request limit; raise it only when no proxy in front caps bodies lower | `99614720` (95 MiB) |

## Notifications

Extraction takes minutes, so the useful signal — your recipe is saved, it
failed, or it is waiting on you — lands after you have already closed the tab.
Turn on **Settings → Notifications** in each browser you want notified, and the
app pushes that signal to the OS.

Approvals are the ones worth enabling: they expire, and a missed one discards
the extraction. That notification carries the deadline and is not delivered
after the window closes.

Requires HTTPS (or localhost) — browsers refuse push on plain HTTP. On iOS, add
the app to the Home Screen first; Safari only allows push for installed PWAs.

Nothing to configure: the server mints a VAPID key pair on first use and stores
it in the database. Set `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` to manage the
pair yourself instead — they take precedence when both are set. Generate one
with:

```bash
python -c "
import base64
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
k = ec.generate_private_key(ec.SECP256R1())
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
print('VAPID_PUBLIC_KEY=' + b64(k.public_key().public_bytes(
    serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)))
print('VAPID_PRIVATE_KEY=' + b64(
    k.private_numbers().private_value.to_bytes(32, 'big')))
"
```

Changing the pair invalidates every existing subscription — each browser has to
re-enable notifications — so keep it out of source control and treat it like
any other credential. A push relay answers `403 vapid_key_mismatch` for a
subscription made with the old pair; the server logs it and keeps the row.

The server only sends to known push services, and checks this when a browser
subscribes and again before every send:

- Browser push services, always: `fcm.googleapis.com`,
  `updates.push.services.mozilla.com`, `web.push.apple.com` and subdomains of
  `notify.windows.com`.
- Push relays listed in `PUSH_RELAY_ORIGINS`, as exact origins such as
  `https://relay.example.com`. Off by default; empty or `none` also means off.
  Relay endpoints must look like `/push/<id>`.
- UnifiedPush servers listed in `UNIFIEDPUSH_ORIGINS`, only while
  `PUSH_UNIFIEDPUSH=true`. The server connects to the address it checked is
  public, so a listed name cannot be pointed at your network later. These
  sends ignore `HTTPS_PROXY` and `REQUESTS_CA_BUNDLE`: the server must reach
  the UnifiedPush host directly, and the host needs a publicly trusted
  certificate. An origin listed as a relay too is used only as a relay.

The native apps read the result from `GET /api/app/handshake`: `features.push_relay`, `features.unifiedpush` and the list `push_relay_origins`.

Only `https://` on port 443 is accepted, and redirects are never followed.
Invalid list entries are ignored with a warning in the log. A subscription
whose host is no longer allowed is skipped and logged, never deleted, so a
config change can be undone. Rows are deleted only when the push service
answers `404` or `410`. Each notification is at most 2,048 bytes of JSON: long
recipe names and errors are cut short with "…".
