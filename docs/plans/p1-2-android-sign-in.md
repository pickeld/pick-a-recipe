# P1-2 implementation plan: Android native sign-in

**Build native password and OIDC sign-in in `mobile/android-next`, with one process-wide owner for the stored session.** Keep `LaunchActivity` as the startup gate and make `MainActivity` reachable only after `/api/mobile/me` confirms the session. Use Auth Tab when the selected browser supports it, Custom Tabs otherwise, and PKCE on both paths. No production server, bridge, Flutter, or iOS source changes are needed. Every PR should say **“iOS: deferred by owner decision 2026-12-02.”**

Plan basis: `origin/main` at `78fd21b`, including [AGENTS.md](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/AGENTS.md), the [Android skeleton plan](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/docs/plans/p1-1-android-skeleton.md:156), the [session contract](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/README.md:130), and the [navigator ADR, §6](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/docs/adr/0001-mobile-navigator.md). No files were edited.

## Approach and invariants

- **One session writer.** `PickARecipeApplication` owns an `AppGraph` and one `SessionManager`. Activities and the future P2-5 share activity use this graph in the same process, with no `android:process` override. Treat tokens as opaque. Publish a rotated pair only after its durable write succeeds. A request from a previous sign-in or server must never borrow the new account’s bearer or refresh token.
- **Two encrypted records.** Store the complete session in `files/datastore/session.pb` and the browser attempt in `files/datastore/pending-sign-in.pb`. Use `AndroidKeyStore` AES-256-GCM, with randomized IVs, a versioned ciphertext envelope, and the exact filename as AAD. Use an alias per record so recovery of one file cannot invalidate the other file’s newly generated key. No StrongBox, user-authentication requirement, or `security-crypto`. A private serialized JSON payload inside the ciphertext is sufficient; `.pb` is the required filename, not a wire format. Missing files are normal; lost/invalid keys, tampering, or malformed plaintext trigger silent credential reset and key regeneration. Ordinary disk I/O failures remain visible and retryable; never hand off with unpersisted credentials.
- **Pin the server, not just the host.** Store the canonical base URL, including any deployment subpath. No credential-bearing API call follows redirects; attach a bearer only to the same scheme, host, port **and selected base path**. Keep the existing HTTP warning and trust policy. Never transmit a password, token, or verifier to the IdP, WebView, logs, or analytics. The IdP receives the server-generated authorization URL; only the app’s selected server receives the PKCE verifier.
- **Separate restore from new sign-in.** A transient failure validating a **stored** pair retains it and offers Retry. A **newly issued** pair that cannot be confirmed by `/me` is revoked best-effort and discarded, matching Flutter. A rejected sign-in that never issued a pair leaves any previously retained pair alone.
- **No WebView session work in P1-2.** P1-3 gets `authorizedClient()`, `server`, `generation`, `signedOut`, and `suspend signOut()`. It owns code minting, `429 Retry-After`, and the one-time main-frame cookie handoff using `X-PAR-Handoff: 1` only on a just-minted URL. It also owns `/login`/`auth.expired` recovery and `/logout` interception. No JWT goes into page JavaScript or a WebView URL.

## PRs, files, and parallel work

Android paths below are relative to `mobile/android-next/`. Kotlin files are under `app/src/main/kotlin/com/pickel/pickarecipe/` unless a test source set is named. Estimates include tests, resources, and doc changes.

| PR | Files and ownership | Estimate |
|---|---|---:|
| **1. Auth core** | `auth/AuthContracts.kt`: `TokenPair`, `Session`, `PendingSignIn`, `MobileIdentity`, `LoginUrl`, typed `AuthResult`, `SessionPersistence`, `PendingPersistence`, `AuthTransport`. `auth/AndroidKeyCipher.kt`: `encrypt`, `decrypt`, `resetAlias`. `auth/EncryptedRecordSerializer.kt`: versioned envelope and corruption handling. `auth/SessionStore.kt`: `read`, `write`, `clear`. `auth/PendingSignInStore.kt`: `read`, `save`, `takeIfMatch`, `clearIf`, `clear`, `isExpiredAt`. `auth/Pkce.kt`: `generateVerifier`, `s256Challenge`. `auth/AuthCallback.kt`: `AUTH_CALLBACK_URI`, `parseAuthCallback`. `auth/AuthApi.kt`: `login`, `loginUrl`, `exchange`, `refresh`, `logout`, `me`, `providerName`, `deviceLabel`. Add the three `contracts/fixtures` files and `tests/test_mobile_auth_contract.py`; update `app/build.gradle.kts` and `README.md`; delete `app/src/sharedTest/resources/handshake.v1.json`. Add JVM `AuthApiTest`, `AuthCallbackTest`, `PkceTest`, `PendingSignInStoreTest`, `SessionStoreTest` and device `AuthStorageDeviceTest`. | **550–620** |
| **2. Process session and refresh** | `auth/SessionManager.kt`: `load`, `selectServer`, `beginSignIn`, `savePendingIfCurrent`, `claimCallback`, `install`, `replace`, `clearIf`, `signOut`, and the session snapshot/flow. `auth/SessionHttp.kt`: `SessionTag`, `BearerInterceptor`, `SessionReplayGuard`, `RefreshAuthenticator`, `SessionChangedException`, `RefreshFailedException`. `PickARecipeApplication.kt`, `AppGraph.kt`, and `android:name` in `app/src/main/AndroidManifest.xml`. Add JVM `RefreshAuthenticatorTest` and `SessionManagerTest`. | **470–570** |
| **3. Startup, local sign-in and logout** | `server/Handshake.kt`: `Handshake.authOptions()` for the three exact boolean flags; keep unknown features tolerated. `launch/LaunchViewModel.kt`: carry `verdict.handshake` through `commit` and `checkWebView`; add `restoreSession`, `submitPassword`, `acceptPair`, `retry`, `requestServerChange`, `confirmServerChange`, `cancelServerChange`. `launch/StartupGate.kt` and `ui/BlockingScreen.kt`: new block reasons and resource mapping. `launch/LaunchActivity.kt`: graph, state rendering, one-shot Autofill result and handoff. `ui/SignInScreen.kt`: password form, setup action, retry affordance and OIDC slot. `ui/ServerPickerScreen.kt`: cancel when a saved server exists. `main/MainActivity.kt`: **Sign out**, **Change server**, active-generation guard. Update both `strings.xml` files, Android `README.md`, and JVM `LaunchViewModelTest`/`HandshakeTest`. Until PR 4, don't expose a dead SSO button: OIDC-only instances stay blocked on native startup, never bypass it. | **510–600** |
| **4. OIDC and lifecycle** | `auth/OidcSignIn.kt`: `begin`, `completeSignIn`, `browserReturned`, `browserLaunchFailed`; test the coordinator against the approved PR 2/3 interfaces. `auth/BrowserSignInLauncher.kt`: `launch`, browser resolution and `AuthTabIntent` result mapping. `auth/AuthRedirectActivity.kt`: forward callback only. Wire the browser events in `LaunchActivity.kt` and the sign-in actions in `LaunchViewModel.kt`/`SignInScreen.kt`. Update `app/src/main/AndroidManifest.xml`, `res/values/themes.xml`, both `strings.xml` files, `gradle/libs.versions.toml` and `app/build.gradle.kts` for `androidx.browser:browser:1.10.0`; document both browser paths in `README.md`. Add JVM `OidcSignInTest` and device `AuthRedirectDeviceTest`. | **510–610** |

