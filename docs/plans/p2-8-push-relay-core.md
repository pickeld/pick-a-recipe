# P2-8 implementation plan

Build the relay and server changes independently. Keep the relay out of production, and advertise it only after P0-6 lands. Use stateless, VAPID-bound endpoints for the relay; ship admin-listed UnifiedPush origins behind a default-off switch; and cap the server's serialized push payload at 2,048 UTF-8 bytes. No live credentials, new routes in the PWA, or bridge changes are needed.

| PR | Scope | Order | Changed lines |
|---|---|---|---:|
| 1 — `chore(relay): add blind Web Push core` | Routes, VAPID, sealed IDs, rate limits, fake-sender tests | Can run in parallel with PR 3 | ~520–580 |
| 2 — `chore(relay): add provider adapters and image` | FCM/APNs, Dockerfile, operator docs | After PR 1; independent of PR 3 | ~470–570 |
| 3 — `fix(push): allow-list destinations and bound payload size` | Main server, browser rollback, localization, tests | Independent of PRs 1–2 and P0-6 | ~470–580 |
| 4 — `feat(push): advertise configured push transports` | Handshake only; plan now, implement later | After PR 3 and P0-6 merge | <150 |

Release CI (.github/workflows/release.yml:165) skips a tag when the unreleased range is housekeeping-only; it does not prevent the existing production deploy (deploy.yml:38) from building the main app. Keep Server tests, Web UI, and Android app unchanged as required checks.

## PR 1 — Relay core

Add push-relay/relay.py with `create_app(config: RelayConfig, senders: Mapping[str, Sender])` and an injected sender interface, `send(device: Registration, ciphertext: bytes, options: PushOptions) -> None`, with typed delivery errors. Put the VAPID parser and endpoint codec in push-relay/security.py, and the shared limiter in push-relay/limits.py. No runnable production entry point in this PR.

