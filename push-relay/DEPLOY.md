# Deploying the push relay

Production runs the relay as its own Portainer stack,
`pick-a-recipe-push-relay`, on srv2 (Portainer endpoint 4, Docker host
192.168.127.252, port 5130). The public origin is `https://push.pickel.me`:

```text
client → Cloudflare → cloudflared tunnel → nginx-proxy-manager (srv1) → relay (srv2:5130)
```

After the one-time setup below, every green push to main runs
`.github/workflows/deploy-relay.yml`. It publishes
`pickeld/pick-a-recipe-push-relay` (`:latest` and `:<commit sha>`, amd64 and
arm64) and updates the stack with the new image, keeping the stack's env. A
stack that doesn't exist on endpoint 4 yet, or is stopped, is skipped with a
notice. The workflow never creates or deletes a stack.

Secrets come from OpenBao and go only into the stack's env in Portainer:

| Setting | Source |
|---|---|
| `RELAY_SEAL_KEYS` | `op://homelab/push-relay/seal_keys` |
| `FCM_SERVICE_ACCOUNT_JSON` | `op://homelab/push-relay/fcm_service_account`, compacted to one line |
| `FCM_PROJECT_ID` | `project_id` from the same service account JSON |

`portainer/push-relay-stack.yml` sets the rest: `RELAY_ORIGIN=https://push.pickel.me`,
`ALLOWED_APP_IDS=com.pickel.pickarecipe`, `TRUSTED_PROXY_COUNT=2`,
`TRUSTED_PROXY_IPS=192.168.127.251`, `REQUIRE_TOKEN_PROOF=off` and the built-in rate limits. A stack env
entry with the same name overrides any of them.

## Proxy count

`TRUSTED_PROXY_COUNT=2` is right for this chain, and only for it:

1. Cloudflare's edge appends the address it received the request from to
   `X-Forwarded-For`, after anything the client sent itself.
2. cloudflared passes the header on unchanged.
3. nginx-proxy-manager appends its peer, the cloudflared address
   (`$proxy_add_x_forwarded_for`).
4. The relay's peer is nginx-proxy-manager, 192.168.127.251.

The relay therefore sees `X-Forwarded-For: [<anything the client sent>, ]<client>, <cloudflared>`
and takes the second entry from the right: the client as Cloudflare saw it.
Entries a client forges sit further left and are ignored. With 1, every caller
would share cloudflared's rate-limit bucket; with 3, a caller could pick its
own address by sending the header. Recount when a hop is added or removed.

The relay reads the header only when the direct peer is in
`TRUSTED_PROXY_IPS`. A LAN caller that connects to port 5130 directly has its
header ignored and is limited by its own address. A LAN caller that goes to
nginx-proxy-manager directly would still be trusted, so the proxy host only
admits cloudflared (step 2).

## The runbook shell

Run every block below in a throwaway shell, from an up-to-date checkout of
main, with `curl`, `jq`, `openssl`, `gh` and a signed-in `op`. If any command
fails, the shell exits and the rest doesn't run. Secrets go only into files in
a private temporary directory, which is removed on exit. They never appear on a
command line or on screen. Don't add `set -x`.

Pin Portainer's TLS key first. Run this from the LAN, once, and again whenever
Portainer's certificate key changes:

```bash
openssl s_client -connect 192.168.127.251:7441 </dev/null 2>/dev/null \
  | openssl x509 -pubkey -noout \
  | openssl pkey -pubin -outform der \
  | openssl dgst -sha256 -binary | openssl enc -base64
```

Then start the shell:

```bash
bash
set -euo pipefail; shopt -s inherit_errexit; umask 077
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
PORTAINER_URL=https://192.168.127.251:7441          # the PORTAINER_URL deploy secret
PORTAINER_PIN='sha256//<base64 from the command above>'
STACK=pick-a-recipe-push-relay ENDPOINT=4
read -rsp 'Portainer API key: ' key; echo
[[ -n $key ]]
printf 'X-API-Key: %s\nContent-Type: application/json\n' "$key" > "$work/headers"; unset key

portainer() {  # portainer METHOD PATH [BODY_FILE]; the body lands in $work/response
  local args=(-sS -k --pinnedpubkey "$PORTAINER_PIN" --connect-timeout 10 --max-time 300
    -H "@$work/headers" -o "$work/response" -w '%{http_code}' -X "$1" "$PORTAINER_URL/api$2")
  [[ -z ${3:-} ]] || args+=(--data-binary "@$3")
  local status; status=$(curl "${args[@]}") || true
  [[ $status == 2?? ]] || { echo "Portainer answered HTTP ${status:-000}" >&2; return 1; }
}
stack_id() {  # the relay stack's ID on endpoint 4, or nothing
  portainer GET /stacks
  jq -r --arg n "$STACK" --argjson ep "$ENDPOINT" '.[] | select(.Name == $n and .EndpointId == $ep) | .Id' "$work/response"
}
same() { cmp -s <(tr -d '\n' < "$1") <(tr -d '\n' < "$2"); }
```