**Order and parallelism.** Land the `AuthContracts.kt` seam as the first compiling commit of PR 1. PR 1’s cipher, API, fixtures and server tests can then proceed in parallel with PR 2’s session core and tests against fakes. Stack and validate PR 2 on finished PR 1 for real graph wiring. PR 3 is based on both. PR 4’s tab adapter, callback activity, and coordinator tests can start against the agreed seams while PR 3 is in flight; stack its startup/UI wiring on PR 3. Do not edit the manifest, Gradle files or launch files concurrently in the same checkout. If a slice is materially over 600 lines, extract its independently passing portion rather than dropping tests: PR 1’s core vs fixtures/server assertions, or PR 4’s browser adapter/manifest and routing tests vs startup integration.

### Interfaces between slices

- **PR 1 → PR 2.** `SessionPersistence` provides suspending `read(): StoreRead<Session>`, `write(Session)` and `clear()`; `PendingPersistence` provides the equivalent read/save/clear plus atomic `takeIfMatch(server, state, now)` and `clearIf(state)`. `StoreRead` distinguishes empty from a recovered credential record, so `load()` can reset both records and invalidate the in-memory session without displaying a crypto error. `AuthTransport` takes the canonical `server` explicitly on every call. `refresh(server, refreshToken)` is synchronous on the separate bare client; `logout(server, refreshToken)`, login, exchange, status and `/me` are cancellable suspending calls. `me(server, client)` takes the authorized client explicitly. Results distinguish HTTP status, transport and malformed-body errors; only a password `429` exposes bounded server text for UI. Sensitive models must not print credential fields through `toString()`.
- **PR 2 → PR 3/4.** The manager exposes `StateFlow<SessionSnapshot>` as the atomic source of truth for `Session?`, the selected base and `generation`, plus `SharedFlow<SignedOut>` for transitions. `beginSignIn(server): AuthTicket` makes a new attempt without changing the generation or dropping a retained pair; it invalidates a previous browser attempt. `savePendingIfCurrent(ticket, pending)` and `claimCallback(server, state, now)` share the manager’s mutation boundary with sign-out; claim returns the removed record and its current ticket. `install(ticket, pair)` returns the installed snapshot or `Superseded`. `signOut(remote = true, expected = …)` supports generation-guarded cleanup; `remote = false` is for terminal local expiry. `selectServer` invalidates tickets when the selected base changes. The UI also checks the ticket/generation before accepting a `/me` result or handing off.
- **PR 3 → PR 4.** Both sign-in modes use the same `acceptPair(ticket, pair)` install-and-verify path. `OidcSignIn.begin(server)` produces a one-shot `BrowserRequest` after storing the attempt. Its completion result is `Ignored`, `Ended(problem)`, or `Issued(ticket, pair)`; only `Issued` calls `acceptPair`. `LaunchActivity` owns Android intents and activity-result registration; the ViewModel owns the flow and queues an incoming callback until startup gates pass. No browser objects or password state go into the process graph.

### Wire handling and races

**HTTP and storage.** Build endpoint URLs from the saved canonical base without dropping subpaths. Use the existing `HandshakeClient` cancellation pattern (`suspendCancellableCoroutine`, cancel the OkHttp `Call`, close every response), bounded bodies, and typed decoding with additive JSON fields allowed. Require nonempty access and refresh strings, `token_type == "Bearer"`, and positive integer `expires_in`; never decode a JWT. Clean `Build.MANUFACTURER + " " + Build.MODEL` the way the server does: remove control/format/surrogate characters, trim, cap at 64 Unicode code points, trim again. Use `platform: "android"` on password login and code exchange. The bare client sends no bearer or cookies, has no authenticator, disables redirects and automatic connection retries, and uses a five-second logout deadline. Mark credential POST bodies one-shot so OkHttp cannot transparently resend a code or password on a follow-up. Verify the [API 31+ rules](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/android-next/app/src/main/res/xml/data_extraction_rules.xml) and [API 29–30 rules](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/android-next/app/src/main/res/xml/full_backup_content.xml): both allowlist only `datastore/server.preferences_pb`. No backup-rule edit is expected.

**Refresh.** Port the behavior of Flutter’s [AuthInterceptor](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/lib/src/core/api_client.dart), not its Dio mechanics:

