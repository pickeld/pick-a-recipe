# P0-5 A3 — server cutover: PKCE required for app SSO

Stacked on A1 (server code exchange) and A2 (Flutter PKCE). Merge only after
both, and deploy only once the A2 app is out: an APK older than A2 can no
longer use single sign-on (password sign-in is unaffected).

| Endpoint | A3 contract |
|---|---|
| `GET /api/mobile/auth/login-url` | `code_challenge` (exactly `[A-Za-z0-9_-]{43}`) and `code_challenge_method=S256` are both required, once each. Sending neither is now a `400` too, in the existing `{"error": …}` style. Partial, repeated, empty, `plain` and lowercase stay `400`; the exact `<scheme>://auth/callback` check stays. A `200` always carries `code_challenge_method: "S256"`. |
| `GET /auth/callback` | After the nonce is consumed and its stored target revalidated, a nonce with no challenge (issued by the A1 server before this deploy, at most 10 minutes old) is refused before any provider call: `302 <redirect>?error=invalid_request&state=…`, `Cache-Control: no-store`, no code, family or token. This covers IdP-error callbacks too. Every other path is A1's query form. |
| `POST /api/mobile/auth/token` | Unchanged. |

**Code.** In ui/app.py: `_app_redirect(nonce_row, state, params)` always
writes the query (the fragment mode goes); the `start_family` branch at the
end of `_mobile_oidc_callback` goes, so the callback can only mint an app
code. The NULL-challenge refusal sits in `auth_callback`, next to the stored
target check, so neither `_mobile_idp_error` nor `_mobile_oidc_callback` is
reached for such a nonce. Docstrings and comments around login-url, the
callback and the mobile auth block stop mentioning the fragment.
`mobile_auth_nonces.code_challenge` stays nullable; no migration, and the
stale comment beside its `ALTER TABLE` in ui/database.py is corrected.
Logging stays reason-only.

**Tests** in tests/test_mobile_auth.py: login-url with no PKCE parameters is
`400` (and saves no nonce); `test_login_url_shape` sends a challenge and
expects the acknowledgment; the `pap://` test is unchanged. The legacy
fragment tests become: a NULL-challenge nonce, with a code or with an IdP
error, gets exactly `?error=invalid_request&state=…` with no-store, with the
mocked `requests.post`/`get` and discovery never called and no family opened;
the nonce stays spent. Recognised and unrecognised IdP errors on a challenge
nonce keep the query form. A sweep over every callback path checks that no
`Location` contains `#`, `access_token`, `refresh_token` or `eyJ`. A1's
exchange, replay, expiry, logging and web-flow tests stay.

**Docs.** README.md SSO paragraph: drop the fragment sentence; SSO needs an
app with PKCE, password sign-in unaffected. .env.example: the scheme comment
stops saying the app receives tokens on it. mobile/README.md only if it says
this server can return a fragment.

Run `python -m pytest -q tests/test_mobile_auth.py` and
`python -m pytest -q tests`.

## Changes from the plan

- **Two login-url messages.** A request with no PKCE parameters at all, which
  is what an APK older than A2 sends, gets `400 {"error": "Single sign-on
  needs a newer version of the app. Please update it."}`. The shipped app
  shows a login-url error's text as is, so its users learn what to do. A
  partial or malformed request keeps A1's message, minus "or neither". Like
  every server error string it is English only: the server has no
  localization.
- **Callback refusal order.** The stored-target check still comes first, so
  a NULL-challenge nonce with a disallowed target gets A1's JSON `400`, not a
  redirect. The disallowed-target test now covers both kinds of nonce.
- **Tests.** The `_save_nonce` helper defaults to a challenge;
  `code_challenge=None` stands in for a pre-deploy row. The NULL-challenge
  test covers a code, a recognised and an unrecognised IdP error, and an
  empty callback, and also asserts that discovery, `start_family` and
  `app_login_codes.issue` are never called, that the `[MobileAuth]` line
  carries no state, and that the nonce is spent. The exact-URI test sends a
  valid challenge for every target, since without one every request is now a
  `400` regardless. The invalid-parameter tests check that no nonce is saved.
- **mobile/README.md unchanged.** It never says this server returns a
  fragment; its one mention is of servers older than A1, which is still true.
- **Native apps.** No mobile source changes: the A2 Flutter app already
  speaks only PKCE, and the session contract in mobile/README.md is what the
  Swift and Kotlin ports follow.

### After review

- The empty-callback refusal test asserts the PKCE guard's own log line, so it
  fails if the guard is removed (it passed for the wrong reason before).
- `assertNoTokens` matches a JWT's shape instead of the bare `eyJ` substring,
  which random codes and states could contain (~0.4% flaky), and checks the
  callback query has only `code`, `error` and `state`.
- `save_mobile_nonce` takes `code_challenge` as a required keyword.
- The commit carries a `BREAKING CHANGE:` footer so the release notes flag it
  even if the squash subject loses its `!`.
