# P0-9: web session handoff for the native shells

## Goal

Native app WebViews use the existing Flask cookie session (API, images,
Socket.IO) without page JavaScript ever seeing a JWT. Native mints a one-time
code with its Bearer token; the WebView loads
`/auth/app-session?code=…&next=…`, which sets the cookie.

Ships as one PR: the first release that mints a WebView cookie must also
enforce its refresh-family liveness.

## Plan

1. **Persistence** (`ui/database.py`, `_migrate_schema`). Idempotent table
   `mobile_web_session_codes(code_hash TEXT PRIMARY KEY NOT NULL, family_id
   TEXT NOT NULL, user_id INTEGER NOT NULL, username TEXT NOT NULL, created_at
   INTEGER NOT NULL, expires_at INTEGER NOT NULL, used_at INTEGER)`. Integer
   Unix seconds. Index on `expires_at`, plus an index on `family_id` for unused
   rows. A cursor-based prune helper deletes rows with `expires_at <= now`; it
   runs in `init_db` before its final commit and inside the mint transaction.
   No replay grace.
2. **Liveness and exchange** (`ui/mobile_auth.py`).
   - Extract `family_account(username, family_id) -> {username, is_admin,
     user_id} | None` from `bearer_account`, sharing the query through an
     internal helper that takes an existing cursor. The Bearer identity shape
     is unchanged.
   - `mint_web_session_code(identity)`: under `_locked` (BEGIN IMMEDIATE)
     prune, recheck family liveness, cap unused codes at 5 per family. Over the
     cap, signal 429 with `Retry-After` = seconds until the earliest outstanding
     code expires; in-flight codes stay valid. Code =
     `secrets.token_urlsafe(32)`; only its sha256 hex is stored; `expires_at =
     created_at + 60`.
   - `redeem_web_session_code(code)`: read the clock after taking the write
     lock; require an unused, unexpired digest, a live family, and a current
     `users` row whose id and username match the stored account; mark used,
     commit, return the account. Concurrent redemptions have exactly one
     winner. Uses the module's patchable clock.
