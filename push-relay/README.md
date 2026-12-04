# Push relay

A blind Web Push relay for the native apps. A device registers its platform
token and the VAPID public key allowed to push to it, and gets back an opaque
`https://<relay>/push/<id>` endpoint. The main server sends ordinary
aes128gcm Web Push to that endpoint; the relay checks the VAPID signature and
hands the ciphertext, unread, to FCM. It keeps no database and holds no
decryption key. Design and decisions: `docs/plans/p2-8-push-relay-core.md`.

Production: `https://push.pickel.me`, a Portainer stack on srv2. Setup,
proxy, DNS and key rotation: [DEPLOY.md](DEPLOY.md). APNs is deferred with iOS
(owner decision 2026-12-02), so the `apns` platform is always off and
registering an APNs token answers `503 platform_unavailable`.

## Run

```bash
docker build -t pick-a-recipe-push-relay push-relay
docker run --env-file relay.env -v /run/secrets/fcm_service_account.json:/run/secrets/fcm.json:ro \
  -p 127.0.0.1:8080:8080 pick-a-recipe-push-relay
```

The container runs as UID 10001, so give the key file to that user and to no
one else: `sudo chown 10001:10001 /run/secrets/fcm_service_account.json &&
sudo chmod 0400 /run/secrets/fcm_service_account.json`. Never make it
world-readable to get the container started; `:ro` stops writes, not reads.
Where a file is awkward to place, as in a Portainer stack, pass the key's
content in `FCM_SERVICE_ACCOUNT_JSON` instead.

The image runs as a non-root user: one gunicorn worker with 8 threads on port
8080, access log off, healthcheck on `GET /healthz`. Dependencies install from
`requirements.lock` with `--require-hashes`. After changing
`requirements.txt`, regenerate the lock with the command at its top.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `RELAY_ORIGIN` | required | Canonical public origin, `https://<relay-domain>`, port 443, no path. VAPID `aud` must equal it. |
| `RELAY_SEAL_KEYS` | required | `k2:<base64>,k1:<base64>`, 32/48/64-byte keys. The first seals new endpoints, all open. Secret: `op://homelab/push-relay/seal_keys`. |
| `ALLOWED_APP_IDS` | required | Comma-separated app IDs that may register. |
| `TRUSTED_PROXY_COUNT` | `0` | Number of proxies in front of the relay whose `X-Forwarded-For` entry is trusted. |
| `TRUSTED_PROXY_IPS` | unset | Comma-separated IPs or CIDRs of the proxy that connects to the relay. Required with `TRUSTED_PROXY_COUNT`. A request from any other peer has its `X-Forwarded-For` ignored and counts as the peer. |
| `FCM_PROJECT_ID` | unset | Firebase project ID. Set together with one of the next two, or none of them (FCM off). |
| `FCM_SERVICE_ACCOUNT_FILE` | unset | Path to the service account JSON key, mounted read-only. Secret: `op://homelab/push-relay/fcm_service_account`. |
| `FCM_SERVICE_ACCOUNT_JSON` | unset | The same key's JSON content, on one line, for hosts that pass secrets as env. Setting it and `FCM_SERVICE_ACCOUNT_FILE` together stops the relay at startup. |
| `RATE_SOURCE_PER_MINUTE`, `RATE_SOURCE_BURST` | 60, 30 | Per IPv4 address or IPv6 /64, every route but `/healthz`. |
| `RATE_SOURCE_48_PER_MINUTE`, `RATE_SOURCE_48_BURST` | 300, 120 | Per IPv6 /48, every route but `/healthz`. |
| `RATE_REGISTER_PER_MINUTE`, `RATE_REGISTER_BURST` | 10, 5 | Per source on `/register`. |
| `RATE_REGISTER_48_PER_MINUTE`, `RATE_REGISTER_48_BURST` | 30, 15 | Per IPv6 /48 on `/register`. |
| `RATE_PUSH_VAPID_PER_HOUR`, `RATE_PUSH_VAPID_BURST` | 1000, 30 | Per verified VAPID key. |
| `RATE_PUSH_DEVICE_PER_MINUTE`, `RATE_PUSH_DEVICE_BURST` | 30, 10 | Per device. |
| `RATE_PUSH_VAPID_PER_DAY` | 10000 | Per verified VAPID key in any 24 hours. |
| `RATE_PUSH_DEVICE_PER_DAY` | 500 | Per device in any 24 hours, across every VAPID key bound to it. |
| `RATE_PUSH_GLOBAL_PER_DAY` | 200000 | Sends FCM accepted, for the whole relay, in any 24 hours. |
| `RATE_FCM_PER_MINUTE`, `RATE_FCM_BURST` | 6000, 600 | FCM quota breaker, shared by every send. |
| `RATE_CHALLENGE_DEVICE_PER_HOUR`, `RATE_CHALLENGE_DEVICE_BURST` | 6, 3 | Per device on `/register/challenge`. |
| `REQUIRE_TOKEN_PROOF` | `off` | `on` refuses `/register` without a token proof. Keep it off until the app ships the proof flow: see "Token ownership proof". |