`-k` skips the CA check because Portainer's certificate is self-signed. The
pin still has to match, or curl stops before it sends anything.

## 1. Create the stack (once)

The image must exist first: merge to main and let `Build & Deploy push relay`
finish.

```bash
op read op://homelab/push-relay/seal_keys > "$work/seal"
op read op://homelab/push-relay/fcm_service_account > "$work/fcm.json"
test -s "$work/seal"
jq -e '.type == "service_account" and (.project_id | type == "string")' "$work/fcm.json" > /dev/null
id=$(stack_id)
if [[ -n $id ]]; then echo "Stack $STACK already exists (ID $id): see Change a stack env value" >&2; exit 1; fi

jq -n --arg name "$STACK" --rawfile compose portainer/push-relay-stack.yml \
  --rawfile seal "$work/seal" --slurpfile fcm "$work/fcm.json" \
  '{name: $name, stackFileContent: $compose, env: [
     {name: "RELAY_SEAL_KEYS", value: ($seal | rtrimstr("\n"))},
     {name: "FCM_PROJECT_ID", value: $fcm[0].project_id},
     {name: "FCM_SERVICE_ACCOUNT_JSON", value: ($fcm[0] | tojson)}]}' > "$work/payload"
portainer POST "/stacks/create/standalone/string?endpointId=$ENDPOINT" "$work/payload"
jq '{Id, Name, EndpointId, Status}' "$work/response"
rm -f "$work/seal" "$work/fcm.json" "$work/payload" "$work/response"
```

Only those four fields print, because a stack object carries its env values.
If Firebase lives in a different Google Cloud project than the service
account, replace `$fcm[0].project_id` with the Firebase project ID.

Check it on the LAN before it goes public:

```bash
curl -fsS http://192.168.127.252:5130/healthz   # {"status":"ok"}
```

A missing or invalid setting stops the relay at startup, so the container
restarts in a loop instead. Its log (Portainer → Containers →
`pick-a-recipe-push-relay` → Logs) names the setting, never the value.

## 2. nginx-proxy-manager proxy host (srv1)

First, Access Lists → Add Access List, named `cloudflared only`: under Access,
allow cloudflared's source address as nginx-proxy-manager sees it, then deny
all. This is what keeps a LAN client from reaching the relay through the
trusted proxy with a forged `X-Forwarded-For`.

Then Hosts → Proxy Hosts → Add Proxy Host:

- **Details:** domain `push.pickel.me`; scheme `http`; forward hostname
  `192.168.127.252`; forward port `5130`; **Block Common Exploits** on;
  websockets off; access list `cloudflared only`.
