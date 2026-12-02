# Pick-a-Recipe for Android (Kotlin)

The native app that will replace the Flutter placeholder in `mobile/android`
(see the root `AGENTS.md`). Today it picks and checks a server, then opens to
a placeholder.

Parity: AGENTS.md has every change reach both native apps. iOS: deferred by
owner decision 2026-12-02, so this app goes first.

## Setup and CI

Needs JDK 17, build-tools 37.0.0 and the platform named by `par.compileSdk` in
`gradle.properties`, which is the one compile-SDK switch for Gradle and CI:

```bash
sdkmanager "platforms;android-37.1" "build-tools;37.0.0" "platform-tools"
echo "sdk.dir=$HOME/android-sdk" > local.properties
./gradlew assembleDebug testDebugUnitTest lint
```

CI's `Android app (Kotlin)` job runs the same tasks. On a pull request it builds
only when `mobile/`, `contracts/`, `ui/frontend/src/lib/native/` or `ci.yml`
changed, and passes otherwise. Each build uploads the debug APK as the
`android-debug-apk` artifact, kept for 14 days.

## Coexisting with the Flutter app

Until this app ships, `mobile/android` stays the published app and its CI job
and `release-apk.yml` are unchanged. Debug builds here are
`com.pickel.pickarecipe.debug` and install next to it. Release builds use its
identity, `com.pickel.pickarecipe`, and replace it.

## Release builds

They need `-PversionCode` and `-PversionName` from the release tag, plus
`key.properties` with all four fields of `key.properties.example` and the
Flutter app's upload keystore:

```bash
tag=v26.12.03-2
./gradlew :app:assembleRelease \
  -PversionCode="$(python3 ../../scripts/version_code.py "$tag")" -PversionName="${tag#v}"
```

`verifyReleaseInputs` fails the build and lists what is missing. There is no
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
5. `bridge_api.max` below 1: update the server. `bridge_api.min` above 1: update
   the app.

Only an address that passes is saved. Then the WebView must be major 111 or
later, or the app sends the user to Google Play. An address without a scheme
means HTTPS; the picker warns, with an open padlock, when an address is HTTP.

The handshake tests read a copy of P0-6's `contracts/fixtures/handshake.v1.json`
in `app/src/test/resources`. Once that file is on main, read it from
`contracts/` and delete the copy.

## Network trust

The user picks the server at runtime, so `network_security_config.xml` applies
one policy to every host:

- **Cleartext is allowed**: many self-hosted servers are plain HTTP on a LAN,
  and Android cannot limit cleartext to private addresses.
- **User-installed CAs are trusted** next to the system ones, for servers signed
  by the owner's own CA. Any CA on the device, including one installed by device
  management (MDM), can therefore intercept the app's HTTPS traffic.

Nothing else is relaxed: no custom trust manager, bypass or trust on first use.