- `POST /register` takes `{"platform":"fcm|apns","token":"…","vapid_key":"…","app_id":"…","env":"production|sandbox"}`. Require `env` for APNs; reject it for FCM. Validate the JSON shape, bounded token format, app ID, and uncompressed P-256 public key. Return `201 {"endpoint":"https://…/push/<opaque-id>"}`, `400 invalid_registration`, `413 payload_too_large` above 1 KiB, or `503 platform_unavailable` if no sender is configured.
- Use deterministic AES-SIV (cryptography's AESSIV), not SQLite: seal platform, token, app ID, environment, and VAPID key fingerprint (sha256(k)[:16]) into a versioned base64url ID (e.g. "1" + kid + "." + b64url(AESSIV(...), aad "par-relay")). Identical registration under the same sealing key yields the same endpoint, matching the existing endpoint-keyed upsert. `RELAY_SEAL_KEYS` is a validated key ring ("k2:<b64>,k1:<b64>"): first key seals, all keys open. Rotation changes newly issued IDs; keep old keys during migration. `RELAY_ORIGIN` has no runtime default and must be a canonical HTTPS origin on 443. `ALLOWED_APP_IDS` defaults to empty, denying registration.
- `POST /push/<id>` accepts a single `Content-Encoding: aes128gcm`, required decimal `TTL`, and optional validated `Urgency` (very-low|low|normal|high) and `Topic` (≤32 base64url chars). Cap raw input at 4,096 bytes even without `Content-Length`. Check the RFC 8291 header and record shape without decrypting (86-byte header: salt 16, rs 4, idlen 1 = 65, keyid 65; body must be longer than header + 16-byte tag). Verify VAPID `Authorization: vapid t=<JWT>,k=<b64url 65-byte P-256 point>` using ES256 only via PyJWT (never py_vapid's verify; reject none/HS*), exact configured audience (== RELAY_ORIGIN), and an integer `exp` in the future and at most 24 hours away (~60 s skew). `sub` is optional per RFC 8292; validate it (mailto: or https:) when present. Compare the verified key to the sealed binding. Return `201` with an opaque message `Location` (/m/<random>) and applied `TTL` (cap: 28 days = 2,419,200 s); `400 invalid_push`, `401 vapid_required` with a `WWW-Authenticate: vapid` challenge, `403 invalid_vapid` or `vapid_key_mismatch`, `404 unknown_endpoint`, `413 payload_too_large`, `415 unsupported_encoding`, or `429 rate_limited` with `Retry-After`. Provider failures add `410`, `502`, and `503` in PR 2 (define the typed delivery errors now so the route maps them: DeadToken→410, Throttled→429, Transient→503, Permanent→502, TooLarge→413). `GET /healthz` is liveness only. Error bodies are JSON `{"error":"<code>"}`.
- Use bounded, thread-safe, in-memory token buckets. Start with global 120/minute (burst 30), registration 10/minute per trusted source IP (burst 5), push 30/minute per stable device fingerprint (burst 10), and 1,000/hour per verified VAPID key (burst 30). Run the global limit before expensive validation and configure overrides through documented `RATE_*` settings. Never trust arbitrary forwarded IP headers (use remote_addr; a TRUSTED_PROXY count setting is optional) or log tokens, endpoint paths, JWTs, bodies, or unfiltered upstream errors. Bound the bucket dict size (evict idle entries).

Add push-relay/tests/test_relay_core.py (split into more test_relay_*.py files if large) for exact success/error shapes, deterministic registration and rotation, tampering, malformed or oversized bodies, wrong signature/algorithm/audience/expiry/binding, throttling, byte-identical handoff to the fake sender, and that logs (caplog) never contain the token, id or JWT. Exercise real `pywebpush` (webpush() with a generated VAPID key and generated subscriber keys) through a Flask test-client adapter (a requests transport adapter that forwards to app.test_client()) with no network. Add pinned push-relay/requirements.txt and push-relay/requirements-dev.txt. Move the root .dockerignore exclusion into PR 1.

PR notes: Standalone, unserved core; reviewed iOS and Android impact, with no current client behavior change. No parity or api_level change. Owner input: none blocks the PR. Before public launch, require a registration abuse policy: a VAPID binding restricts sends to an issued endpoint but does not prove that the caller owns the provider token. A caller-supplied app ID is not device authentication.

## PR 2 — Provider adapters, image, and CI (context only)

providers.py with FcmSender/ApnsSender/build_senders, wsgi.py, httpx[http2], Dockerfile (non-root, python 3.11 slim, one gunicorn worker with threads), push-relay/.dockerignore and README. FCM data message `message.data.p` = unpadded base64url ciphertext; APNs body `{"aps":{"alert":{"loc-key":"PUSH_PLACEHOLDER"},"mutable-content":1},"p":"…"}`. 4,096-byte provider limits after wrapping → 413.

## PR 3 — Server policy and payload budget (context only)

ui/push.py classify_endpoint + PUSH_RELAY_ORIGINS (default None) + admin-listed UNIFIEDPUSH_ORIGINS behind PUSH_UNIFIEDPUSH=false; no-redirect session; 2,048-byte compact UTF-8 payload cap. Relay destinations must have a `/push/<opaque-id>` path — keep that URL shape.

## Validation

```
python3.11 -m venv .venv-push-relay
.venv-push-relay/bin/python -m pip install -r push-relay/requirements-dev.txt
.venv-push-relay/bin/python -m pytest push-relay/tests -q
```

The relay is compatible with the existing Web Push sender (pywebpush), not a full RFC 8030 service: no receipts or subscription-stream API.

## Changes from the plan

PR 1 as built, where it differs from or fills in the plan above:

- **Split.** PR 1 is three stacked PRs, because one was about 1,400 changed
  lines. PR 1a (`chore(relay): add registration and sealing`, about 640
  lines) has config, sealed IDs, `/healthz`, `/register`, JSON error handling
  and the CI step. PR 1b (`chore(relay): add per-source rate
  limits`) adds the limiter, the `RATE_*` and `TRUSTED_PROXY_COUNT` settings,
  the per-source limits on every route and the `/register` budgets. PR 1c
  (`chore(relay): accept VAPID-signed aes128gcm pushes`) adds VAPID, `/push`
  with its budgets, the delivery errors, and the push and pywebpush interop
  tests. Until 1c, `/push/<id>` is an unrouted path (JSON `404 not_found`).
  None of them is served anywhere.
- **CI.** The isolated relay test step in the "Server tests" job lands in PR 1a,
  not PR 2: a Python 3.11 venv from `push-relay/requirements-dev.txt`, then
  `python -m pytest push-relay/tests -q`. No new job, no paths filter.
- **Test layout.** `push-relay/tests/conftest.py` only puts `push-relay/` on
  `sys.path` and defines fixtures. Shared helpers live in `relay_kit.py`. 1a has
  `test_relay_register.py`, `test_relay_seal.py` and `test_relay_config.py`;
  1b adds `test_relay_limits.py`; 1c adds `test_relay_push.py`,
  `test_relay_webpush.py` and the push cases in `test_relay_limits.py`.
- **`ALLOWED_APP_IDS` is required.** The relay refuses to start with an empty
  list instead of starting and denying every registration.
- **Revocation by app ID.** An ID that opens but whose app ID is no longer in
  `ALLOWED_APP_IDS` gets `403 app_not_allowed`, never 404 or 410, so senders do
  not delete the subscription when an operator edits the list by mistake.
  `404 unknown_endpoint` is only for IDs that do not open. There is no
  `REVOKED_APP_IDS` list.
- **Removing a seal key or changing `RELAY_ORIGIN`.** Every endpoint sealed
  with a removed key, or under the old origin, returns `404 unknown_endpoint`,
  and senders delete subscriptions on 404.
- **Sealed IDs.** The AES-SIV associated data binds `par-relay`, the ID version,
  the key ID and `RELAY_ORIGIN`, so an ID from a relay with another origin does
  not open even with the same key, and an ID relabelled with another key ID
  does not open even when both IDs name the same key bytes. IDs are canonical
  after URL decoding: a percent-encoded spelling of the same characters is the
  same ID, but padded IDs and IDs whose last character differs only in unused
  bits are 404.
- **Token formats.** FCM `[A-Za-z0-9_:-]{32,512}`. APNs even-length hex, 64–200
  characters, lowercased before sealing so letter case does not change the
  endpoint.
- **Seal keys.** `RELAY_SEAL_KEYS` kids are `[A-Za-z0-9]{1,16}` and unique. Keys
  are base64 or base64url, 32, 48 or 64 bytes.
- **Bodies.** Both routes read the body in a loop until the limit plus one byte
  or end of stream, so a server that returns short reads cannot truncate a
  record. `/register` JSON nested deeply enough to raise `RecursionError` is
  `400 invalid_registration`.
- **Rate limits (1b, 1c).** Unlike the plan, there is no global budget at
  all. A global budget spent before validation lets junk from enough sources
  refuse everyone; one spent only after validation still lets 12–20 IPv4
  addresses or 2–3 IPv6 /48s refuse everyone with valid traffic they made
  themselves, because registering and signing with one's own VAPID key cost
  nothing (third review, probed). Registration is stateless (one P-256 decode
  and one AES-SIV seal, no storage, no provider call), so a shared cap there
  protects nothing. Every bucket is per caller instead. Every route except
  `/healthz` first spends a per-source bucket (`RATE_SOURCE_*`, 60/minute,
  burst 30) keyed on the IPv4 address or the IPv6 /64, then, for IPv6, a
  bucket for the /48 (`RATE_SOURCE_48_*`, 300/minute, burst 120), because one
  site can hold 65,536 /64s. IPv4-mapped (`::ffff:a.b.c.d`) and NAT64
  (`64:ff9b::/96`) addresses count as the IPv4 address they carry.
  `/register` then spends its own per-source pair (`RATE_REGISTER_*`,
  10/minute, burst 5; `RATE_REGISTER_48_*`, 30/minute, burst 15). `/push`
  spends a per-VAPID-key and a per-device bucket, only for verified, bound
  pushes; see the order below. A breaker for the provider's own quota belongs
  in PR 2, next to the sender: spent last, right before `send`, so each token
  is one real provider send, and sized well above normal total traffic. Each
  limiter holds at most 10,000 keys. Past that it first drops every bucket
  that has fully refilled, which carries no state, and only then the least
  recently used one, so a depleted bucket is evicted, and its source handed a
  fresh burst, only while every tracked bucket is still refilling. The clock
  is read under the lock.
- **Proxies (1b).** `TRUSTED_PROXY_COUNT` (default 0) applies werkzeug's
  `ProxyFix` for `X-Forwarded-For` only. A remote address that does not parse,
  such as a Unix socket's empty one, is keyed as `unknown` and logged at DEBUG,
  so all such requests share one bucket. PR 2 must therefore serve behind the
  proxy with `TRUSTED_PROXY_COUNT` set to the real number of proxies, and its
  README must say so.
- **Order of checks on `/push/<id>` (1c).** Per-source limits, size (413),
  endpoint (404), app ID (403 `app_not_allowed`), encoding (415), headers and
  record shape (400), VAPID (401/403), key binding (403), platform
  (`503 platform_unavailable` when no sender is configured for the device's
  platform), then the per-VAPID-key bucket and the per-device bucket. Only
  verified, bound pushes spend those two, so forged requests cannot drain
  them. The VAPID-key bucket goes first so a sender at its key limit spends
  no device tokens.
- **Per-device bucket.** It is shared by every VAPID key bound to the device,
  so a sender holding its own registration for a device's token can use up
  that device's allowance for the device's real server. The registration
  abuse policy required before launch must address this.
- **VAPID errors (1c).** A `vapid` scheme with a missing, empty or repeated `t`
  or `k`, a `t` not shaped like a JWT, or a `k` that is not a base64url P-256
  point is `401 vapid_required` with the challenge, like a missing header. A
  JWT-shaped `t` with a bad header or payload, or whose signature or claims
  fail, is `403 invalid_vapid`.
- **Header details (1c).** Repeated `TTL`, `Urgency` or `Topic` headers are
  rejected, including when the server joins them into one value (`TTL: 1, 2`).
  `TTL: 0` is accepted. `Urgency` must match exactly (lowercase). The record
  must also have `rs >= 18`, fit in a single record, and have a keyid starting
  with `0x04`. `Location` is a relative `/m/<random>` path.
- **Delivery error codes (1c).** `DeadToken` 410 `endpoint_gone`, `Throttled`
  429 `rate_limited` with `Retry-After` (clamped to a whole number of seconds
  from 1 to 3,600), `Transient` 503 `provider_unavailable`, `Permanent` 502
  `provider_rejected`, `TooLarge` 413 `payload_too_large`. Any other sender
  exception returns 503 `provider_unavailable` and logs only its type name.
- **Errors and logging.** Every HTTP error, including unrouted paths, 405 and
  500, has a JSON `{"error": ...}` body; slash merging is off, so `//register`
  is a JSON 404 rather than an HTML redirect, and the app has no static route.
  Refusals (rate limits, rejected registrations and pushes) log at DEBUG only.
  Flask's unhandled-exception log is replaced, because the default names the
  request path, which is the sealed endpoint: the relay logs the exception
  type and the traceback frames, never the message, path or body.
- **Carried into PR 2.** PR 2 stacks on 1c. Gunicorn's access log stays off,
  because it would log the sealed endpoint paths. The image builds from the
  `push-relay/` context. The operator docs warn that removing a seal key or
  changing `RELAY_ORIGIN` makes every existing ID 404, so senders delete those
  subscriptions, and explain `TRUSTED_PROXY_COUNT` (see Proxies). Also
  deferred to PR 2: fixed-size padding of sealed IDs, so the ID length does
  not reveal the token length, and a hashed lockfile for the relay's
  dependencies.

PR 2 as built:

- **FCM only.** iOS is parked (owner decision 2026-12-02), so there is no
  APNs sender and `apns` is always `503 platform_unavailable`. httpx without
  HTTP/2, since FCM does not need it.
- **Quota breaker.** `RATE_FCM_*` (6,000/minute, burst 600) is spent inside
  `FcmSender.send`, after the 4,096-byte data check and before the request,
  so a refused-as-too-large push spends nothing.
- **Collapse key.** Hashed from the device fingerprint, the VAPID key
  fingerprint and the Topic, so two senders bound to one device cannot
  replace each other's messages.
- **Sealed IDs** are padded to one plaintext size (700 bytes), so every ID
  has the same length for a given key ID.
- **Lockfile.** `push-relay/requirements.lock` from `uv pip compile
  --generate-hashes`; the image installs it with `--require-hashes`. CI
  builds the image in the Server tests job and never publishes it.

