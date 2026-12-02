# P0-5 A1 — server-side PKCE code exchange (backward compatible)

**Approach.** In ui/app.py `_is_allowed_deep_link(uri: str) -> bool` accepts only the literal `<configured scheme>://auth/callback`. Reject other hosts and paths, ports, userinfo, queries and fragments, including empty `?` or `#` delimiters. Revalidate the stored URI before redirecting, since outstanding nonces may predate the stricter check. The released Flutter app already sends the exact URI (kAuthCallbackUri='par://auth/callback'), so A1 needs no Flutter or manifest changes.

| Endpoint | A1 contract |
|---|---|
| `GET /api/mobile/auth/login-url` | Accept `redirect`, with either **both** `code_challenge` and `code_challenge_method=S256` or neither. Reject partial, repeated, empty or invalid PKCE parameters with `400`; the challenge must fully match `[A-Za-z0-9_-]{43}`. Return `200 {auth_url, state}`, plus `code_challenge_method: "S256"` **only when a challenge was stored** (the new APK requires this acknowledgment before opening the browser, so an old server can never send it tokens in a fragment). Preserve existing configuration/storage errors. Save the challenge with the nonce. The IdP authorization URL does not receive app PKCE parameters. |
| `GET /auth/callback` | `auth_callback()` consumes the nonce once and passes its validated `state` to `_mobile_oidc_callback(code, nonce_row, *, state)` or `_mobile_idp_error(nonce_row, idp_error, *, state)`. With a challenge: `302 par://auth/callback?code=…&state=…`, or `?error=…&state=…` on failure. Without one: keep the current token or error fragment for the shipped APK. With a challenge, do NOT call start_family at callback time; mint the app code instead (bound to user_id, username, challenge). `Cache-Control: no-store` on success and error redirects. Spent/expired nonces still give JSON `400`; unknown state still takes the web path. |
| `POST /api/mobile/auth/token` | `api_mobile_token()` accepts JSON `{code, code_verifier, device_label, platform}` without bearer auth. Commit the code burn **before** checking the verifier's type, length, charset or hash. Verify `[A-Za-z0-9\-._~]{43,128}` and compare `_s256_challenge(verifier: str) -> str` (base64url no padding of sha256 of ASCII verifier) against the stored challenge using `hmac.compare_digest`. Generic `400 {"error":"invalid_grant"}` for every grant rejection, including `start_family()` returning `None`. On success pass the recorded username/user ID and the request's device metadata to `start_family()` and return the **new** family's pair via `_token_response`: `200 {access_token, refresh_token, token_type, expires_in}`, `Cache-Control: no-store`. Mobile auth disabled (no JWT_SECRET_KEY) → same 503 style as login-url. Do not mask unexpected storage errors as invalid credentials. |

**Storage.** Add nullable `code_challenge TEXT` to `mobile_auth_nonces` via the existing `ALTER TABLE`/`OperationalError` pattern, as its own appended block in `_migrate_schema`. Extend `save_mobile_nonce(nonce, redirect_uri, ttl_minutes=10, *, code_challenge=None)` without changing existing positional callers; `consume_mobile_nonce(nonce)` atomically returns both `redirect_uri` and `code_challenge` (check and update every caller and the test helper). Existing rows remain NULL; TTL and replay handling unchanged.

New ui/app_login_codes.py: `ensure_schema(conn) -> None`, `issue(*, user_id: int, username: str, code_challenge: str) -> str`, `redeem(code: str) -> sqlite3.Row | None`, `prune() -> int`. Table `mobile_app_login_codes(code_hash TEXT PRIMARY KEY NOT NULL, user_id INTEGER NOT NULL, username TEXT NOT NULL, code_challenge TEXT NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, used_at INTEGER)` + expiry index. Store only SHA-256 hex of `secrets.token_urlsafe(32)`; Unix seconds; `expires_at = created_at + 60`. Redeem with one `UPDATE … SET used_at=? WHERE code_hash=? AND used_at IS NULL AND expires_at>? RETURNING …`, commit before returning. Use a module-level `time` reference so tests can fake the clock. Idempotent schema creation right after app startup's `init_db()`; prune in the hourly cleanup. ui/mobile_auth.py unchanged.

**Logging.** `[MobileAuth]` logs are reason-only: no exception strings, identity values, codes, verifier, challenge or state. Make the server's request logging path-only (no query string) for `/auth/callback` and `/api/mobile/auth/login-url` — find how werkzeug request logs are emitted and redact minimally (e.g. a logging filter on the werkzeug logger). Group lookup and `upsert_oidc_user` stay at callback time; `bearer_account` reads `users.is_admin` live; the code carries no role. Add a short comment documenting that.