- **SSL:** the `*.pickel.me` wildcard certificate; **Force SSL** on; HTTP/2 on.
- **Advanced:**

  ```nginx
  access_log off;
  ```

  Every `/push/<id>` path is a capability: anyone holding it can push to that
  device, so the access log must never record it. `access_log off` cancels the
  host's own access log. nginx's error log still quotes the request line when
  the relay is down or times out, and the advanced config can't turn it off
  (a second `error_log` adds a log, it doesn't replace one). Treat this host's
  `proxy-host-<N>_error.log` on srv1 as sensitive.

## 3. Cloudflare DNS

Add `push.pickel.me` to the existing tunnel the same way as the app's own host:

- a `CNAME` record `push` → `<tunnel-id>.cfargotunnel.com`, **proxied** (orange
  cloud). A public hostname added to the tunnel in Zero Trust creates this
  record for you.
- if the tunnel's ingress lists hosts one by one, add `push.pickel.me` pointing
  at the same nginx-proxy-manager service as the app's host.

## 4. Check it from outside

```bash
curl -fsS https://push.pickel.me/healthz   # {"status":"ok"}
```

Then check the proxy count. `/register` allows a burst of 5 per caller, so the
sixth of these must answer `429` even though each one forges a different
address:

```bash
for i in 1 2 3 4 5 6; do
  curl -s -o /dev/null -w '%{http_code}\n' -X POST https://push.pickel.me/register \
    -H 'Content-Type: application/json' -H "X-Forwarded-For: 203.0.113.$i" -d '{}'
done
```

Six `400`s mean the relay trusts the forged entry: lower
`TRUSTED_PROXY_COUNT`. Within the same minute, from srv1, run one direct
request:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://192.168.127.252:5130/register \
  -H 'Content-Type: application/json' -d '{}'
```

`400` means the relay told you and nginx-proxy-manager apart. `429` means it
saw every request as coming from one peer: check that `TRUSTED_PROXY_IPS` is
the address nginx-proxy-manager's requests arrive from. Docker's userland proxy
can replace it with a bridge address. These checks spend only those callers'
`/register` buckets, for a minute.

## 5. Turn on push in the app server

Only after step 4 passes. `deploy.yml` rewrites the `pick-a-recipe` stack env
from the `STACK_ENV_LOCAL` repository secret on every deploy, so a change made
only in Portainer is lost on the next merge:

1. Add `PUSH_RELAY_ORIGINS=https://push.pickel.me` to the `STACK_ENV_LOCAL`
   secret. The origin becomes public: the handshake lists it to anyone
   (README, "Public metadata").
2. Run `Build & Deploy` from the Actions tab (workflow_dispatch, `sha` empty).
3. Check the handshake the apps read:

   ```bash
   curl -fsS https://recipes.pickel.me/api/app/handshake \
     | jq '{push_relay: .features.push_relay, unifiedpush: .features.unifiedpush, push_relay_origins}'
   # {"push_relay": true, "unifiedpush": false, "push_relay_origins": ["https://push.pickel.me"]}
   ```

UnifiedPush stays off: `portainer/stack.yml` doesn't pass `PUSH_UNIFIEDPUSH`
or `UNIFIEDPUSH_ORIGINS` to the app. To turn relay push off again, remove the
line and redeploy. Stored relay subscriptions are skipped, not deleted.

## 6. Device canary

Production allows only the release app: `ALLOWED_APP_IDS=com.pickel.pickarecipe`
(owner decision, 2026-12-03). A debug build registers as
`com.pickel.pickarecipe.debug` (`applicationIdSuffix` in
`mobile/android/app/build.gradle.kts`), and the relay refuses it. Never leave
`.debug` in production.

Test with the release app ID. Use a release build, or a debug build with the
suffix removed in your local checkout only (never commit that). Install it on
a test device; uninstall any copy signed with another key first. This also
matches the Firebase Android app, which is registered for the release ID only.

If a `.debug` build has to be tested against production, allow it only for the
canary. In the runbook shell, stop the relay deploys as in "Change a stack env
value" (`gh workflow disable` and the check after it), then add the override:

```bash
name=ALLOWED_APP_IDS
id=$(stack_id); [[ -n $id ]]
portainer GET "/stacks/$id"; mv "$work/response" "$work/stack.json"
jq --arg n "$name" --rawfile compose portainer/push-relay-stack.yml \
  '{stackFileContent: $compose, pullImage: false, prune: false,
    env: ((.Env | map(select(.name != $n)))
          + [{name: $n, value: "com.pickel.pickarecipe,com.pickel.pickarecipe.debug"}])}' \
  "$work/stack.json" > "$work/payload"
portainer PUT "/stacks/$id?endpointId=$ENDPOINT" "$work/payload"
curl -fsS http://192.168.127.252:5130/healthz
```

Keep the relay deploys disabled while the override is in place. Run the
canary, then remove the entry again, so the compose default (release only)
applies:

```bash
portainer GET "/stacks/$id"; mv "$work/response" "$work/stack.json"
jq --arg n "$name" --rawfile compose portainer/push-relay-stack.yml \
  '{stackFileContent: $compose, pullImage: false, prune: false,
    env: (.Env | map(select(.name != $n)))}' "$work/stack.json" > "$work/payload"
portainer PUT "/stacks/$id?endpointId=$ENDPOINT" "$work/payload"
portainer GET "/stacks/$id"
jq -e --arg n "$name" 'all(.Env[]; .name != $n)' "$work/response" > /dev/null
rm -f "$work/stack.json" "$work/payload" "$work/response"
curl -fsS http://192.168.127.252:5130/healthz
gh workflow enable deploy-relay.yml
```

Subscriptions that the `.debug` build registered during the canary stop
working once the override is gone: the relay answers their pushes
`403 app_not_allowed`, and the app server keeps such subscriptions (it deletes
only on 404 or 410). Before the removal, while that build is still signed in,
turn its notifications off, so it unsubscribes and the server drops the row.
Signing out alone is not enough on builds without the P2-9 sign-out
unsubscribe.

## Change a stack env value

A relay deploy reads the stack's env and writes it back with the update. If it
reads before your change and writes after it, it puts the old value back. For
`RELAY_SEAL_KEYS` that is how push breaks silently. Endpoints sealed under the
new key in the meantime carry a key ID the relay no longer knows. The relay
answers them `404 unknown_endpoint`, the app server deletes every subscription
that gets a 404, and those devices lose push until the app registers again.
So stop the relay deploys first, and check what Portainer stored afterwards.

```bash
gh workflow disable deploy-relay.yml
[[ $(gh run list --workflow deploy-relay.yml --json status -q '[.[] | select(.status != "completed")] | length') == 0 ]]
```

If the check fails, a run is still going: wait for it to finish, then run the
check again. Then put the new value in `$work/value` and set it:

```bash
name=RELAY_SEAL_KEYS
op read op://homelab/push-relay/seal_keys > "$work/value"
# For a new FCM key instead:
#   name=FCM_SERVICE_ACCOUNT_JSON
#   op read op://homelab/push-relay/fcm_service_account | jq -c . > "$work/value"
test -s "$work/value"
id=$(stack_id); [[ -n $id ]]
portainer GET "/stacks/$id"; mv "$work/response" "$work/stack.json"
jq -e --arg n "$name" 'any(.Env[]; .name == $n)' "$work/stack.json" > /dev/null

jq --arg n "$name" --rawfile compose portainer/push-relay-stack.yml --rawfile value "$work/value" \
  '{stackFileContent: $compose, pullImage: false, prune: false,
    env: (.Env | map(if .name == $n then .value = ($value | rtrimstr("\n")) else . end))}' \
  "$work/stack.json" > "$work/payload"
portainer PUT "/stacks/$id?endpointId=$ENDPOINT" "$work/payload"

portainer GET "/stacks/$id"
jq -r --arg n "$name" '.Env[] | select(.name == $n) | .value' "$work/response" > "$work/stored"
if same "$work/stored" "$work/value"; then echo "$name is stored as intended"; else echo "$name differs from what was sent" >&2; exit 1; fi
rm -f "$work/value" "$work/stack.json" "$work/payload" "$work/response" "$work/stored"
curl -fsS http://192.168.127.252:5130/healthz
gh workflow enable deploy-relay.yml
```

## Rotate the seal keys

`RELAY_SEAL_KEYS` is `kid:<base64>` entries separated by commas. Key IDs are 1
to 16 letters or digits, and keys are 32, 48 or 64 random bytes. The first key
seals new endpoints, and every listed key opens existing ones. This makes a new
32-byte key straight into a private file, puts it in front of the current list
and saves that to OpenBao. Only the new key ID prints:

```bash
op read op://homelab/push-relay/seal_keys > "$work/seal.old"
test -s "$work/seal.old"
python3 - "$work/seal.old" "$work/seal.new" <<'PY'
import base64, re, secrets, sys
old = open(sys.argv[1]).read().strip()
kids = [entry.split(':', 1)[0].strip() for entry in old.split(',')]
kid = 'k%d' % (1 + max((int(k[1:]) for k in kids if re.fullmatch(r'k[0-9]+', k)), default=0))
assert kid not in kids
with open(sys.argv[2], 'w') as f:
    f.write(f'{kid}:{base64.b64encode(secrets.token_bytes(32)).decode()},{old}\n')
print('new key id:', kid)
PY
op save op://homelab/push-relay/seal_keys --from-file "$work/seal.new"
op read op://homelab/push-relay/seal_keys > "$work/seal.saved"
same "$work/seal.saved" "$work/seal.new"
rm -f "$work/seal.old" "$work/seal.new" "$work/seal.saved"
```

Then apply it with "Change a stack env value" above, which disables the relay
deploys first and re-enables them at the end.

Keep every old key in the list. Removing one, or changing `RELAY_ORIGIN`,
turns every endpoint sealed under it into `404 unknown_endpoint`, with the
same result as above. Drop a key only if it leaked, knowing that the devices
sealed under it lose push until the app registers again.

## Roll back

Run `Build & Deploy push relay` from the Actions tab with `sha` set to an
earlier commit on main. Nothing is rebuilt: the run moves `:latest` to the
image published for that commit and updates the stack with it. The deploy
uses main's `scripts/portainer-deploy.sh` and `portainer/push-relay-stack.yml`,
not that commit's. If that commit has no published relay image, the run fails
and `:latest` stays where it was. The app rolls back separately, through
`Build & Deploy` (`deploy.yml`).
