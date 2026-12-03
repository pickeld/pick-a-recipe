### P2-8 implementation plan
Build the relay and server changes independently. Keep the relay out of production, and advertise it only after P0-6 lands. Use stateless, VAPID-bound endpoints for the relay; ship admin-listed UnifiedPush origins behind a default-off switch; and cap the server's serialized push payload at 2,048 UTF-8 bytes. No live credentials, new routes in the PWA, or bridge changes are needed.

| PR | Scope | Order | Changed lines |
|---|---|---|---:|
| 1 — `chore(relay): add blind Web Push core` | Routes, VAPID, sealed IDs, rate limits, fake-sender tests | Can run in parallel with PR 3 | ~520–580 |
| 2 — `chore(relay): add provider adapters and image` | FCM/APNs, Dockerfile, separate relay CI, operator docs | After PR 1; independent of PR 3 | ~470–570 |
| 3 — `fix(push): allow-list destinations and bound payload size` | Main server, browser rollback, localization, tests | Independent of PRs 1–2 and P0-6 | ~470–580 |
| 4 — `feat(push): advertise configured push transports` | Handshake only; plan now, implement later | After PR 3 and P0-6 merge | <150 |

### PR 3 — Server policy and payload budget
In ui/push.py, add `relay_origins() -> tuple[str, ...]`, `unifiedpush_origins() -> tuple[str, ...]`, and `classify_endpoint(endpoint: object) -> PushDestination`, returning a canonical origin, validated URL, and transport kind ('webpush' | 'relay' | 'unifiedpush'), or raising `PushEndpointRejected`. Accept HTTPS on port 443 only. Reject credentials, fragments, ambiguous host syntax, IP literals, and URLs over 2,048 characters. Normalize host case, a single trailing DNS dot, and explicit `:443`, preserving path and query.

- Keep exact browser hosts `fcm.googleapis.com`, `updates.push.services.mozilla.com`, and `web.push.apple.com`, plus real subdomains of `notify.windows.com` (leading-dot suffix match; reject `evilnotify.windows.com`, `fcm.googleapis.com.evil.com`). Do not add legacy `android.googleapis.com`.
- `PUSH_RELAY_ORIGINS` is a comma-separated list of exact HTTPS origins; `DEFAULT_RELAY_ORIGIN = None` until the publisher selects a real host. Empty or `none` also means off. Invalid entries are ignored with a warning. Relay destinations must have a `/push/<opaque-id>` path. `PUSH_UNIFIEDPUSH=false` and empty `UNIFIEDPUSH_ORIGINS` are the defaults. Admin-listed only for this PR: do not accept arbitrary origins based on `approved:true`. User-selected origins and durable per-subscription consent remain a separate capability; this PR does not claim to implement them.
- Apply the same policy at subscribe and send time. For custom (UnifiedPush) origins, pin the public IP at the actual POST while preserving the original Host, TLS hostname, and VAPID audience via the existing url_safety helpers (url_safety.py:117). Pass a `requests_session` that explicitly disables redirects for all transports (max_redirects = 0 / allow_redirects False); pinning must not use an environment proxy that resolves the host again (session.trust_env = False). Skip disallowed stored rows without deleting them (log a sanitized warning with host only). Keep owner-scoped pruning on `404`/`410` only. A relay `403 vapid_key_mismatch` gets a sanitized diagnostic, not pruning. A misconfigured rollout must not erase rows.
- Add `_fit_payload(payload: dict[str, str]) -> str`. Keep `title`, `body`, `url`, and `tag`; serialize compact UTF-8 JSON with `ensure_ascii=False, separators=(',', ':')`. Preserve the existing 300-character body UX cap and enforce the 2,048-byte serialized (UTF-8) limit by trimming body first (binary search on code points, re-serializing each try), then title if necessary (title also capped at 120 code points). Bound path/tag inputs with safe fallbacks (url not starting with "/", non-ASCII, or >512 chars → "/"; tag >128 → "pick-a-recipe"); leave valid job links and tags unchanged. Trim dangling combining marks (unicodedata.combining, covers niqqud), ZWJ U+200D, variation selectors U+FE0E/U+FE0F and bidi controls (U+200E/F, U+202A–U+202E, U+2066–U+2069) before appending the ellipsis "…". Keep existing job titles and language behavior; title localization is out of scope. Pass a string to `webpush`. Declare a supported pywebpush range in requirements.txt:27 (e.g. `pywebpush>=2.5,<3`; confirm 2.5 supports requests_session).

