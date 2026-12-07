# Pick-a-Recipe for Android (Kotlin)

The Android app: a native shell around the web app (see the root
`AGENTS.md`). It replaced the Flutter placeholder in P1-11, with the same
package and signing key, so it updates earlier installs in place.

Parity: AGENTS.md has every change reach both native apps. iOS: deferred by
owner decision 2026-12-02, so this app goes first.

## Setup and CI

Needs JDK 17, build-tools 37.0.0 and the platform named by `par.compileSdk` in
`gradle.properties`, which is the one compile-SDK switch for Gradle and CI:

```bash
sdkmanager "platforms;android-37.1" "build-tools;37.0.0" "platform-tools"
echo "sdk.dir=$HOME/android-sdk" > local.properties
./gradlew assembleDebug assembleDebugAndroidTest testDebugUnitTest lint
```

`par.buildTools` in `gradle.properties` names the build-tools version for both
Gradle and CI. Use those tasks rather than `./gradlew build`, which also builds
the release variant and so needs the release inputs below.

The root `.gitignore` ignores `lib/ env/ dist/ downloads/ tmp/ target/ output/
parts/ var/` at any depth, so don't use those names for Kotlin packages or
source folders.

CI's `Android app (Kotlin)` job runs the same tasks. On a pull request it builds
only when `mobile/`, `contracts/`, `ui/frontend/src/lib/native/` or `ci.yml`
changed, and passes otherwise. Each build uploads the debug APK as the
`android-debug-apk` artifact, kept for 14 days. Pushes and dispatches skip the
build the same way when no Android input changed since the previous commit
(push) or since the branch left main (dispatch). The job then checks that a
release build without inputs fails with the expected message.

## Debug signing

Debug builds are signed with `app/debug.keystore`, committed on purpose so that
each CI debug APK installs over the previous one. **This key is public and only
for debug builds** (alias `androiddebugkey`, passwords `android`, as Android's
own debug key). `verifyReleaseInputs` refuses it as a release keystore, so a
release build can never be signed with it.

## Debug and release identity

Debug builds are `com.pickel.pickarecipe.debug`, named "Pick-a-Recipe (dev)",
and install next to the released app. Release builds are
`com.pickel.pickarecipe`.

## Release builds

They need `-PversionCode` and `-PversionName` from the release tag,
`-Ppar.signingKey` naming the key set, and that set in `key.properties`
(see `key.properties.example`): `apk` for the GitHub APK, signed with the app
signing key; `upload` for the Play AAB, signed with the Play upload key.

```bash
tag=v26.12.03-2
code="$(python3 ../../scripts/version_code.py -- "$tag")"
./gradlew :app:assembleRelease -Ppar.signingKey=apk -PversionCode="$code" -PversionName="${tag#v}"
./gradlew :app:bundleRelease -Ppar.signingKey=upload -PversionCode="$code" -PversionName="${tag#v}"
```

`verifyReleaseInputs` fails the build and lists what is missing, including a
keystore whose certificate is not the one pinned for its set. There is no
unsigned or debug-signed fallback. Debug builds and lint need none of this.

## Startup

`LaunchActivity` reads the saved server and checks it with
`GET <server>/api/app/handshake` before anything else, sending no cookies or
credentials and following no redirects. `StartupGate` applies, in order:

1. No answer, a redirect, or a status other than 2xx and 404: "could not check
   the server" (a certificate problem gets its own text, never a bypass).
2. 404: the server is too old, or the address is wrong.
3. A reply in a newer `schema`: update the app. Anything else unreadable:
   "server not recognized".
4. `min_app_build.android` above this build: update the app. Debug builds log
   this and carry on.
5. `bridge_api.max` below 1: update the server. `bridge_api.min` above the app's
   level (`APP_BRIDGE_LEVEL`, 2): update the app.

Back from the background, `MainActivity` asks the handshake again
(`update/ResumeCheck.kt`), at most once a minute, the startup check
included. A failed or unreadable reply, a 404 included, is silent. A newer
`schema` and rules 4 and 5 go back through `LaunchActivity`, which shows the
startup screen. A new `web_build` offers Reload in a banner above the tabs;
a `bridge_api.max` above the app's level offers Update, which opens Google
Play for a Play install and the GitHub release page otherwise. A server back
on the pages' build withdraws Reload, and a sign-in over the running shell
keeps the pages' build, so a pending Reload stays.

