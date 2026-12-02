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

## Coexisting with the Flutter app

Until this app ships, `mobile/android` stays the published app and its CI job
and `release-apk.yml` are unchanged. Debug builds here are
`com.pickel.pickarecipe.debug`, named "Pick-a-Recipe (dev)", and install next
to it. Release builds use its
identity, `com.pickel.pickarecipe`, and replace it.

## Release builds

They need `-PversionCode` and `-PversionName` from the release tag, plus
`key.properties` with all four fields of `key.properties.example` and the
Flutter app's upload keystore:

```bash
tag=v26.12.03-2
./gradlew :app:assembleRelease \
  -PversionCode="$(python3 ../../scripts/version_code.py -- "$tag")" -PversionName="${tag#v}"
```

`verifyReleaseInputs` fails the build and lists what is missing. There is no
unsigned or debug-signed fallback. Debug builds and lint need none of this.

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
any sign-in tokens later, stays on the device.