Edit only the push route in ui/app.py (~2656), preserving flat and nested subscription JSON plus cookie/Bearer auth. Keep `200 {"status":"subscribed"}` on success; return `400 {"error":"invalid_subscription"}` for malformed input, `400 {"error":"push_endpoint_not_allowed"}` for policy failures, and `500 {"error":"push_store_failed"}` on persistence failure. (If the existing route returns a different success/error shape, keep backward compatibility and note it.) In ui/frontend/src/lib/push.ts (~69) unsubscribe the newly minted browser subscription on server rejection without masking the original error. In components/settings/notifications-card.tsx (~55) map the ApiError.message codes to strings in ui/frontend/src/locales/en.ts and he.ts (both files). No edit to the protected API client. Update the notifications docs in README.md (~508) for defaults, PUSH_RELAY_ORIGINS / PUSH_UNIFIEDPUSH / UNIFIEDPUSH_ORIGINS, skipped rows, and VAPID rotation.

Extend tests/test_push_notifications.py for route errors, auth compatibility, and existing delivery behavior; update only fixtures that exercise policy. Add tests/test_push_endpoint_policy.py for known hosts, look-alike hosts, uppercase, trailing dot, http, non-443, credentials, IP literals, localhost, config switches (PUSH_RELAY_ORIGINS unset/empty/listed, relay path shape, UnifiedPush off/on/admin-listed), pinned custom sends, blocked redirects (the session passed to webpush has redirects disabled and trust_env False), and row retention (disallowed stored rows skipped, not deleted). Add tests/test_push_payload_size.py driving all three real job hooks (ui/job_manager.py:510/551/623, use the existing TestJobLifecycleHooks capture pattern ~254-276 in test_push_notifications.py) with long Hebrew (2000-char recipe name with niqqud), emoji/ZWJ sequences, quotes and backslashes, and a 5000-char Hebrew error. Assert the exact four decoded fields, intact job links/tags, actual UTF-8 size ≤ 2048, body ends with "…" and has no trailing combining mark/ZWJ, real aes128gcm encryption via pywebpush.WebPusher(...).encode(data, 'aes128gcm') at no more than 2,151 bytes, and a sample APNs envelope `{"aps":{"alert":{"loc-key":"PUSH_PLACEHOLDER"},"mutable-content":1},"p":"<b64url ciphertext>"}` at no more than 4,096 bytes. Include an input that actually forces byte-budget truncation (e.g. a title+body of emoji/Hebrew that is under 300 chars but over 2048 bytes), not just the 300-character cap. Add a browser rollback test ui/frontend/src/lib/push.test.ts using the existing Node runner and mocked browser/fetch APIs (if push.ts imports lib/api.ts in a way node --test can't load, refactor minimally inside push.ts, never api.ts, and note it).

PR notes: Checked both mobile clients. This checkout has a Flutter Android placeholder with no push receiver, and no Swift or Android-next client. The PWA keeps the same payload fields and links; future native receivers inherit the cap and policy. No parity or api_level change. The existing endpoint upsert (ui/database.py:1672) can reassign an endpoint across users; flag it separately and leave the in-flight database file untouched.

### PR 4 — Handshake advertisement, after P0-6 (context only — do not implement)
features.push_relay / features.unifiedpush / push_relay_origins derived from PR 3's helpers (relay_origins(), unifiedpush_origins()) — so keep those helpers pure and side-effect free (no key minting, no network).

### Validation
`pip install -r requirements-dev.txt && python -m pytest tests/ -q` and `cd ui/frontend && npm ci && npm run build && npm run lint && npm test`.

## Changes from the plan

- **Split in two.** PR 3 as written came to about 1,020 changed lines. The
  branch carries it as two commits that can be opened as stacked PRs:
  `fix(push): send only to allow-listed push services` (568 lines: the policy
  helpers, send-time checks, pinned and redirect-free sessions, README, policy
  tests) and `fix(push): reject bad subscriptions and bound payload size`
  (449 lines: route error codes, browser rollback, en/he strings, payload
  budget, route and size tests). The subscribe-time check lands in the second
  one; the first already skips disallowed rows at send time.
- **Redirects.** A `requests.Session` subclass forces `allow_redirects=False`
  on every request. `max_redirects = 0` is not set: requests then raises
  `TooManyRedirects` on any 3xx even with redirects off, because it
  precomputes the next hop. A 3xx now surfaces as an ordinary failed push.
- **Proxies.** `trust_env = False` is set only on pinned UnifiedPush sessions.
  Browser and relay sends still honour `HTTPS_PROXY`, so installs that reach FCM
  through a proxy keep working.
- **Forcing the byte budget.** With the 120 and 300 code-point caps, title plus
  body can never exceed 1,680 bytes (4 bytes per code point at most), so the
  plan's example (under 300 characters, over 2,048 bytes) cannot happen with job
  links. The test forces truncation with a 506-character link and a tag of 128
  emoji. Tags are bounded by length only, as planned, so they may be non-ASCII.
- **Link fallback.** Besides the planned rules, links starting with `//` or
  containing a backslash fall back to `/`, matching `safePath` in
  `public/push-sw.js`.
- **Text clean-up.** Control characters other than whitespace are removed from
  title and body, and the title's whitespace is collapsed like the body's.
  Trailing whitespace is trimmed before the ellipsis, as before.
- **IP literals and purity.** IP literals are caught without DNS: brackets and
  colons are refused, and a numeric or `0x` last label is refused (this covers
  `127.1` and `0x7f.1`, which `inet_aton` also accepts). `classify_endpoint`,
  `relay_origins` and `unifiedpush_origins` do no network or key work. Origin
  lists are parsed once per distinct value, so a bad entry is warned about
  once, not on every send.
- **Stored endpoint.** The row keeps the endpoint exactly as the browser sent
  it, so `/api/push/unsubscribe` (which sends the browser's endpoint) still
  matches. Sends use the normalized URL.
- **Frontend test loading.** `lib/push.ts` imports `./api.ts` instead of
  `@/lib/api` so `node --test` can load it; `api.ts` is unchanged.
  `push.test.ts` is not in `tsconfig.test.json`: under that config `api.ts`'s
  `import('@/types')` does not resolve, so the test is run but not
  type-checked in CI.
- **Localization scope.** Only the three new error messages ship in English and
  Hebrew. The rest of the notifications card and the errors `lib/push.ts`
  throws were English-only before and stay that way.
- **Route compatibility.** Success is unchanged (`200 {"status":"subscribed"}`).
  The old 400 body was the prose `"Invalid subscription"`; it is now the code
  `invalid_subscription`. Nothing else reads it: the PWA showed it raw, and
  neither mobile client calls the push API.
- **pywebpush range.** `pywebpush>=2.5,<3`; 2.5.0's `webpush()` takes
  `requests_session`.

### After review (2026-12-02)

- A lone surrogate in a recipe name made `_fit_payload` raise on the job's thread, failing a job that should wait for approval. `_squash` now drops `Cs` as well as `Cc`, and `notify_user` catches any error building the payload, logs it and returns.
- The link and tag must be printable. A tab or newline in a link (`/\t/evil.example`) falls back to `/`, and a tag with control characters or a lone surrogate falls back to the default tag.
- An invalid `PUSH_RELAY_ORIGINS` or `UNIFIEDPUSH_ORIGINS` entry is logged by its position, not its text, because it can contain credentials or a token.
- An origin listed in both `PUSH_RELAY_ORIGINS` and `UNIFIEDPUSH_ORIGINS` is used only as a relay, with a warning.
- Connection and TLS errors from `requests` are logged as the exception's class name only. Their messages carry the full endpoint URL and token.
- The README now says pinned UnifiedPush sends ignore `HTTPS_PROXY` and `REQUESTS_CA_BUNDLE`. `.env.example` lists the three new variables.
- The `invalid_subscription` message now asks the user to turn notifications on again, since the rollback has already turned them off.
- New tests cover: compact separators, the 120-character title cap, trimming at the cut, IP and local names in origin lists, and the lone-surrogate approval flow.
- Not fixed here: the endpoint upsert at `ui/database.py:1672` can still move a subscription to another user. That file belongs to an in-flight card, so it needs its own issue.
- Still open: at the first commit, the README already says the policy is checked when a browser subscribes, but that check only lands in the second. The first PR's body has to say so.