Only an address that passes is saved. Then the WebView must be major 111 or
later, or the app sends the user to Google Play. An address without a scheme
means HTTPS; the picker warns, with an open padlock, when an address is HTTP.
Choosing a different server than the saved one asks first, and signs out of
the old server before the new address is saved; Cancel rechecks the saved one.

Next, sign-in. The handshake's `mobile_auth` must be `true`, and `local_auth`
or `oidc` too (only a JSON `true` counts), or startup stops before any auth
call. A stored pair for another server is ended on that server, never sent to
this one. A stored pair is checked with `/api/mobile/me`; if that can't be
answered, the pair stays and the sign-in screen offers Try again. Without a
pair the password form shows, with Autofill hints, and only a valid 200
commits the Autofill context. A new pair that `/me` won't vouch for is revoked
and dropped. Only then does `MainActivity` open. The browser sign-in (OIDC)
arrives with P1-2 PR 4; until then a server that offers only OIDC stays
blocked. Main's **Sign out** and **Change server** start
`LaunchActivity.signOutIntent` / `changeServerIntent`, which clear the task;
those entries work only from intents built in the app's own process.

The JVM tests read their contract fixtures straight from `contracts/fixtures`,
the same files the server's tests check, so there are no copies to keep in
step. The device tests in `app/src/androidTest` read the handshake fixture and
the callback vectors from there too, to run them on Android's own parser
classes. With an emulator or device attached,
`./gradlew connectedDebugAndroidTest` runs the device tests.

## Sign-in storage

The signed-in session lives in `files/datastore/session.pb`, one record
encrypted with AES-256-GCM under its own AndroidKeyStore key (no StrongBox, no
user-authentication requirement): a version byte, a random IV, then the
ciphertext, with the file name as associated data. A record that fails its GCM
tag, because it was changed or moved or its key was lost, is reset without an
error and the user signs in again. Any other keystore error is retried after a
pause first, since a busy keystore reports the same errors as a broken key,
and a record that opened is never reset because the next write failed. A disk
error is reported and nothing is reset. Tokens are never logged and never
decoded.

A browser sign-in in progress lives in `files/datastore/pending-sign-in.pb`,
kept the same way under a key of its own, so that a callback can still be
claimed after Android kills the app while the browser is in front.

The auth endpoints use a client that sends no cookies or bearer, follows no
redirects and never resends a request, so a password or one-time code goes
out once. The server's session contract is in
[docs/mobile.md](../../docs/mobile.md#session-contract).

`PickARecipeApplication` owns one `AppGraph` per process, and its
`SessionManager` is the only writer of both records. Every activity, and the
share activity planned for P2-5, uses that graph; never move a component into
another process. `authorizedClient()` attaches the bearer only to the selected
server's scheme, host, port and base path, refreshes once on a 401 (concurrent
401s share one refresh), and persists the rotated pair before replaying. Only
a refused refresh signs out locally. A replay refused again, a timeout or a
server error keeps the pair so the same refresh token can be tried again.
Derive any other client from it with `newBuilder()` so it shares that refresh.

## Browser sign-in

Single sign-on uses PKCE S256 only: the app opens nothing unless the
login-url reply acknowledges `S256`, and it stores the attempt before opening
the browser. The browser is a visible HTTPS handler that also serves Custom
Tabs, preferring Chrome when it supports Auth Tab, and the launch is pinned to
the package that was probed.

- **Auth Tab.** The browser returns `par://auth/callback` as an activity
  result; a cancel re-enables sign-in without an exchange.
- **Custom Tab fallback.** The callback arrives at `AuthRedirectActivity`
  (translucent, no history, not in recents), which drops any URI with a
  fragment, forwards only the parsed code, state and error to `LaunchActivity`
  and finishes. Coming back to the app without a callback the attempt claims
  counts as a cancel. A cancel keeps the attempt, so a late callback still
  signs in; starting again, cancelling in the app, signing out or changing
  server ends it.

Either way the callback is claimed once, for the selected server, within ten
minutes, and its code and verifier go only to the server that started it.
Another app that registers `par://` can see a code but can't use it without
the verifier, which never leaves the device.

## Network trust

The server is chosen at runtime, so `network_security_config.xml` applies
one policy to every host the app or its WebView contacts, not only the server
the user picked. The owner signed this off for release builds on 2026-12-02:

- **Cleartext is allowed**: many self-hosted servers are plain HTTP on a LAN,
  and Android cannot limit cleartext to private addresses.
- **User-installed CAs are trusted** next to the system ones, for servers signed
  by the owner's own CA. Any CA on the device, including one installed by device
  management (MDM), can therefore intercept the app's HTTPS traffic.

Nothing else is relaxed: no custom trust manager, bypass or trust on first use.

## Backup

Only the saved server address (`files/datastore/server.preferences_pb`) is
included in cloud backup and device transfer (`data_extraction_rules.xml`,
API 31+; `full_backup_content.xml`, API 29-30). Everything else, including
the sign-in records and their keys, stays on the device.

## Insets and keyboard

targetSdk 36 draws edge to edge and `adjustResize` no longer resizes, so
`nav/feel/InsetController.kt` pads the navigator root itself and follows the
keyboard frame by frame (`WindowInsetsAnimationCompat`). With the tab bar the
root pads the bars at left, top and right; the bottom navigation bar pads its
own bottom inset, and the keyboard pads only what is above it. A fullscreen
screen (cook mode) gets no bar padding, only the keyboard.

Fullscreen is the screen's mode, kept apart from the tab bar's visibility:
`InsetController` owns the tab bar and also hides it while the keyboard is
open in a compact-height window (`COMPACT_HEIGHT_DP`, under 480dp: phone
landscape or a short split-screen window), where the toolbar, the tabs and the
keyboard would leave Shopping no page height. The root then pads the whole
keyboard, and the page still avoids nothing.

The visible page gets what it must still avoid, in CSS pixels on `<html>`:
`--native-inset-top`, `--native-inset-right`, `--native-inset-bottom` and
`--native-inset-left`. They are 0 on tab screens and the system bars in
fullscreen (bottom 0 while the keyboard is open). The shell also sets the
web's `--inset-*` to the same values, as an inline style that wins over the
`html.native-app` rule reading `env(safe-area-inset-*)`, so `safe-insets`
works unchanged.

## Push

P2-9. Job notifications come as RFC 8291 Web Push, the same messages the
browser gets, by one of two routes:

- **UnifiedPush**, when a distributor such as ntfy is installed and the
  server accepts UnifiedPush endpoints (handshake `features.unifiedpush`,
  from `PUSH_UNIFIEDPUSH` and `UNIFIEDPUSH_ORIGINS`). The server sends to the
  distributor's endpoint directly; no Google services needed.
- **FCM through the push relay** otherwise, when this build carries a
  Firebase project and the server lists this build's relay in the
  handshake's `push_relay_origins` (`PUSH_RELAY_ORIGINS`).

Either way the app makes a P-256 key pair and auth secret, keeps them in
`files/datastore/push.pb` sealed with an AndroidKeyStore key (never backed
up), registers with `POST /api/push/subscribe`, and decrypts each push itself
before it posts a notification on the "Recipe jobs" channel. A tap opens the
push's path, on its own server only, after the same check as a handoff's
`next`. A push for another account than the one signed in is dropped. Sign-out
and a server switch unsubscribe first.

Firebase comes from Gradle properties, never from `google-services.json`, and
the google-services plugin is not used. Without them the app builds and runs
with FCM off. Pass all four or none:

| Property | Firebase console value | Format |
|---|---|---|
| `par.firebase.appId` | Android app ID (`mobilesdk_app_id`) | `1:<digits>:android:<hex>` |
| `par.firebase.apiKey` | Web API key (`current_key`) | 20-64 of `A-Z a-z 0-9 _ -` |
| `par.firebase.projectId` | Project ID | lowercase, digits, `-` |
| `par.firebase.senderId` | Project number (`project_number`) | digits |
| `par.push.relayOrigin` | The relay this project's service account runs, default `https://push.pickel.me`; empty turns FCM off | `https://<host>` |

For example `./gradlew assembleRelease -Ppar.firebase.appId=… -Ppar.firebase.apiKey=…`.
None of them is a secret (they ship in every APK), but CI reads them from
repository secrets like the rest. Register the Android app as
`com.pickel.pickarecipe`. A debug build is `com.pickel.pickarecipe.debug`:
its relay registrations need that ID in the relay's `ALLOWED_APP_IDS`.