Keep secrets in OpenBao (through `op`) and put only `op://` references in compose files or
`relay.env` templates, never values. A missing, partial or invalid setting
stops the relay at startup with a message that names the setting, not its
value.

## Operating rules

- **Proxy.** Serve the relay only behind the TLS proxy, and make the container
  unreachable any other way (bind to localhost, an internal network, or a LAN
  port nothing forwards from outside, as in production).
  `TRUSTED_PROXY_COUNT` must equal the real number of proxies: too low and
  every caller shares the proxy's rate-limit bucket; too high and callers can
  forge their address with `X-Forwarded-For`. `TRUSTED_PROXY_IPS` must be the
  address the last proxy connects from, so a caller that reaches the port
  directly cannot forge the header at all.
- **Ingress logs.** The request path is the sealed endpoint ID and the body is
  the push. The proxy must not log paths, query strings or bodies for this
  host.
- **Limits are per process.** Every bucket lives in memory and resets on
  restart. Run exactly one replica with one worker; more would multiply every
  limit.
- **Quotas.** See "Send quotas" below. Size the shared caps well above
  normal total traffic; when one trips, senders get `429` with `Retry-After`.
- **Seal keys and origin.** Removing a seal key or changing `RELAY_ORIGIN`
  makes every endpoint sealed under it answer `404 unknown_endpoint`, and Web
  Push senders delete subscriptions on 404. To rotate, put the new key first
  and keep every old key in the list.
- **Clock.** VAPID tokens carry `exp`, and Google token assertions carry
  `iat`/`exp`. Keep the host clock synced with NTP.
- **Before public launch.** Turn `REQUIRE_TOKEN_PROOF` on once the app sends
  proofs. Until then registering does not prove the caller owns the provider
  token, and the per-device bucket is shared by every VAPID key bound to the
  device.

## Send quotas

A verified, bound push passes these in order. The first that refuses answers
`429 {"error": "rate_limited"}` with `Retry-After` in whole seconds, and the
ones after it spend nothing:

| Check | Default | Key | Spent |
|---|---|---|---|
| Provider hold | FCM's `Retry-After` | device | set when FCM answers `429` for a send or challenge to the device |
| `RATE_PUSH_VAPID_*` | 1000/hour, burst 30 | VAPID key | on every push that reaches it |
| `RATE_PUSH_VAPID_PER_DAY` | 10000 per 24 h | VAPID key | same |
| `RATE_PUSH_DEVICE_*` | 30/minute, burst 10 | device | same |
| `RATE_PUSH_DEVICE_PER_DAY` | 500 per 24 h | device | same |
| `RATE_PUSH_GLOBAL_PER_DAY` | 200000 per 24 h | whole relay | checked here, spent only after FCM accepts the send |
| `RATE_FCM_*` breaker | 6000/minute, burst 600 | whole relay | right before the FCM request |

A daily cap is a token bucket whose burst is the whole day: it refills one
send every 86400/N seconds, so a device at 500 waits about 173 s for its next
push. The two relay-wide caps cannot be drained with made-up tokens: the
global cap counts only accepted sends, and the breaker is reached only after
the per-key and per-device checks. FCM's own limits sit above these: about
240 messages a minute and 5,000 an hour to one device, and 600,000 a minute
per project. The provider hold covers the rest: once FCM throttles a device,
the relay stops sending to it until FCM's `Retry-After` (at most an hour),
without holding any other device, so one hostile sender can't stop everyone's
pushes by provoking a `429`. Holds and buckets live in memory and reset on
restart.

The app server treats a `429` like any failed send: it logs it and drops that
notification, without deleting the subscription.

## Public metadata

The relay origins in the app server's `PUSH_RELAY_ORIGINS` are published, to
anyone and without sign-in, as `push_relay_origins` in
`GET /api/app/handshake`. Treat a relay's hostname as public: don't put
anything secret or internal in it, and don't count on it staying unknown
(the relay is already public through DNS and TLS certificate logs). What the
relay protects is the sealed endpoint IDs, the seal keys and the FCM service
account, never its name.

## FCM delivery

Each push becomes an FCM HTTP v1 data message: `data.p` is the unpadded
base64url ciphertext, `android.ttl` is the Web Push `TTL`, and a `Topic`
becomes a `collapse_key` hashed from the device, the sender's VAPID key and
the topic, so the raw topic never reaches FCM and senders cannot collapse each
other's messages. FCM keeps at most four collapse keys per device at a time.