**Tests** in tests/test_mobile_auth.py:
- Both login-URL modes, returned state, the S256 acknowledgment present only with a challenge, no PKCE forwarding to the IdP, malformed/empty challenge, missing method, method without challenge, `plain`, repeated parameters → 400. Keep the `pap://` rejection test, now sending a valid challenge; exact callback URI enforcement (other host/path/query/fragment/port rejected), including a persisted legacy nonce row with an invalid target.
- Keep legacy (no challenge) success and error fragment tests in A1. For the PKCE branch: success and every mobile error redirect (missing IdP code, disabled mobile auth, discovery/exchange/UserInfo failure, missing IdP token or subject, unauthorized group, recognised/unrecognised IdP errors). Assert exact query shape, echoed state, no-store, and no `access_token`, `refresh_token`, `eyJ` or `#` in `Location`. Keep web fallthrough and nonce replay coverage.
- RFC 7636 Appendix B vector for `_s256_challenge` (verifier dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk → challenge E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM); successful exchange then `/api/mobile/me` 200; no family at callback time and a new one at exchange with correct label/platform; wrong or malformed verifier burns the code (correct verifier afterwards fails); reuse, unknown/malformed code, and fake-clock expiry at 60 s fail; deleted and recreated accounts cannot redeem; idempotent schema creation, hashed storage (raw code not in DB), expiry pruning; captured app and werkzeug logs contain no synthetic credential markers; token response no-store.

Run `python -m pytest -q tests/test_mobile_auth.py` and `python -m pytest -q tests`. Residual risk: old APKs still receive token fragments until A2.

## Changes from the plan

- **Stored target revalidation.** A consumed nonce whose stored `redirect_uri` fails the exact check gets JSON `400 {"error": "This sign-in link is no longer valid. Please sign in again."}` with no `Location`, before any provider call. The plan did not fix the response.
- **Exact match is case-sensitive.** `PAR://auth/callback` is rejected, as is `code_challenge_method=s256`. The shipped app sends lowercase.
- **Legacy branch touched lightly.** Its error redirects now also carry `Cache-Control: no-store` (one shared `_app_redirect` helper), and its `[MobileAuth]` lines are reason-only too (no exception text, `sub` or username). Location values are unchanged.
- **Code storage failure at callback.** If `app_login_codes.issue()` raises, the app gets `?error=server_error&state=…` rather than a browser 500, so it is not left waiting.
- **Code pre-check.** `/token` rejects a missing, non-string, empty or over-128-character `code` with `invalid_grant` before calling `redeem()`. Such a value cannot name a stored code, so nothing is burned or skipped. The verifier is still checked only after the burn commits.
- **Storage errors** from `redeem()` propagate (500 in production, raised under `TESTING`) instead of becoming `invalid_grant`.
- **Log redaction.** `_SignInQueryFilter` on the `werkzeug` logger strips the query from the request line for `/auth/callback` and `/api/mobile/auth/login-url`, including werkzeug's ANSI-coloured 3xx/4xx lines. It sits next to the `/token` route. `auth_log`'s existing group-denial warning in `_resolve_oidc_identity` (shared with the web flow, logs `sub` and groups) is unchanged.
- **Imports outside the listed regions.** `hashlib`, `hmac`, `logging` and `app_login_codes` at the top of `ui/app.py`; the now-unused `urlsplit` import removed; `from database import get_db` right after `init_db()` for `ensure_schema`.
- **Logging test** drives a real werkzeug server (`make_server` + `http.client`) through login-url, callback and `/token`, so it exercises werkzeug's actual request logging; it fails if the filter is removed.
- **PR size.** About 750 changed lines including tests (about 430) and this plan; non-test code is about 300.

### After review

- Failure-path tests capture stdout and assert that no exception text, `sub`,
  groups or state reaches the `[MobileAuth]` logs; a code-storage failure case
  was added; legacy error redirects assert `Cache-Control: no-store`.
- `/token` rejections also carry `Cache-Control: no-store`.
- README describes the PKCE exchange, the exact callback URI and the legacy
  fragment kept for older APKs.
- Rollout: the A2 app refuses SSO without the S256 acknowledgment, so A1 must be
  deployed before A2 ships. The legacy fragment branch is removed by a later
  server PR (A3).