3. **Routes** (`ui/app.py`, mobile-auth block after `/api/mobile/me`).
   - `POST /api/mobile/web-session`: signing-config check first (503 like the
     other mobile routes), then `_bearer_identity_safe` directly (401 without a
     valid Bearer, even with a cookie). Returns `{code}` with
     `Cache-Control: no-store`.
   - `GET /auth/app-session`: check `login_throttle` key
     `f'{_client_ip()}|app-session'` before touching SQLite → 429 with a
     rounded-up `Retry-After`. Refused codes `record_failure` and redirect to
     `/login`. Success resets the counter; `_establish_session` replaces any
     existing session (even another user's); 302 to `_safe_next(next)`. Every
     outcome sends `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.
     Flask's implicit HEAD must not spend a code.
4. **Redirect and cookie identity** (`ui/app.py` identity helpers).
   - `_safe_next(raw)`, default `/`: reject anything not starting with a single
     `/`, a `//` prefix, backslashes, whitespace or control characters, parse
     errors, schemes, netlocs; block `/auth`, `/api`, `/socket.io`, `/logout` by
     path segment; check a decoded copy of the parsed path only to catch
     encoded aliases (encoded `%2F`/`%5C`, controls, dot segments). Return the
     original target with its query and fragment; never decode the whole value
     again.
   - `_establish_session(username, *, is_admin, family_id=None)` sets
     `session['fam']` when given. The anonymous share carry-over
     (`shared_url`, `auto_start_extraction`) stays, but signed-in state never
     crosses accounts.
   - `_session_identity`: a session with `fam` is handled before the local/OIDC
     branch. The `family_account` check is cached in `g` (hits and misses, one
     query per request). Dead → not signed in. Live → `is_admin` from the
     `users` row and `family_id` returned, so `api_change_own_password` keeps
     that family.
   - `_current_identity`: a dead `fam` is terminal; no Bearer fallback for that
     request. Ordinary cookies, Bearer-only routes, `/logout` and the SPA
     catch-all are unchanged.
5. **Docs**. `AGENTS.md` gets the re-handoff contract for both future shells:
   on main-frame navigation to `/login` or the bridge event `auth.expired`,
   mint natively and silently load `/auth/app-session?code=…&next=<last
   content path>`, at most once per 30 s, before showing native sign-in;
   intercept main-frame `/logout` as native sign-out (`POST
   /api/mobile/auth/logout`, then native sign-in). Document the accepted
   60-second mailed-code login-CSRF risk, that redemption query strings should
   be redacted from access logs, and that `SESSION_COOKIE_SECURE` over plain
   HTTP breaks handoff (bounded by the 30 s rule). Add
   `contracts/fixtures/web-session.v1.json` with a synthetic `{"code": "…"}`.
   No bridge `api_level` change, no native code.

Follow-up, not in this PR: disconnecting already-open sockets on revocation.

## Tests

New `tests/test_mobile_web_session.py`, on the subprocess harness and pinned
clock of `tests/test_mobile_refresh_families.py`:

- Mint: 401 without Bearer and with a cookie only; 503 without a signing key;
  `no-store`; only the hash is stored; the cap of 5 → 429 + `Retry-After`;
  pruning.
- Redeem: 302 with an `HttpOnly`, `SameSite=Lax`, non-`Secure` cookie; replaces
  another user's session; cookie-only `/api/me` 200; reuse fails; concurrent
  redemption has one winner; T+59 accepted, T+60 refused; family revoked
  before redeem refused; user deleted and recreated with the same name (old
  family rows unrevoked) refused; HEAD does not spend a code; throttling →
  429.
- Redirects over HTTP all land on `/`: `//evil`, `/\evil`, `\/evil`,
  `https://evil`, `javascript:alert(1)`, wire-encoded `%2F%2Fevil`, literal
  `/%2F%2Fevil`, `/%5Cevil`, `/%09/evil`, tab and newline variants, `/logout`,
  `/auth/app-session?x`, `/api/me`, `/socket.io/`, `/./api`, `/a/../api`.
  `/library?x=1#y` is preserved.
- Liveness: after `mobile_auth.logout` of the family, `/api/jobs` 401,
  `/api/kitchen/recipes` 401, and a cookie Socket.IO connect is refused; an
  admin password reset kills the handed-off cookie; an own password change
  through the handed-off cookie keeps only the caller's family; OIDC mode takes
  the role from the `users` row and checks liveness; a dead-`fam` cookie plus a
  valid Bearer header is still 401; one family read per request on hits and
  misses.

## Changes from the plan

- `family_account` and `redeem_web_session_code` return None without
  `JWT_SECRET_KEY`, so turning mobile auth off also ends handed-off sessions,
  as it already ends Bearer access. No database read in that case.
- `mint_web_session_code` returns `(code, retry_after)`. `(None, None)` means
  the family died between the Bearer check and the lock; the route answers 401.
- `HEAD /auth/app-session` answers 405 with `Allow: GET`, plus the same
  `no-store` and `no-referrer` headers.
- Codes longer than 128 characters are refused without a hash or a query.
- `_safe_next` blocks only the first path segment, compared case-insensitively
  (`/API/me` is refused, `/apiary/logout` is allowed).
- A refused code leaves any existing session untouched; only a redeemed code
  replaces it.
- The redeem-time check that the account id matches is redundant with the
  shared liveness query, which already requires the family's `user_id` to
  match the `users` row. It stays as defence in depth.
- A test checks that `contracts/fixtures/web-session.v1.json` has the same keys
  as the live mint response.

### Review fixes (coordinator, 2026-12-02)
- Login CSRF: /auth/app-session refuses any request whose `Sec-Fetch-Site` is not `none` or `same-origin` (a cross-site page could mint a code for its own account per visitor). The code stays unspent. Decided now because the server can't start requiring this after shells ship. AGENTS.md: shells load the URL themselves and never route `/auth/*` app links into the WebView.
- Throttle removed: it added no security (256-bit codes) and let one NAT/IP (or a spoofed X-Forwarded-For) lock everyone out. Junk codes are turned away by a lock-free read before `BEGIN IMMEDIATE`.
- Werkzeug access-log filter redacts `code=` on /auth/app-session.
- Open sockets: Socket.IO event handlers disconnect a socket whose session has ended (partial fix; broadcasts to an idle revoked socket still need the follow-up card).
- Tests for the review's surviving mutants: demotion via the account row, a refused code keeping the session bound to its family, JWT disabled ending handed-off sessions, the stored account id check; plus cross-site refusal, junk not taking the write lock, log redaction, socket drop.
- AGENTS.md indentation fixed; `auth.expired` noted as posted by the web app in app mode (P0-10b).
- Rebased onto origin/main e18198d.
