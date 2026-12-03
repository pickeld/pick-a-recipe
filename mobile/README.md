# Mobile apps

This file used to describe the Flutter Android app in `mobile/lib` and
`mobile/test`. That app was removed in #246 (P1-11), when the Kotlin app
replaced it in `mobile/android` with the same package and signing key. Its last
build is v26.12.03-29; its source is at git revision `ba44f46^`.

What is here now:

- [`android/`](android/README.md): the Android app (Kotlin): building,
  signing, release builds, storage and network trust.
- [`ios/`](ios/README.md): the iOS app (Swift), parked until Android ships.
- [`maestro/`](maestro/README.md): Android smoke flows.
- [`fastlane/`](fastlane/README.md): the Google Play listing metadata.

The overview, the session contract every app follows, the release lanes and
the upgrade from the Flutter app are in the root README,
["Mobile apps"](../README.md#mobile-apps-ios--android). The bridge and WebView
session rules are in [AGENTS.md](../AGENTS.md).
