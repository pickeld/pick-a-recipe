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
| `RATE_FCM_PER_MINUTE`, `RATE_FCM_BURST` | 6000, 600 | FCM quota breaker, shared by every send. |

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
- **Quota breaker.** `RATE_FCM_*` is the only bucket shared by all callers. It
  is spent last, after the size check and right before the FCM request, so a
  caller can only drain it with pushes that are actually delivered, which the
  per-VAPID-key and per-device limits already bound. Size it well above normal
  total traffic; when it trips, senders get `429` with `Retry-After`.
- **Seal keys and origin.** Removing a seal key or changing `RELAY_ORIGIN`
  makes every endpoint sealed under it answer `404 unknown_endpoint`, and Web
  Push senders delete subscriptions on 404. To rotate, put the new key first
  and keep every old key in the list.
- **Clock.** VAPID tokens carry `exp`, and Google token assertions carry
  `iat`/`exp`. Keep the host clock synced with NTP.
- **Before public launch.** A registration abuse policy is required: a VAPID
  binding limits who can send to an issued endpoint, but registering does not
  prove the caller owns the provider token, and the per-device bucket is shared
  by every VAPID key bound to the device.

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