1. Attach the bearer and a `SessionTag(generation)` only for the checked base. Exclude login, login-url, token, refresh and logout. Anonymous/unrelated requests cannot trigger refresh. A network interceptor rechecks the tag immediately before a replay, because OkHttp doesn’t rerun application interceptors for authenticator follow-ups.
2. On eligible `401`, refuse a second replay (`priorResponse != null`). If that is the failed **protected replay** for the current pair, clear it locally as the session contract requires. *(Superseded in #144: a refused replay keeps the pair; only a refused refresh ends the session. See README.md "Session contract".)* A mismatched generation fails with `SessionChangedException`; it must not clear, refresh or replay the new session.
3. If the stored bearer already differs from the one sent, replay with the current bearer in the same generation. Otherwise claim/join one refresh flight for the expected session under a `ReentrantLock`. **Do not hold the lock across HTTP.** A sign-out or replacement must be able to fence a held response. Serialize the suspendable DataStore mutations separately, and recheck the expected snapshot at `replace`/`clearIf`. Bridge persistence from OkHttp threads using `runBlocking(Dispatchers.IO)`, never the UI thread.
4. On `200`, persist the new pair before releasing replaying callers. On `400/401`, `clearIf`, emit `SignedOut(Expired)` once and return no retry. A timeout, malformed `200`, unexpected status or `5xx` keeps the pair and raises `RefreshFailedException`; a subsequent user retry can use the same refresh token in the 60-second grace window. Do not parse `Retry-After` here.

**Logout and replacement.** Fence the old generation and pending work immediately, suppress its bearer while closing, then POST the captured refresh token to the issuing server **before** durably clearing. Offline or unsupported logout still clears the device after the bounded attempt. Disk-clear failure blocks handoff and offers retry; it is not reported as successful logout. When replacing a retained pair, best-effort end the old family before overwriting it. If work finishes late, never install it; best-effort revoke an observed late pair on a same-server sign-out, but after a server switch drop it and never send it to the new host. The `/me` cleanup for a failed fresh sign-in likewise compares the installed generation before clearing anything.

**Browser flow.** Generate 32 random bytes, unpadded base64url, and SHA-256 the ASCII verifier for `S256`. `GET /api/mobile/auth/login-url` sends `redirect=par://auth/callback`, the challenge and method, and opens nothing without the exact `S256` acknowledgment. Validate an absolute HTTP(S) browser URL without userinfo or a fragment and a nonempty nonce; save `{server, state, verifier, createdAt}` **before** launching. Choose a visible Custom Tabs provider, preferring Chrome when it supports Auth Tab. Query HTTPS handlers and `android.support.customtabs.action.CustomTabsService`; probe `CustomTabsClient.isAuthTabSupported(context, packageName)` and pin the launch to the package probed. Register the [Auth Tab result launcher](https://developer.android.com/reference/androidx/browser/auth/AuthTabIntent) unconditionally; launch with redirect scheme `par`, use `AuthResult.resultUri` for `RESULT_OK`, and handle `RESULT_CANCELED` without exchanging.

On fallback, `AuthRedirectActivity` is translucent, exported, `noHistory`, and `excludeFromRecents`; its `VIEW`/`DEFAULT`/`BROWSABLE` filter is `par`, `auth`, `/callback` in both variants. It forwards only the callback to `LaunchActivity` via an explicit intent with `CLEAR_TOP|SINGLE_TOP`, then finishes. Keep the filter off `LaunchActivity`. The fallback detects a no-callback return on resume **only after the browser was launched and the app left the foreground**. A browser cancel re-enables sign-in but keeps the pending record for a late matching callback. If the user explicitly cancels the attempt in-app, signs out, switches server, or starts a new attempt, clear the old pending record. Recreation does not relaunch the browser.

Both ingress paths use the same parser. Require the exact callback path/authority, no fragment, exactly one nonempty state, and either one code or one error. A malformed response *with* a matching state can end that attempt; a missing/duplicate state, fragment, unrelated URI or mismatched state cannot. Claim and clear the pending record before any exchange; reject future timestamps and ages `>= 10 min`. Send the code and verifier exactly once to `pending.server`, never to the browser’s URL or a newly selected server. Refusal, timeout, or malformed response ends that attempt and lets the user start over. On `78fd21b` the server still accepts the legacy no-PKCE flow; A3/#99 removes it. Neither version changes this plan.

## Startup and sign-in state machine

`local_auth` and `oidc` select the controls, and `mobile_auth` gates both. Read `sso_provider_name` from `GET /api/auth/status` for display only. Missing, invalid or unavailable provider name uses the localized generic SSO label; that endpoint cannot enable a method. For password input use [Compose Autofill semantics](https://developer.android.com/develop/ui/compose/text/autofill) (`ContentType.Username` / `Password`), `SecureTextField` with `KeyboardType.Password`, and non-saveable password state. Commit the Autofill context on a valid password `200`, before leaving the form; cancel on failure or server change. Do not trim the password.

| Input or result | Resulting state / screen | Buttons and behavior |
|---|---|---|
| Launch, no saved server; invalid input or invalid stored value | `Reading → Picker`; inline invalid address where applicable | **Connect**; keep the existing HTTP warning; never echo invalid stored credentials. |
| Saved address or valid picker submission | `Checking` | **Change server** cancels the check; ignore double submit. |
| Address storage failure; DNS, TLS, timeout, redirect or other handshake failure; `404`; malformed/oversize reply; unsupported schema/build/bridge | Existing `Blocked(reason)` | **Try again**, **Change server**. Preserve existing reason-specific copy, debug min-build exception and no TLS bypass. |
| Valid handshake for different server, existing saved server | `ConfirmServerChange` after checking the new candidate | **Change server** fences/signs out against the old server before `ServerStore.save(new)`; **Cancel** retains the old choice and pair. An equivalent canonical address never revokes. |
| Valid handshake for first/confirmed server | `Saving` if changed → existing WebView gate | On write failure retry the write without repeating logout. WebView block: **Open Google Play**, **Try again**, no auth traffic. |
| WebView passes; `mobile_auth=false` or neither method enabled | `Blocked(MobileAuthUnavailable/NoAuthMethods)` | **Try again** rechecks handshake; **Change server**. Retain any saved pair; no `/me`, login, or browser traffic. |
| Auth gate passes; cold callback present | Evaluate pending callback before ordinary restore; `Exchanging` only for a valid claim | No duplicate action during exchange. If no claim, continue startup with the existing session unchanged. |
| Gate passes; persisted pair belongs to another base | `SigningOut` against the issuing server, then normal startup at the chosen base | No controls while clearing. Do not try `/me` with the old pair at the new host. |
| No pair, or successful silent crypto recovery | `SignIn(options)` | **Sign in** for local, named/generic SSO for OIDC, both if both advertised; **Change server**. |
| Stored pair present | `Verifying`; `/me` `200` → `Ready` → placeholder `MainActivity` | No second restore while running. Successful silent rotation is indistinguishable from ordinary restore. Main offers **Sign out** and **Change server**. |
| Stored pair rejected after refresh policy | `SignIn` after local clear | Normal sign-in controls; no remote logout on authenticator expiry. |
| Stored pair, `/me` or refresh unavailable/malformed | `SignIn` with restore problem and retained pair | **Try again** retries `/me` once per tap; can deliberately start a new sign-in or change server. No handoff. |
| Password submit / valid `200` | `SubmittingPassword → VerifyingNew`; successful `/me` → `Ready` | Disable repeat submit. Commit Autofill on valid `200`. Any failed fresh verification revokes/discards only the new pair and returns to sign-in. |
| Password `401`, `400`, `409`, `429`, `503`, or transport/protocol failure | `SignIn` with inline problem; cancel Autofill | `401` localized credentials error; `400` SSO-only copy with **Try again** to recheck flags; `409 setup_required` **Open setup in browser** at the checked base’s `/setup`; `429` show the server body verbatim and disable password submit for valid `Retry-After`; `503` mobile auth unavailable; other failures use localized retry copy. Never show arbitrary server bodies for other statuses. |
| SSO tap → login-url request | `PreparingBrowser → WaitingForBrowser` | Ignore a second tap. If no browser, missing S256, or request fails, return to sign-in with the corresponding error. Clear only a pending record created for the failed launch. |
| Browser closes/backs out; no callback, including server-side expired-state page | `SignIn` with cancellation copy | SSO can start again; keep live pending until matching return, supersession, or expiry. **Cancel** on the app’s waiting screen explicitly abandons it. |
| Valid matching OIDC error or malformed callback with matching state | `SignIn` with localized callback problem | Clear only the matched pending attempt. Wrong/missing state, duplicate delivery, or another server cannot change the active attempt or session. |
| Valid matching OIDC code | `Exchanging → VerifyingNew → Ready` on success; otherwise `SignIn` with error | One exchange. Exchange refusal or timeout does not erase a retained pair. A pair that arrives after sign-out/switch cannot open Main. |
| Main **Sign out**, local expiry while Main is active, or **Change server** | Sign-out progress → native sign-in; expiry routes straight through startup; change opens picker | Picker **Cancel** rechecks the saved instance without revoking it. Offline sign-out still clears locally. No stale Main screen on Back. |
| Credential storage cannot safely complete read, reset, install or clear | `Blocked(AuthStorage)` | **Try again** repeats the failed storage work; **Change server** cannot commit until old credential state is safely fenced/cleared. |

### New localized strings

Add every row to `app/src/main/res/values/strings.xml` and `values-iw/strings.xml`. Reuse `startup_retry`, `startup_change_server`, and `server_http_warning`. `%1$s` is the provider label, rendered as plain text with bidi isolation. The server’s verbatim `429` is intentionally not translated.

| Resource key | en | iw |
|---|---|---|
| `auth_sign_in_title` | Sign in to your server | כניסה לשרת שלך |
| `auth_username` | Username | שם משתמש |
| `auth_password` | Password | סיסמה |
| `auth_sign_in` | Sign in | כניסה |
| `auth_sso_provider` | Sign in with %1$s | כניסה באמצעות %1$s |
| `auth_sso_generic` | Sign in with single sign-on | כניסה באמצעות הזדהות אחודה |
| `auth_signing_in` | Signing in… | מתבצעת כניסה… |
| `auth_verifying_session` | Checking your session… | החיבור לחשבון נבדק… |
| `auth_restore_failed` | Could not check your session. Your sign-in is still saved. | לא ניתן לבדוק את החיבור לחשבון. פרטי ההתחברות עדיין שמורים. |
| `auth_invalid_credentials` | Invalid username or password. | שם המשתמש או הסיסמה שגויים. |
| `auth_sso_only` | This server uses single sign-on. Check the server’s sign-in options and try again. | השרת משתמש בהזדהות אחודה. יש לבדוק את אפשרויות הכניסה לשרת ולנסות שוב. |
| `auth_setup_required` | This server has no account yet. Finish setup in a browser first. | עדיין אין חשבון בשרת הזה. יש להשלים תחילה את ההגדרה בדפדפן. |
| `auth_open_setup` | Open setup in browser | פתיחת ההגדרה בדפדפן |
| `auth_setup_open_failed` | Could not open server setup in a browser. | לא ניתן לפתוח את הגדרת השרת בדפדפן. |
| `auth_rate_limited` | Too many attempts. Try again later. | יותר מדי ניסיונות. אפשר לנסות שוב מאוחר יותר. |
| `auth_unavailable_title` | Mobile sign-in unavailable | הכניסה מהאפליקציה אינה זמינה |
| `auth_unavailable_body` | Mobile sign-in is not configured on this server. Contact your server administrator. | הכניסה מהאפליקציה לא הוגדרה בשרת הזה. יש לפנות למנהל השרת. |
| `auth_no_methods` | This server does not offer a sign-in method the app can use. | השרת אינו מציע שיטת כניסה שהאפליקציה יכולה להשתמש בה. |
| `auth_storage_title` | Could not access saved sign-in | לא ניתן לגשת לפרטי ההתחברות השמורים |
| `auth_storage_body` | The app could not read or update its saved sign-in. Try again. | האפליקציה לא הצליחה לקרוא או לעדכן את פרטי ההתחברות השמורים. אפשר לנסות שוב. |
| `auth_sign_out` | Sign out | יציאה מהחשבון |
| `auth_signing_out` | Signing out… | מתבצעת יציאה מהחשבון… |
| `auth_confirm_server_title` | Change servers? | לעבור לשרת אחר? |
| `auth_confirm_server_body` | Changing servers signs you out of the current server. | מעבר לשרת אחר יוציא אותך מהחשבון בשרת הנוכחי. |
| `auth_cancel` | Cancel | ביטול |
| `auth_browser_preparing` | Preparing browser sign-in… | הכניסה בדפדפן בהכנה… |
| `auth_browser_waiting` | Complete sign-in in your browser. | יש להשלים את הכניסה בדפדפן. |
| `auth_browser_cancelled` | Browser sign-in was cancelled. | הכניסה בדפדפן בוטלה. |
| `auth_browser_unavailable` | No compatible browser is available to complete sign-in. | אין דפדפן תואם להשלמת הכניסה. |
| `auth_sign_in_failed` | Sign-in failed. Please try again. | הכניסה נכשלה. אפשר לנסות שוב. |
| `auth_sign_in_incomplete` | Sign-in did not complete. Please start again. | הכניסה לא הושלמה. יש להתחיל מחדש. |
| `auth_not_authorized` | Your account is not authorized to use Pick-a-Recipe. Contact your administrator. | לחשבון שלך אין הרשאה להשתמש ב־Pick-a-Recipe. יש לפנות למנהל המערכת. |
| `auth_provider_unreachable` | Could not reach the identity provider. Please try again. | לא ניתן להתחבר לספק הזהות. אפשר לנסות שוב. |

Map `not_authorized` to `auth_not_authorized`; `server_misconfigured` or missing S256 to `auth_unavailable_body`; `token_exchange_failed` and `temporarily_unavailable` to `auth_provider_unreachable`; `invalid_request` and `invalid_grant` to `auth_sign_in_incomplete`; `access_denied` to `auth_browser_cancelled`. Map `invalid_identity`, `server_error`, the other RFC errors, unknown codes, and unexpected Auth Tab result codes to `auth_sign_in_failed`. Never interpolate provider error codes or descriptions.

## Shared fixtures and server assertions

Point both `test` and `androidTest` Java resource source sets at `rootProject.file("../../contracts/fixtures").absolutePath`. Keep shared Kotlin helpers, but delete the copied handshake JSON. JVM tests consume these files via the classloader, as the handshake tests already do.

`contracts/fixtures/token-pair.v1.json`:

```json
{
  "access_token": "SYNTHETIC-access",
  "refresh_token": "SYNTHETIC-refresh",
  "token_type": "Bearer",
  "expires_in": 900
}
```

`contracts/fixtures/login-url.v1.json`:

```json
{
  "auth_url": "https://idp.example.test/authorize?response_type=code&client_id=synthetic-client&redirect_uri=https%3A%2F%2Frecipes.example.test%2Fauth%2Fcallback&scope=openid&state=SYNTHETIC-012345678901234567890123456789012",
  "state": "SYNTHETIC-012345678901234567890123456789012",
  "code_challenge_method": "S256"
}
```

`contracts/fixtures/auth-callback.v1.json`:

```json
[
  {"uri":"par://auth/callback?code=SYNTHETIC-code&state=s","expect":{"kind":"code","code":"SYNTHETIC-code","state":"s"}},
  {"uri":"par://auth/callback?code=a%2Bb%2Fc%3D&state=s%2Bt","expect":{"kind":"code","code":"a+b/c=","state":"s+t"}},
  {"uri":"par://auth/callback?error=not_authorized&state=s","expect":{"kind":"error","error":"not_authorized","state":"s"}},
  {"uri":"par://auth/callback?error=something_new&state=s","expect":{"kind":"error","error":"something_new","state":"s"}},
  {"uri":"par://auth/callback?state=s","expect":{"kind":"error","error":"invalid_request","state":"s"}},
  {"uri":"par://auth/callback?code=c&error=access_denied&state=s","expect":{"kind":"error","error":"invalid_request","state":"s"}},
  {"uri":"par://auth/callback?code=c1&code=c2&state=s","expect":{"kind":"error","error":"invalid_request","state":"s"}},
  {"uri":"par://auth/callback?code=&state=s","expect":{"kind":"error","error":"invalid_request","state":"s"}},
  {"uri":"par://auth/callback?error=a&error=b&state=s","expect":{"kind":"error","error":"invalid_request","state":"s"}},
  {"uri":"par://auth/callback?error=&state=s","expect":{"kind":"error","error":"invalid_request","state":"s"}},
  {"uri":"par://auth/callback?code=c","expect":{"kind":"error","error":"invalid_request","state":null}},
  {"uri":"par://auth/callback?code=c&state=","expect":{"kind":"error","error":"invalid_request","state":null}},
  {"uri":"par://auth/callback?code=c&state=s1&state=s2","expect":{"kind":"error","error":"invalid_request","state":null}},
  {"uri":"par://auth/callback?error=not_authorized","expect":{"kind":"error","error":"not_authorized","state":null}},
  {"uri":"par://auth/callback#access_token=SYNTHETIC-access&refresh_token=SYNTHETIC-refresh","expect":{"kind":"error","error":"invalid_request","state":null}},
  {"uri":"par://auth/callback?code=c&state=s#x","expect":{"kind":"error","error":"invalid_request","state":null}},
  {"uri":"par://auth/callback?code=c&state=s#","expect":{"kind":"error","error":"invalid_request","state":null}},
  {"uri":"par://recipes/42","expect":null},
  {"uri":"https://auth/callback?code=c&state=s","expect":null},
  {"uri":"par://auth/other?code=c&state=s","expect":null},
  {"uri":"par://user@auth/callback?code=c&state=s","expect":null},
  {"uri":"par://auth:443/callback?code=c&state=s","expect":null},
  {"uri":"PAR://AUTH/callback?code=c&state=s","expect":{"kind":"code","code":"c","state":"s"}}
]
```

**`tests/test_mobile_auth_contract.py`:** use fresh local and OIDC interpreters via [app_harness](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/tests/app_harness.py), following [WebView fixture tests](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/tests/test_mobile_web_session.py) and the existing [OIDC mocks](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/tests/test_mobile_auth.py:438).

1. Compare exact keys and value types on successful password login, PKCE exchange and refresh against the token fixture. Assert nonempty strings, `"Bearer"`, integer `900`, and `Cache-Control: no-store`; replace dynamic token values with synthetic placeholders **before** emitting anything to the parent test.
2. Mock discovery; fetch `login-url` using the RFC S256 vector. Compare the key/type shape, assert `"S256"` and that the URL has exactly one `state` matching the response. Assert the browser URL contains no app verifier/tokens and doesn’t receive the app’s PKCE challenge.
3. Drive real `/auth/callback` success and out-of-group error branches through mocked IdP calls. Assert `302`/`no-store`, `par://auth/callback`, exact `{code,state}` / `{error,state}` queries, and no fragment or tokens. Normalize the random code and nonce to compare against the two matching fixture rows. Exchange with the RFC verifier, assert that a second exchange is refused, and verify that replayed state stays an HTTP error rather than another app redirect. The other callback rows are consumer tests, not outputs the server is expected to generate.

PR 1’s `contracts/**` diff triggers Mobile impact; explain fixture/test-only runtime impact on both platforms and use `mobile-impact:none`. No bridge level or path config changes.

## Test ports and additional acceptance cases

| Flutter source → Kotlin target | Cases to port |
|---|---|
| [auth_callback_test](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/auth_callback_test.dart) → `AuthCallbackTest` (PR 1) | **12:** code/state; percent encoding; known error with state and localized copy; unknown error gets generic copy; neither code nor error; both; duplicate/empty code/error; missing/empty/duplicate state and error without state; fragment with tokens or with query; unrelated scheme/host/path; case-insensitive scheme/host; exported callback constant round-trips. Run the fixture rows as vectors; add the constant test separately. |
| [auth_interceptor_test](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/auth_interceptor_test.dart) → `RefreshAuthenticatorTest` (PR 2) | **15 groups, 19 inputs:** bearer attached; no session no header; 401 rotates and replays after write; refresh has no bearer; refusal **400/401** clears/emits/no replay; **timeout/503/malformed 200** keeps pair and propagates refresh failure; lost response retries the same refresh token; logout 401 neither bearer nor retry; password 401 never refreshes; held refresh after sign-out cannot restore; held refresh **401/200** after replacement neither clears nor borrows the new pair; delayed original 401 after replacement/switch never spends the new token; replay at most once; parallel 401s spend once; non-401 passes unchanged. |
| [token_store_test](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/token_store_test.dart) → `SessionStoreTest`, `SessionManagerTest` (PRs 1/2) | **7:** full pair round-trip; no record; partial pair rejected; clear both halves; conditional replace/clear only for expected pair; generation changes on sign-in and sign-out, including empty clear, not rotation or failed CAS; no plaintext credential storage. The last replaces Flutter’s namespaced key assertion with raw ciphertext inspection and filename-AAD verification. |
| [pkce_test](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/pkce_test.dart) → `PkceTest` (PR 1) | **2:** fresh 43-character unpadded base64url verifier; RFC 7636 Appendix B exact verifier/challenge. |
| [pending_sign_in_test](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/pending_sign_in_test.dart) → `PendingSignInStoreTest` (PR 1) | **4:** complete record round-trip; invalid serialized payload reads empty after recovery; each missing required field reads empty; future-dated record expires. Add exact ten-minute boundary. |
| [auth_controller_test: signIn](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/auth_controller_test.dart:126) → `OidcSignInTest` (PR 4) | **6:** persist then launch exact URL; challenge derived from stored verifier; missing S256 opens nothing; mobile auth disabled explained; no browser reports error and drops that attempt; duplicate tap spends one nonce. |
| [auth_controller_test: signInWithPassword](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/auth_controller_test.dart:215) → `LaunchViewModelTest` (PR 3) | **11:** persist pair and adopt identity; platform/device label; rejection stores nothing; throttle text verbatim; SSO-only rejection; discard new pair `/me` won’t vouch for; failed fresh `/me` revokes remotely; replacement revokes retained pair; missing logout endpoint does not stop new sign-in; failed login preserves retained pair/resume; duplicate submit sends one request. |
| [auth_controller_test: completeSignIn](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/auth_controller_test.dart:467) → `OidcSignInTest` (PR 4) | **18:** exchange with stored verifier and adopt identity; no bearer on exchange replacing retained pair, then revoke old; rejected code leaves retained pair; exchange 401 never refreshes; timeout never retries and new attempt works; matching provider error ends attempt; wrong-state code/error, missing state, fragment and unrelated link leave live attempt; never redeem at another server; matching callback without code ends; exchange 503 explains disabled mobile auth; sign-out wins during claim; expired attempt dropped; double delivery exchanges once; cold-start callback loads storage; late pair after sign-out revoked, not stored; late pair after switch dropped; failed stale `/me` cannot clear newer account; fresh unverified pair discarded. |
| [auth_controller_test: restore](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/auth_controller_test.dart:855) → `LaunchViewModelTest` (PR 3), pending expiry in `OidcSignInTest` (PR 4) | **8:** prune expired pending on startup; no pair goes to sign-in; stored pair checks `/me`; rejected pair clears; silent rotation keeps session; outage retains pair and Retry restores; double Retry sends one `/me`; unreachable server retains pair. |
| [auth_controller_test: signOut](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/test/auth_controller_test.dart:995) → `SessionManagerTest`, `LaunchViewModelTest`, `OidcSignInTest` (PRs 2–4) | **4:** remote logout before clear, with refresh body/no bearer; sign-out clears pending attempt and later callback can’t exchange; failed remote logout still clears device; refresh expiry stays local. |

Use `mockwebserver3` and barriers for concurrency rather than sleeps. Add focused Android-specific assertions: off-origin and same-origin/different-base bearer isolation; no redirects or automatic code replay; final protected replay 401 clears current only; a failed disk write cannot release a replay; real Keystore round-trip across a fresh store, tamper/wrong AAD/deleted alias recovery, and both backup allowlists. Add startup tests for gate order, boolean flags, generic provider-name fallback, same-base picker cancellation, and old-server logout before saving a different base. Exercise fallback resume before/after callback, both Auth Tab result paths, rotation without relaunch, and one exchange if both callback paths deliver.

## Verification for the implementer and coordinator

From the repository root, using the [Android toolchain configuration](/home/node/.t3/worktrees/repo/t3-65da8959-3c7339dd874a12ea/mobile/android-next/README.md):

```bash
export JAVA_HOME="$HOME/.local/jdk-17"
export ANDROID_HOME="$HOME/android-sdk"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/platform-tools:$PATH"

# Only if SDK packages are missing:
"$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" --sdk_root="$ANDROID_HOME" \
  "platforms;android-37.1" "build-tools;37.0.0" "platform-tools"

(cd mobile/android-next && ./gradlew --no-daemon \
  :app:testDebugUnitTest :app:assembleDebug :app:assembleDebugAndroidTest :app:lint)

# In the project's Python environment; install requirements-dev.txt if missing.
python -m pytest -q tests/test_mobile_auth_contract.py tests/test_mobile_auth.py \
  tests/test_mobile_password_login.py tests/test_mobile_refresh_families.py \
  tests/test_mobile_web_session.py tests/test_parity_contract.py
```

On the owner’s Mac, use the actual SDK path if it’s `$HOME/Library/Android/sdk`. With only the intended test emulator connected, run `(cd mobile/android-next && ./gradlew --no-daemon :app:connectedDebugAndroidTest)`. If other devices are connected, target the owner’s emulator without closing other sessions:

```bash
adb devices -l
export ANDROID_SERIAL=emulator-5554  # replace with the owner's actual serial
adb -s "$ANDROID_SERIAL" install -r \
  mobile/android-next/app/build/outputs/apk/debug/app-debug.apk
adb -s "$ANDROID_SERIAL" install -r -t \
  mobile/android-next/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb -s "$ANDROID_SERIAL" shell am instrument -w \
  com.pickel.pickarecipe.debug.test/androidx.test.runner.AndroidJUnitRunner
```

**Local Flask end-to-end.** No spike `serve.py` or frontend build is required for password sign-in. Run this from the repo root on the Mac that hosts the emulator, in the Python environment above:

```bash
export DATA_DIR="$(mktemp -d)"
export AUTH_MODE=local HOST=127.0.0.1 PORT=5006 FLASK_DEBUG=false
export SESSION_COOKIE_SECURE=false TRUST_PROXY=false
export FLASK_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python ui/app.py
```

In a second terminal:

```bash
curl -fsS http://127.0.0.1:5006/api/app/handshake
adb -s "$ANDROID_SERIAL" reverse tcp:5006 tcp:5006
```

1. On the owner’s emulator, open `com.pickel.pickarecipe.debug` using T3 `device_list` → `device_open` → the returned `agent-device` command. Use it for app/browser interactions and `device_screenshot` for inspection. Select `http://127.0.0.1:5006` in the app, or use `http://10.0.2.2:5006` instead of reverse. Confirm the HTTP warning, password-only form, and `409` setup action. Open `http://127.0.0.1:5006/setup` in the Mac browser to create a disposable account.
2. Try a wrong password, then a correct one. Confirm a password manager can fill both fields and is prompted to save only after a successful password response. Verify `/me` leads to Main, then relaunch and confirm no password prompt. Switch the app to Hebrew and check layout, keyboard, and provider/address text direction.
3. Stop Flask and relaunch: the handshake can block, but must not clear the pair. Restart in the same shell with the same data and keys; Retry should restore. The JVM test covers the narrower outage *after* handshake succeeds, during `/me`. To exercise real rotation, let the access token expire (900 s plus server leeway), then relaunch; `/me` should succeed through refresh without prompting. Revoke that device from server administration and verify the next `/me` returns to sign-in. Test offline **Sign out** independently.
4. Run a second disposable Flask instance on `5007` with distinct data and keys; reverse that port too if needed. Verify cancelled server change preserves the first session; confirmed change revokes on the first instance before saving the second address and shows the second server’s sign-in.
5. On a disposable OIDC-enabled instance with an emulator-reachable HTTPS issuer and registered Flask callback, verify named SSO, Auth Tab success/cancel, and fallback with a Custom Tabs browser without Auth Tab support. Cover rotation while the browser is open, process recreation before return, a late fallback callback, and double delivery. With Flutter installed alongside debug Kotlin, verify the fallback chooser: wrong-app delivery must not sign in either app. The local-only Flask instance does not validate these browser paths.

## Risks and open questions

- **Browser behavior needs real-device evidence.** The documented APIs are available on AndroidX Browser; capability depends on the selected browser. Get an approved disposable OIDC instance and a fallback browser on the owner’s emulator before calling PR 4 device-verified. Keep the mandated `par` scheme; the fallback can be intercepted by another installed handler, but the code is unusable without the stored verifier.
- **Browser cancel is best-effort on fallback.** A replayed/expired state may leave a Flask JSON page in the browser with no app result. Returning to the app must let the user restart, not infer successful sign-in. Keep only the live pending record; never retry the exchange.
- **Rotation can succeed on the server while the response or disk write fails.** Preserve the pair, surface a retryable failure, and rely on the server’s 60-second grace window. Do not simulate success or replay with a pair that never reached disk. Verify key invalidation and recovery on real Android, not just JVM JCE.
- **Offline logout is local only.** An unreachable issuing server cannot revoke the family immediately; changing servers must still never send an old credential to the replacement. P2-5 must use this same process and graph; a separate process would need a different single-writer design.

**סיכום בעברית:** התוכנית מחלקת את הכניסה ל־Android לארבעה PR-ים: תשתית אימות, ניהול חיבור ורענון, כניסה בסיסמה, ולבסוף כניסה דרך הדפדפן.  
היא כוללת את מצבי המסך, המחרוזות בעברית ובאנגלית, מקרי הבדיקה ותרחישי האימות באמולטור. לא נדרשים שינויי שרת או iOS.

## Changes from the plan

Recorded by the implementer; everything not listed here follows the plan.

### PR 1 (auth core)

- **Split in three stacked PRs.** Built as planned, PR 1 measured about 2,050 hand-written changed lines, besides this plan, against the 550–620 estimate. Following the split guidance, it lands as `t3/p1-2a1-android-auth-fixtures` (`AuthContracts.kt`, the three fixtures, `tests/test_mobile_auth_contract.py`, the Gradle resource change, the deleted handshake copy, and `AuthCallback` with its test beside the callback fixture), `t3/p1-2a2-android-auth-storage` (cipher, envelope, `SessionStore`, their JVM tests and `AuthStorageDeviceTest`) and `t3/p1-2a-android-auth-core` (`PendingSignInStore`, `AuthApi`, `Pkce` and their tests). The plan copy is still the first commit, and `AuthContracts.kt` the first code commit, of the stack.
- **Callback copy without strings.** The string resources arrive in PRs 3 and 4, so PR 1 maps callback error codes to a `CallbackProblem` enum with `callbackProblem(error)`, using the plan's mapping. `AuthCallbackTest` checks that mapping instead of the localized text; PRs 3 and 4 map the enum to `auth_*` strings.
- **Retry before reset.** On API 29–36 a busy keystore throws what a broken key throws: keystore1 a `ProviderException` (`KeyStoreConnectException`), keystore2, after its own single 50 ms retry, `UnrecoverableKeyException`, `InvalidKeyException` or `IllegalBlockSizeException`. So only a bad GCM tag (`AEADBadTagException`: a changed or moved record, or a key that is gone and is regenerated on next use) or a malformed payload resets a record at once. Any other `GeneralSecurityException` or `ProviderException` is tried again after 100 ms, and the corruption handler keeps the key, so DataStore's confirming read before it resets is one more try with the same key. A key is replaced only when it fails both encryptions of a write and the file holds no record; when the read before the update opened a record, the record and the key stay and the write throws `IOException`, which the caller can retry. An `IOException` (disk, or loading the keystore) is surfaced.
- **Recovered once.** DataStore keeps a reset value in memory until the next write, so `StoreRead.Recovered` would repeat on every read, even after `clear()`. Only the first read after a reset reports it; later reads return `Empty`, so PR 2's `load()` can't clear a newer pending sign-in on a stale report.
- **Result details the plan left open.** `AuthResult` adds `PkceUnsupported` (login-url without the exact `S256` acknowledgment) and `Rejected.setupRequired` (password `409` with `setup_required: true`). A password `429` keeps at most 200 code points of `error`, with control and format characters removed, and accepts `Retry-After` only as 1–6 decimal digits. `providerName` returns null on any failure, and otherwise the name cleaned like the device label and capped at 64 code points.
- **Expired claims.** `takeIfMatch` removes a matching record even when it has expired, and then returns null.
- **Bad escapes.** A callback URI with a malformed percent escape parses to null, not to an `invalid_request` error without a state. Neither can end an attempt, and null is what `java.net.URI` gives on the JVM before the query is decoded.
- **Tests.** The logout test waits for the real five-second deadline. `AuthStorageDeviceTest` and the callback vectors in `DeviceRuntimeTest` compile under `assembleDebugAndroidTest` but have not run on a device or emulator yet.

### PR 2 (process session and refresh)

- **Split in two stacked PRs.** PR 2 measured about 1,150 hand-written lines. It lands as `t3/p1-2b1-android-session-manager` (`SessionManager`, in-memory test stores, `SessionManagerTest`) and `t3/p1-2b-android-session-refresh` (`SessionHttp.kt`, `AppGraph`, `PickARecipeApplication`, the manifest `android:name`, `RefreshAuthenticatorTest`).
- **What makes a ticket stale.** A new attempt, a claimed callback, an install, a sign-out or a change of server. A local expiry of a retained pair doesn't, so a sign-in in progress survives it. `AuthTicket.generation` is the generation when the ticket was made, for the UI's own check.
- **Cold starts keep the attempt.** `selectServer` clears the pending record only when one server replaces another, not on the first selection at startup, so a callback that cold-starts the app can still be claimed. `claimCallback` returns null while a sign-out is in progress, and gives the claimed record a fresh ticket. It notes the attempt before taking the record and checks it again before issuing the ticket, so a sign-out that fences while the record is being taken wins: the record stays taken and nothing is issued. It checks the attempt, not the generation, because a local expiry moves the generation without ending a sign-in.
- **Recovery publishes no session.** As planned, a `load()` that recovers either record clears both. It then publishes no session, even one that read intact, rather than the session it read before the clear.
- **Install.** `install` ends a retained family on its own server, best effort, while it holds the write lock, and checks the ticket again before writing. A pair it can't install is revoked on the same server or dropped after a switch. A pair whose write fails is revoked too, and the `IOException` is rethrown.
- **Sign-out.** `SignedOut` is emitted when a session is fenced, before the remote logout and the disk clear; a sign-out with no session emits nothing, so concurrent sign-outs signal once. Events aren't replayed, so PR 3 routes on `state` and reads the event only for its reason. `signOut` returns false when `expected` is no longer the generation. It clears the browser attempt and the session independently. When both clears fail, it throws the session clear's failure, with the attempt clear's suppressed. After a failed session clear, the next `load()` finishes the clear before reading, so the revoked pair is never adopted again; that clear removes only the session, not a browser attempt started since. After a failed attempt clear, no callback can claim the record until a clear succeeds, and the next `load()` retries it.
- **`NonCancellable` sections.** Once `signOut` has fenced, its remote logout and disk clear run under `NonCancellable`, and so does `clearIf`'s clear. `install` runs entirely under `NonCancellable`, from the retained logout through the publish or the revoke. A cancelled caller can't leave a fenced session on disk or a new pair neither stored nor revoked.
- **Five seconds bounds one logout, not the whole operation.** Each logout has its own five-second call deadline, which starts when OkHttp runs the call, not when it's queued on the dispatcher. So a sign-out or install has no end-to-end bound: an install can wait for the retained logout, fail its write, then wait for a second logout to revoke the new pair, with dispatcher queue time, waits for the write lock and disk time on top. The deadline is set in PR 1's `AuthApi`; starting it before the call is queued would be a change there.
- **`replace` returns the snapshot.** It returns the new `SessionSnapshot`, or null, instead of a Boolean, so the authenticator replays with exactly the pair it persisted.
- **Late rotated pairs.** A refresh that answers 200 after its session was signed out or replaced, which changes the generation, is revoked on the same server, best effort and in the background so joiners don't wait, and dropped after a switch. A miss within the same generation is never revoked: another refresh rotated the session, and the server's grace window may have handed out the same live pair. That caller replays with the current pair instead. The plan specified revocation only for late sign-in pairs.
- **One flight per manager.** `authorizedClient(...)` is internal and `AppGraph` builds it once; other clients derive from it with `newBuilder()`, which keeps the same authenticator and flight. Under the flight lock, a caller compares the snapshot it read with the current one before joining or starting a flight: a rotation in the same generation replays with the current pair, and anything else is `SessionChangedException`. A caller waiting for another caller's refresh stops when its own call is cancelled or times out, without stopping the refresh, and otherwise after 30 s with `RefreshFailedException`. `BearerInterceptor` puts the call in the `SessionTag`, and the wait listens for its cancellation through `Call.addEventListener`; OkHttp cancels a call when its timeout fires.
- **The replay tag replaces `priorResponse`.** The plan refused a second replay when `priorResponse != null`, but OkHttp's own retry of a 408, or of a 503 with `Retry-After: 0`, sets it too. The authenticator now marks its replay with `SessionTag(generation, replayed = true)` and refuses only that.
- **A refused replay keeps the pair.** The plan, and the session contract in `mobile/README.md`, clear the pair when the protected replay is refused. A 401 on the replay doesn't prove the family is dead: during a rollout, a replica without mobile auth configured answers 401 to a pair another replica just rotated. So the replay is still made at most once, but its 401 keeps the pair and fails with `RefreshFailedException`, which the caller can retry. Only a refused refresh (400 or 401 from `/refresh`) ends the session, so a family that really is dead ends at the next call's refresh. This reverses the previous round's decision to end the session on a refused replay with a freshly rotated pair. A failed disk clear after a refused refresh surfaces as `RefreshFailedException`.
- **What `/me` sees.** Through `authorizedClient()`, `RefreshFailedException` and `SessionChangedException` reach `AuthApi.me` as `AuthResult.Transport`. PR 3 tells a changed session apart by comparing the generation.
- **A smaller graph.** `AppGraph` holds only the auth pieces: `userAgent`, `authApi`, `sessionManager` and `authorizedClient()` (10 s connect, 30 s call). `LaunchActivity` keeps constructing its own `ServerStore` and `HandshakeClient` until PR 3 moves it onto the graph.
- **Tests.** The refresh timeout input uses a stalled MockWebServer response and a 500 ms call timeout on the test's client. Races are driven with latches, barriers, a held store write or record take and a flight lock that holds one chosen thread, never sleeps. The joiner's deadline test gives the joining call a 500 ms call timeout while the first caller's refresh is held. Mutation runs confirmed that removing each guard in `SessionHttp.kt` and `SessionManager.kt` fails at least one test.

### PR 3 (startup, local sign-in and logout)

- **Split in two stacked PRs.** PR 3 measured about 1,020 changed lines. It lands as `t3/p1-2c-android-password-sign-in-1` (`Handshake.authOptions()`, the new block reasons, restore with `/me`, Main's sign-out and change-server entries, the server-change confirmation, picker Cancel, the sign-in screen without its form, and their tests) and `t3/p1-2c-android-password-sign-in-2` (the password form, `submitPassword`, `acceptPair`, Autofill, the setup action, the 429 lock, and the `signInWithPassword` port).
- **Main's entries on `LaunchActivity`.** Main's **Sign out** and **Change server** are entry points on `LaunchActivity`: `signOutIntent(context)` and `changeServerIntent(context)` (or `signOut(context)` / `changeServer(context)`), which clear the task so Back can't reach a stale Main. Main's sign-out stub now calls `signOut(context)`; its change-server stub already used `changeServerIntent`. `signInIntent(context)`, Main's sign-in over a running Main, keeps the task and its result contract: the saved server's restore or sign-in, then always `RESULT_CANCELED` with `EXTRA_SERVER` until a native session also makes a web session. `LaunchActivity` is exported, so an entry or a sign-in counts only when the intent carries a token made in this process; any other intent starts normally. The navigator owns the active-generation guard and routes a local expiry while Main is up (it watches `SessionManager.state`). `auth_sign_out` arrives with the navigator's button, since lint fails on an unused string.
- **Sub-paths and Cancel.** A saved server under a sub-path this build refuses is never a Cancel target: the picker offers no Cancel for it, and the confirmation's Cancel goes back to the picker.
- **Sign-out entry loads first.** The sign-out entry calls `load()` before `signOut()`, so a sign-out after the process was recreated still revokes the stored pair on its server.
- **OIDC-only servers.** Per the plan, a server with `local_auth` off and `oidc` on still restores a stored pair, but shows `Blocked(NoAuthMethods)` instead of an empty sign-in screen until PR 4. `SignInScreen` has an `onSso` slot whose button shows only when the server offers OIDC and a handler is passed; `LaunchActivity` passes none until PR 4 (a `TODO(P1-2 PR 4)` marks the spot), so no dead button ships. `sso_provider_name` is fetched in PR 4, with the provider-label string.
- **The form stays up while a submit runs.** The password form shows its progress instead of a separate `SubmittingPassword`/`VerifyingNew` screen, so the Autofill commit on a valid 200 lands before the form leaves. Fields are kept enabled during the submit (edits are reverted) so they stay in the Autofill context.
- **A failed install retries the restore.** When `install` can't write, the manager has already revoked the new pair, so **Try again** on `Blocked(AuthStorage)` reruns the restore rather than the install.

### PR 4 (OIDC and lifecycle)

- **Split, and the wiring later.** PR 4 lands without `LaunchActivity`, `LaunchViewModel` or `SignInScreen` changes, as `t3/p1-2d-android-oidc-1` (`OidcSignIn`, two `SessionManager` additions, `OidcSignInTest`) and `t3/p1-2d-android-oidc-2` (`BrowserSignInLauncher`, `AuthRedirectActivity`, the manifest, theme and Gradle changes, the problem copy and `AuthRedirectDeviceTest`). The startup integration follows on PR 3.
- **Result shapes.** `begin` answers `Launch(request)`, `Failed(problem)` or `Ignored` (a second tap while preparing, or an overtaken attempt). Completion is `Ignored`, `Ended(problem)` or `Issued(ticket)`: `OidcSignIn` calls the injected `acceptPair(ticket, pair)` itself, so the pair never leaves the coordinator. A pair that arrives after the caller was cancelled is revoked on the same server.
- **`SessionManager`.** `isCurrent(ticket)` is public, so a browser result for an overtaken attempt (including a fallback "cancel" after the callback was claimed) is ignored. `abandonSignIn(ticket)` ends the current attempt and clears its record, for a failed launch and the in-app **Cancel**; a failed clear blocks claims like a failed sign-out clear.
- **Problems.** `CallbackProblem` gains `BrowserUnavailable`, which `callbackProblem` never returns. A login-url `503` or missing S256 is `Unavailable`; a refused exchange is `Incomplete`, a `503` `Unavailable`, and a timeout or malformed reply `Failed`. An Auth Tab callback that matches no attempt ends the wait as `Incomplete` without touching the live attempt.
- **Strings.** Only the seven strings `CallbackProblem.messageRes()` uses are added; the sign-in screen's strings come with the UI. `auth_unavailable_body` and `auth_sign_in_failed` may also come with PR 3: keep one copy when merging.
- **Tests.** `AuthRedirectDeviceTest` compiles under `assembleDebugAndroidTest` but has not run on a device or emulator yet.

### PR 4 wiring (`t3/p1-2e-android-oidc-wiring`)

- **One effect channel.** `LaunchViewModel.browserEffects` carries `Open(request)` and `Handled(claimed)` to `LaunchActivity`, which owns the `BrowserSignInLauncher` and collects while started. The channel is not replayed, so a recreated activity never opens the browser again. The activity sends Auth Tab results and fallback cancels to `browserReturned`, a failed launch to `browserLaunchFailed`, and `callbackFrom(intent)` from `onCreate` and `onNewIntent` to `callbackArrived`. It answers each forwarded callback with `callbackHandled` when `Handled` arrives.
- **Callbacks wait for the gate.** A callback is answered only after `restore` has run `selectServer` and `load` for the checked server. One that arrives earlier, as on a cold start, is queued and answered before the ordinary restore; one that claims nothing leaves startup as it was. A check of another server or **Change server** closes the gate again. The view model's `BrowserRequest` doesn't survive process death; the stored attempt does, and an Auth Tab callback that arrives with no request goes through the same queue.
- **Screens.** `LaunchState.Browser(waiting)` shows `auth_browser_preparing` / `auth_browser_waiting` with **Cancel**. `SignIn.ssoProblem` carries a `CallbackProblem` for `messageRes()`. A `begin` that is `Ignored` goes back to the form. A claimed pair goes through the password path's `acceptPair` (`/me` with the new pair, then install), then hands off.
- **OIDC-only servers** get the form without the password fields, with the SSO button only.
- **Serialized launch model.** Every operation that can touch the session (startup, `submit`, the picker's **Cancel**, **Change server**, retry, password and SSO sign-in, **Cancel**, sign-out, each callback and browser outcome) is queued behind one `Mutex` in `LaunchViewModel`, so at most one runs at a time. A user intent first cancels the queued and running cancellable work, which stops at its next suspension and never inside a commit. Callbacks, browser outcomes, **Change server** and **Cancel** are never cancelled: a later intent waits for them. There is no flow counter and no shared exchange slot; a completion routes only from inside its own operation.
- **Fenced at the source.** `SessionManager.abandonAttempts()` ends every attempt and ticket at once, with or without a `BrowserRequest`, and makes the stored record unclaimable; `clearAbandoned()` then removes it under `NonCancellable`. **Change server**, **Cancel** and the SSO button call it synchronously, before their operation is even queued. `beginSignIn` fences the old attempt before its clear, which also runs under `NonCancellable`. `install` refuses, under its own mutex, a ticket fenced before its commit starts, so a stale flow never revokes or replaces the retained pair; once the commit has started, an abandon lets it finish and the commit's end fences every ticket. An accepted claim switches the screen to `Working` (nothing to cancel) at once; `onClaimed` refuses it only if its operation was cancelled. An `Ignored` browser outcome leaves the screen as it is.
- **Both pickers fence.** **Change server** in the launch screens and Main's **Change server** entry both end every browser attempt (`abandonAttempts`) before anything is queued, and show the picker only once `clearAbandoned` has removed the record from disk. If that clear fails they block on `AuthStorage`, and Try again repeats it: the in-memory fence alone wouldn't survive a restart. So a callback for an attempt that was live when Main restored its session can't be claimed when the picker's **Cancel** rechecks the saved server.
- **One hand-off.** `Ready` is published only by `handOff`, from the restore's `/me` and from `acceptPair`. It first answers the callbacks accepted while its operation ran, so one that routes owns the screen and the activity can't finish under a claim in progress. It then publishes only if no user intent was queued after its operation: each intent bumps a counter, and an operation remembers the value it was queued at. A commit that has already started still finishes, as above, but the newer intent's operation routes.
- **Callbacks in check survive rotation.** `BrowserWait` counts forwarded callbacks not yet answered and saves the count with a per-process token, so a rotation mid-check reports no cancel; after process death the count is dropped, since nothing will answer them.
- **Callback queue.** Each callback is judged against the stored attempt's state (`SessionManager.attemptMatches`): at arrival once the record has been read, else after one shared `readAttempt`, which every callback that arrives meanwhile waits for. One without a state, a duplicate state, or one that can't match is answered as unclaimed. Matches queue in arrival order, one per state. There is no count cap, so no number of strays can push out a valid callback: the unread wait is bounded in time instead, at 5 s for the read, after which the callbacks still unjudged stay queued for the claim, which checks them itself, and the next arrival reads again. An abandoning intent answers the queue as unclaimed, since it ends the flow those callbacks belong to.
- **A recovery is reported once.** `load()` consumes the reset that `readAttempt` noted before combining it with its own reads, so a load that also finds a reset session record can't leave the flag set to clear the next sign-in.
- **A failed claim keeps its callbacks.** If claiming a queued callback, or an Auth Tab callback, hits a storage error, the view model blocks on `AuthStorage` and puts that callback and every one not yet answered back at the front of the queue, unanswered: the browser won't send them again, and with no `Handled` the fallback's `BrowserWait` can't report a cancel over the block. Try again restores and drains them again; **Change server**, the SSO button and **Cancel** answer them as unclaimed.
- **Failed Cancel.** If **Cancel** can't clear the stored attempt, the attempt stays unclaimable, and Try again repeats the clear (`SessionManager.clearAbandoned`) and returns to the form only once it succeeds, so process death can't revive the attempt.
- **Label strings.** The plan's `auth_sso_provider` / `auth_sso_generic` became `auth_sso_continue_named` ("Continue with %1$s") and `auth_sso_continue`. `auth_sso_generic` is removed. Lint's typo check rejects the plan's "Complete sign-in in your browser." (the repeated "in"), so `auth_browser_waiting` reads "Finish signing in with your browser."; the Hebrew copy is the plan's. `sso_provider_name` is fetched once per server while the form shows.
- **Tests.** Twenty-seven JVM tests in `LaunchViewModelTest` cover the browser sign-in in the view model, fourteen of them the serialized model's races and fences, and `SessionManagerTest` covers the begin and abandon fences and the one-time recovery report. Reverting each review fix fails at least one of them. `AuthRedirectTest` covers `BrowserWait` across recreation. The activity wiring has no JVM test, since the project has no Robolectric, and is not device-verified yet.
