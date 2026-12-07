# Mobile apps (iOS + Android)

[← Back to README](../README.md)

The Android and iOS apps are native shells around this web app: each web route
shows as a native screen, following the path configuration the server compiles
from `contracts/parity.yaml`. Neither app has a server compiled in. Everyone
runs their own instance, so on first launch the app asks for the server's
address, checks it with `GET /api/app/handshake`, and then offers whichever
sign-in that server has (see "Mobile app sign-in" under
[Authentication](authentication.md#mobile-app-sign-in); the server needs `JWT_SECRET_KEY`).

| App | Where | Status |
|-----|-------|--------|
| Android | [`mobile/android`](../mobile/android/README.md), Kotlin | Android 10 (API 29) and later. An APK is attached to every GitHub release, and every release also builds a bundle for Google Play's internal track. |
| iOS | [`mobile/ios`](../mobile/ios/README.md), Swift | iPhone, iOS 18 and later. In development alongside Android (Android ships first). Unsigned and simulator-only for now: CI builds and tests it, and there is no release workflow yet. |

[`mobile/maestro`](../mobile/maestro/README.md) holds the Android smoke flows and `mobile/fastlane` the Play
listing metadata.

**Contracts.** The rules both apps follow live in [AGENTS.md](../AGENTS.md): the
bridge wire rules and compatibility ("Compatibility"), and how an app signs its
WebView in with a one-time code ("WebView session"). The token rules are below.

## Session contract

Every app client follows these rules. Each sign-in opens a *family* on the
server. `POST /api/mobile/auth/refresh` spends the refresh token it is given
and returns the family's next pair, and the server signs every family out
after 90 days however often it is refreshed.

- **Persist every replacement pair** before using it or replaying a request.
  The old refresh token is spent the moment the server answers.
- **One writer for the stored pair.** Share-sheet activities, extensions and
  widgets that read the same storage must coordinate with the app, or one of
  them will spend a token the other still holds. Writes after a sign-out or a
  server switch must be dropped, not applied.
- **Retry transient failures with the token you hold.** If a refresh times
  out or gets a 5xx, keep the pair. The server keeps a 60-second grace window:
  the same spent token returns the same new pair inside it. Presenting a spent
  token after the window is treated as theft and ends the family.
- **Stop on a terminal rejection.** A 400 or 401 from refresh means the
  session is gone: clear it and show sign-in. Do not retry. A 401 on the
  request replayed after a successful refresh keeps the pair and fails only
  that request: during a rollout, a replica without mobile auth can refuse a
  live pair.
- **Sign out on the server first.** Send `{"refresh_token": …}` to
  `POST /api/mobile/auth/logout` (no bearer header, short timeout, never
  retried on 401) before clearing local state or switching servers, and send
  it to the server that issued the token. It answers 204 whether or not the
  token was still live (400 if none is sent, 503 without `JWT_SECRET_KEY`). Offline, a
  sign-out only clears the device; the server-side session runs out on its own.
- **A password change signs out the account's other devices.** The device that
  changed it stays signed in; an admin reset signs out all of them.
- Password sign-in sends `device_label` and `platform` (`android`, `ios` or
  `other`) so the server can name the session.
- **Do not open the browser without the acknowledgment.** `login-url` answers
  `200 {auth_url, state, code_challenge_method: "S256"}`. The last field says
  the server stored the challenge; a server without it is older, and would put
  the tokens themselves in the redirect. Say that mobile sign-in is not
  configured on the server, since trying again cannot help.
- **Exchange the code once.** `POST /api/mobile/auth/token` with
  `{code, code_verifier, device_label, platform}`, no bearer header, redirects
  not followed, never retried on 401 or after a timeout. It answers
  `200 {access_token, refresh_token, token_type, expires_in}`; every refused
  grant (expired, spent, wrong verifier) is `400 {"error": "invalid_grant"}`,
  and a server without `JWT_SECRET_KEY` answers `503`. Either way the attempt
  is over: the user starts again, and a pair already stored stays as it was.

Both apps receive the browser sign-in at `par://auth/callback`, and the server
only redirects to schemes listed in `MOBILE_DEEP_LINK_SCHEMES`; changing the
scheme means changing the apps and the server. How each app stores its tokens
is in its own README.

## Android releases

Every release builds both Android artifacts with Gradle, from the release tag
(`scripts/version_code.py` turns it into the `versionCode`):

- [`release-apk.yml`](../.github/workflows/release-apk.yml) runs
  `assembleRelease -Ppar.signingKey=apk` and attaches the APK to the GitHub
  release, signed with the app signing key.
- [`release-play.yml`](../.github/workflows/release-play.yml) runs
  `bundleRelease -Ppar.signingKey=upload` and uploads the AAB, signed with the
  Play upload key, to Google Play's internal track (without the
  `PLAY_SERVICE_ACCOUNT_JSON` secret it keeps the AAB as a run artifact). A
  manual run can promote a tag from internal to closed testing or production
  (a release candidate to closed testing only), or, on the internal track
  with `dry_run`, build and check without uploading.

Both lanes fail unless the build is signed with the certificate pinned for its
key set. The keystores and passwords are repository secrets; the key aliases
are the repository variables `ANDROID_KEY_ALIAS` and `PLAY_UPLOAD_KEY_ALIAS`.
To build a release by hand, see "Release builds" in
[mobile/android/README.md](../mobile/android/README.md).

## Upgrading from the Flutter app

Up to v26.12.03-29 the Android app was a Flutter app; v26.12.03-30 is the
first Kotlin release. The Kotlin app keeps its package (`com.pickel.pickarecipe`)
and signing key, so it installs over the Flutter app in place (the first Kotlin
release candidate, v26.12.03-30-rc1, was checked doing so over v26.12.03-27).
From v26.12.03-34 (#264), on first launch it also takes over the server
address the Flutter app saved and deletes what the Flutter app kept in its
secure storage, tokens included, so upgraded users sign in once more. The
Kotlin app needs Android 10 (API 29), where the Flutter app ran on Android 7
(API 24): phones on Android 7 to 9 stay on v26.12.03-29.

## Testing

[docs/mobile-test-plan.md](mobile-test-plan.md) is the checklist for each
Android release candidate on a physical phone, including how release candidates
are tagged and installed. Each app's README lists its unit and device tests.
