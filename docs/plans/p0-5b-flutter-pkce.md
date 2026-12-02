# P0-5 A2 (app) — Flutter PKCE sign-in

Add `crypto: ^3.0.6` to mobile/pubspec.yaml and regenerate the lockfile (already resolves 3.0.7 transitively). Add a PKCE helper: `generatePkceVerifier() -> String` using 32 bytes from `Random.secure()` and `s256Challenge(String verifier) -> String`; both unpadded base64url.

- auth_repository.dart: change `loginUrl({required String redirectUri, required String codeChallenge})` to return `Future<({Uri url, String state})>` and send `code_challenge_method=S256`. Require the response's `code_challenge_method == 'S256'` acknowledgment; otherwise throw the existing sign-in failure without launching. Add `Future<AuthTokens> exchangeCode({required String code, required String verifier})`, sending `device_label: 'Pick-a-Recipe'` and `clientPlatform()`. Do not follow redirects on the exchange or retry the code after a timeout. In api_client.dart put `kTokenPath = '/api/mobile/auth/token'` in both the no-bearer and no-refresh-on-401 sets (not in the refresh-token-body set).
- auth_callback.dart: parse one nonempty query `state` and exactly one `code` or `error`; reject fragments and duplicate or ambiguous fields. Carry state on both results. Reuse existing `AuthCallbackFailure` copy and ignore unrelated links.
- auth_controller.dart: `signIn()` persists `{verifier, state, server, created_at}` in one secure-store record **before** opening the browser. `Future<bool> completeSignIn(Uri uri)` tells startup whether it handled a pending attempt. Require matching state and the same configured server, claim/delete the record before exchange, then `_adopt()` and `/me` confirmation. An unrelated or mismatched callback must not consume a live attempt. Clear it on a matching success/error, failed browser launch, server switch/sign-out, or after about 10 minutes; check expiry on cold start too. Serialize local claims so duplicate initial/stream deliveries cannot exchange twice, and discard late results from an attempt invalidated by a server switch or sign-out. Exchange rejection or timeout ends that attempt and lets the user restart, without replacing an existing pair.
- app.dart and deep_links.dart: capture initial and stream links early but queue auth handling until the saved server is restored. Give a matching cold-start callback priority over normal session restore, so an unrelated `/me` request neither consumes the code's 60-second window nor overwrites the new session.

Tests: verifier length/charset and the RFC 7636 Appendix B vector (verifier dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk → challenge E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM) in a new test/pkce_test.dart; update callback parser tests for query success/errors, malformed or duplicate fields, unrelated links and fragment rejection. Extend controller tests using the existing fakes: verifier persisted before launch and matches the sent challenge; missing S256 acknowledgment does not launch; exchange request shape with no bearer and no 401 retry; state/server mismatch, stale storage, launch failure, matching IdP error, exchange `400` and timeout; duplicate delivery; cold start with restored server and pending record; no late adoption after switch; existing pair adoption and `/me` rejection behavior.

Docs: mobile/README.md "How single sign-on works" (~:78-103), "Session contract" (~:114-145: add the login-url acknowledgment and the full /token request/response shape for the Swift and Kotlin ports), custom-scheme note (~:150-160: the scheme remains interceptable, but the code alone cannot mint tokens without the verifier). No new user-visible strings.

Run `cd mobile && flutter pub get && flutter analyze && flutter test` (or CI "Android app" job if Flutter is unavailable locally).

## Changes from the plan

- **Callback copy.** The `missing_tokens` message is gone: no callback can
  carry tokens any more. A malformed callback uses the existing
  `invalid_request` copy, and the generic failure string became the constant
  `kSignInFailedMessage` (same wording). A `400` from `/token` shows the
  existing `invalid_grant` copy rather than the server's raw code. No new user-visible strings.
- **Malformed callbacks.** A callback without exactly one nonempty `state`, or
  with a fragment, matches no attempt and is ignored. One whose `state` matches
  but whose `code`/`error` is missing, duplicated or both present ends that
  attempt with the `invalid_request` copy.
- **Which server.** "The same configured server" is the API client's base URL
  (`AuthRepository.server`), the address the challenge was sent to and the one
  the exchange would go to.
- **Storage.** The record lives in a new `PendingSignInStore`
  (`auth.pending_sign_in`, JSON, `created_at` in epoch milliseconds). A record
  dated in the future counts as expired. A `clockProvider` lets tests age it.
- **Late results.** A pair that arrives after a sign-out is revoked on the
  same server and not stored. After a server switch it is dropped without a
  revoke, since the old client may already be closed; the family expires on
  its own. The same attempt counter also guards `restore()` and password
  sign-in, so neither writes state for a session that has since ended.
- **Server switch.** `ServerController.forget()` does not clear the record
  itself. The Change button's `signOut()` does, and a record for another
  server is refused regardless.
- **Startup wait.** Callbacks wait for the whole saved-server restore,
  including its `/api/auth/status` probe, not just the address read. A slow
  server spends part of the code's 60 seconds there.
- **Tests.** The startup ordering moved out of `app.dart` into `startUp()`
  (`lib/src/startup.dart`) and is tested there, with `DeepLinkService` given
  a fake `AppLinks` (see "After review").
- **Formatting.** `dart format` was not applied: the formatter in Flutter
  3.44 rewrites the existing code to the tall style. New code follows the
  existing style by hand.

### After review

- **Late confirmation failure.** When the `/me` that confirms a new pair
  fails after its sign-in has ended (sign-out, server switch, a newer
  sign-in), the pair is revoked on the same server and nothing else is
  touched: no `_tokens.clear()`, no state change. Before, it wiped the newer
  session.
- **One client per callback.** `completeSignIn` takes the repository once,
  before the claim, and uses it for the server check, the exchange, the
  kept-pair logout and the confirmation.
- **Claim against sign-out.** The claim notes the attempt counter before it
  starts and gives up if it changed by the time it has read or deleted the
  record, so a sign-out during that storage round trip wins.
- **Startup seam.** The post-frame body of `app.dart` is now
  `startUp({links, server, auth})`. `DeepLinkService` already accepted an
  `AppLinks`, so the earlier "no test seam" note was wrong; the tests use a
  fake that implements it through `noSuchMethod`. Covered: a link during the
  server restore waits for it; an answered callback sends `/token` with no
  `/me` ahead of it and skips `restore()`; the initial link and its stream
  copy exchange once; an unrelated link, or a failing `getInitialLink`, still
  runs `restore()`.
- **Startup always leaves the splash.** Callback handling runs in
  `try/finally`, so an exception (a keystore error, say) still runs
  `restore()`; the exception is rethrown for the error log.
- **A failed cold-start callback.** `restore()` now runs unless the callback
  stored a new pair. `completeSignIn` wraps a new `answerCallback()` that
  says so (`CallbackOutcome.ignored`, `ended` or `adopted`). A kept session is
  then picked up (or offered again with "Try again") instead of hidden. With
  nothing stored, `restore()` keeps a message already showing, so the failed
  sign-in's error is not wiped.
- **Older servers.** A login-url answer without `code_challenge_method:
  "S256"` shows the existing `server_misconfigured` copy ("Mobile sign-in is
  not configured on the server."), not the generic failure: trying again
  cannot help. The README says single sign-on needs an A1 or newer server.
- **More tests.** `PendingSignInStore.read` with corrupt JSON, each missing
  field, and a future `created_at`; a matching callback with no code; the
  `/token` 503 wording; the record surviving a server-mismatch callback.
- **README.** Fixed the `https<server>` typo and added the `/token` 503 to
  the contract.
