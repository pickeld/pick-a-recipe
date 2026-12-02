# Pick-a-Recipe for Android (Kotlin)

The native app that will replace the Flutter placeholder in `mobile/android`
(see the root `AGENTS.md`). Today it opens to a placeholder.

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

## Network trust

The user picks the server at runtime, so `network_security_config.xml` applies
one policy to every host:

- **Cleartext is allowed**: many self-hosted servers are plain HTTP on a LAN,
  and Android cannot limit cleartext to private addresses. An address without a
  scheme still means HTTPS.
- **User-installed CAs are trusted** next to the system ones, for servers signed
  by the owner's own CA. Any CA on the device, including one installed by device
  management (MDM), can therefore intercept the app's HTTPS traffic.

Nothing else is relaxed: no custom trust manager, bypass or trust on first use.
