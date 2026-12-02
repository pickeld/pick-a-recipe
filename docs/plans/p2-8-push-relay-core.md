# P2-8 implementation plan

Build the relay and server changes independently. Keep the relay out of production, and advertise it only after P0-6 lands. Use stateless, VAPID-bound endpoints for the relay; ship admin-listed UnifiedPush origins behind a default-off switch; and cap the server's serialized push payload at 2,048 UTF-8 bytes. No live credentials, new routes in the PWA, or bridge changes are needed.

| PR | Scope | Order | Changed lines |
|---|---|---|---:|
| 1 — `chore(relay): add blind Web Push core` | Routes, VAPID, sealed IDs, rate limits, fake-sender tests | Can run in parallel with PR 3 | ~520–580 |
| 2 — `chore(relay): add provider adapters and image` | FCM/APNs, Dockerfile, separate relay CI, operator docs | After PR 1; independent of PR 3 | ~470–570 |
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

providers.py with FcmSender/ApnsSender/build_senders, wsgi.py, httpx[http2], Dockerfile (non-root, python 3.11 slim, one gunicorn worker with threads), push-relay/.dockerignore, README, and an isolated relay test step in the "Server tests" CI job. FCM data message `message.data.p` = unpadded base64url ciphertext; APNs body `{"aps":{"alert":{"loc-key":"PUSH_PLACEHOLDER"},"mutable-content":1},"p":"…"}`. 4,096-byte provider limits after wrapping → 413.

## PR 3 — Server policy and payload budget (context only)

ui/push.py classify_endpoint + PUSH_RELAY_ORIGINS (default None) + admin-listed UNIFIEDPUSH_ORIGINS behind PUSH_UNIFIEDPUSH=false; no-redirect session; 2,048-byte compact UTF-8 payload cap. Relay destinations must have a `/push/<opaque-id>` path — keep that URL shape.

## Validation

```
python3.11 -m venv .venv-push-relay
.venv-push-relay/bin/python -m pip install -r push-relay/requirements-dev.txt
.venv-push-relay/bin/python -m pytest push-relay/tests -q
```

The relay is compatible with the existing Web Push sender (pywebpush), not a full RFC 8030 service: no receipts or subscription-stream API.