Only `Urgency: high` maps to `priority: HIGH`. Other pushes go out as
`NORMAL`, which Android may hold back while the device is in Doze or the app
is in a restricted standby bucket. FCM allows 4,096 bytes of data, so
ciphertext above 3,071 bytes is refused with `413` before sending.

FCM answers map to the relay's response: `UNREGISTERED`, or an invalid
argument on `message.token`, is `410` (the sender deletes the subscription);
other 4xx answers, including `SENDER_ID_MISMATCH` and auth failures, are
`502`; `429` passes `Retry-After` on; 5xx, timeouts and network errors are
`503`. The relay does not retry or follow redirects. Logs carry the status and
FCM error code only.

## Token ownership proof

Without a proof, anyone who learns a device's FCM token can register their own
VAPID key for it and push to that device: messages the app can't open and
drops, but they still wake the device, cost FCM quota, and spend the device's
push bucket, which the real server shares. `/register/challenge` closes that.
The relay sends a one-time nonce to the token in a silent FCM data message.
Only the app instance that owns the token receives it, so posting it back with
the registration proves control of the token.

The nonce is stateless: an expiry, 16 random bytes and an HMAC, keyed per
process, over them and the registration (platform, token, app ID, `env` and
VAPID key). It opens only that registration, for 300 s, once. A restart of the
relay invalidates every outstanding nonce. A proof is not sealed into the
endpoint: a proven registration gets the same endpoint as an unproven one, so
issued subscriptions keep working when the flag turns on.

What it does not cover: someone who already holds a token can still make the
relay send that device up to `RATE_CHALLENGE_DEVICE_*` silent challenges, and
by spending that bucket delay the device's next registration (never its
issued endpoints). A party that controls the app instance itself, such as a
rooted device, can of course register whatever it likes for its own token.

`REQUIRE_TOKEN_PROOF=off` (the default) keeps the old behaviour: `/register`
without a proof succeeds, and a proof that is sent is still checked. Turn it on
only when every app build still allowed by the handshake's `min_app_build`
sends proofs; older builds then get `403 proof_required` and lose relay push
until they update.

### Client contract

Both requests go to the relay origin the app pairs with, without the server's
Bearer token, as `Content-Type: application/json`, body at most 1 KiB.

1. Get the FCM token and the server's VAPID key as today. Arm a waiter for the
   challenge before sending anything (one at a time; registrations already run
   one by one).
2. `POST /register/challenge` with exactly the `/register` body:
   `{"platform": "fcm", "token": "<fcm token>", "vapid_key": "<base64url P-256>", "app_id": "<application id>"}`.

   | Answer | Meaning and what the app does |
   |---|---|
   | `202 {"expires_in": 300}` | A challenge is on its way. Wait for it. The nonce is never in this answer. |
   | `404 {"error": "not_found"}` | A relay older than this contract. Register without a proof. |
   | `410 {"error": "token_unregistered"}` | FCM says the token is dead. Delete it (`FirebaseMessaging.deleteToken()`), get a new one, and start over once. |
   | `429 {"error": "rate_limited"}` + `Retry-After` | Per device (6 per hour, burst 3) or per source. Retry after that many seconds, not before. |
   | `400 invalid_registration`, `413 payload_too_large` | A bug in the body. Don't retry. |
   | `502 provider_rejected`, `503 provider_unavailable`, `503 platform_unavailable` | Retry later with the app's usual backoff. |

3. The device receives an FCM data message whose `data` is `{"c": "<nonce>"}`,
   with no `p` key, at high priority and a 300 s TTL. In
   `FirebaseMessagingService.onMessageReceived`, a message with `c` goes to the
   waiter and never shows a notification. With no waiter armed, drop it. The
   nonce is opaque: unpadded base64url, `[A-Za-z0-9_-]`, today 50 characters,
   never more than 128. Never log it. Wait at most 60 s; on timeout, fail the
   registration as a network failure and retry later (Doze can hold the
   message).
4. `POST /register` with the same four fields plus `"proof": "<nonce>"`, all
   strings, byte for byte the same values as the challenge.

   | Answer | Meaning and what the app does |
   |---|---|
   | `201 {"endpoint": "https://<relay>/push/<id>"}` | As today. |
   | `403 {"error": "invalid_proof"}` | The nonce is wrong, for another registration, already used, or from before a relay restart. Request a new challenge once. |
   | `403 {"error": "proof_expired"}` | Older than 300 s. Request a new challenge once. |
   | `403 {"error": "proof_required"}` | The relay requires a proof and none was sent. |
   | `400 invalid_registration` | The `proof` is not 1 to 128 base64url characters, or the body is wrong. |

   Every other answer is as before: `429` with `Retry-After`, `503
   platform_unavailable`.

The flow runs for every relay registration: turning push on, and a new FCM
token (`onNewToken`).
