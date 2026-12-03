# Android developer verification

From 2026, certified Android devices only install apps whose package name is
registered by a verified developer, unless the user installs another way
(below). This is the checklist for `com.pickel.pickarecipe`. Facts were read
on 2026-12-03 from
[developer.android.com/developer-verification](https://developer.android.com/developer-verification)
and the pages it links; each fact names its page.

## Timeline

From [the overview](https://developer.android.com/developer-verification) and the [guides](https://developer.android.com/developer-verification/guides):

- **August 2026:** developer APIs, limited distribution accounts and the
  advanced flow launched.
- **30 September 2026:** enforced for installs from participating stores
  (Google Play, HONOR App Market, OPPO App Market, Galaxy Store, Palm Store,
  V-Appstore, GetApps) in Brazil, Indonesia, Singapore and Thailand, on
  certified devices running Android 8 (API 26) or higher. Sideloads and other
  stores are not affected yet ([FAQ](https://developer.android.com/developer-verification/guides/faq)).
- **2027:** expanded "globally for all apps on certified Android devices". The
  guides say the requirements apply "regardless of your app's download
  source", so the APK on GitHub releases will need registration too.

The APK on GitHub releases installs as before today. It must be registered
before the 2027 rollout reaches users' regions; Google gives no exact date.

## Which console

From [Find your path](https://developer.android.com/developer-verification/guides):

| If the app is | Use |
|---|---|
| On Google Play (with or without the GitHub APK) | **Play Console**. It registers the package for Play and can also register "apps you distribute outside of Google Play" ([Play Console guide](https://developer.android.com/developer-verification/guides/google-play-console)). |
| Only outside Play (GitHub releases) | **Android Developer Console**, full distribution account, US$25 ([FAQ](https://developer.android.com/developer-verification/guides/faq)). |

**Owner:** choose one. If Play is the plan, skip the Android Developer
Console: one Play Console account covers both channels.

### Why not the free limited distribution account

From [Limited distribution](https://developer.android.com/developer-verification/guides/limited-distribution):
it is free and needs no ID, but it shares an app with "up to 50 devices that
end-users have explicitly authorized", each through a QR code or link
handshake, and is meant for hobbyists, learners and classrooms. A public
release to anyone with a server does not fit. A limited account can later move
to full distribution, but not back ([FAQ](https://developer.android.com/developer-verification/guides/faq)).

## Checklist

### 1. Account and identity

- **Owner:** create the account with your Google Account (Play Console:
  [play.google.com/console/signup](https://play.google.com/console/signup); Android Developer Console:
  [android.google.com/developerconsole](https://android.google.com/developerconsole)).
- **Owner:** pay the US$25 registration fee.
- **Owner:** verify your identity. For an individual, from
  [Full distribution](https://developer.android.com/developer-verification/guides/full-distribution):
  legal name and address, with a government-issued photo ID and a proof of
  address document (accepted documents depend on your country), plus a private
  email and phone number confirmed by one-time code.
  As an organization you would also need a D-U-N-S number (free, can take up
  to 28 days), a website verified in Google Search Console, and official
  organization documents.
- On Play Console, an identity already verified for Play counts; no new step
  ([Play Console guide](https://developer.android.com/developer-verification/guides/google-play-console)).

### 2. Signing key

The release APK is signed in `.github/workflows/release-apk.yml` with the
app signing keystore held in three repository secrets, `ANDROID_KEYSTORE_BASE64`,
`ANDROID_KEYSTORE_PASSWORD` and `ANDROID_KEY_PASSWORD`, and the repository
variable `ANDROID_KEY_ALIAS`. Its certificate, SHA-256
`6B:F7:F4:A5:22:33:A0:8D:5F:DE:B9:ED:79:A1:46:F5:1B:AF:14:BB:C0:90:BC:AB:B0:36:BB:9D:8C:6B:38:06`,
is pinned in `mobile/android/app/build.gradle.kts` and checked on every built
APK, so a release signed with any other key fails instead of shipping.

- **Owner:** get the SHA-256 certificate fingerprint. No secret is needed:
  run `apksigner verify --print-certs <app-release.apk>` on an APK from a
  GitHub release and copy "certificate SHA-256 digest". Or, with the
  keystore: `keytool -list -v -keystore <keystore.jks> -alias <alias>`.
- **Owner:** keep an offline backup of the keystore and both passwords.
  "If you lose your signing key you won't be able to register your packages"
  ([FAQ](https://developer.android.com/developer-verification/guides/faq)).
- **Owner:** (if Play) new Play apps must use Play App Signing. To keep one key
  for Play and GitHub, choose **Change app signing key** and upload this key
  instead of letting Google generate one: "If you want to use the same signing
  key across multiple stores, make sure to provide your own signing key"
  ([App signing](https://developer.android.com/studio/publish/app-signing)).
  Otherwise Play builds and GitHub builds cannot update each other.
- **Owner:** (if Play) check the key's validity. Play requires a signing key
  "with a validity period ending after 22 October 2033" (same page). Read
  "Valid until" in the `keytool -list -v` output.

### 3. Register the package name

From [the Android Developer Console guide](https://developer.android.com/developer-verification/guides/android-developer-console):

- **Owner:** on the Packages page, enter `com.pickel.pickarecipe`.
- **Owner:** add the SHA-256 fingerprint from step 2. Status becomes
  "In review".
- **Owner:** prove ownership. For a package name already in use, "sign an APK
  with your private key and upload it. The Android Developer Console provides
  a snippet to add to the APK's asset folder." Put the snippet under
  `mobile/android-next/app/src/main/assets/` (or the Flutter app's assets),
  build a release APK signed with the release key, and upload it. Do not
  commit the snippet unless Google says it is public.
- Status turns "Registered", with an email.

On Play Console, the package is registered when the app is created, unless
someone else holds it; using it outside Play first does not block it
([Play Console guide](https://developer.android.com/developer-verification/guides/google-play-console)).
If the package is contested, the developer whose key has over 50% of known
installs has priority ([Android Developer Console guide](https://developer.android.com/developer-verification/guides/android-developer-console)).

Status shows on the console's verification or Packages page and in Android
Studio Panda 4 or later when building a signed APK ([FAQ](https://developer.android.com/developer-verification/guides/faq)).

## Installing a build that is not registered

For users with an unregistered build (for example a test APK, or before
registration is done). From the [FAQ](https://developer.android.com/developer-verification/guides/faq):

### With ADB (computer and USB cable)

"Apps installed using ADB won't require verification", and the 24-hour wait
does not apply.

1. On the phone, turn on Developer options and USB debugging.
2. Connect it to a computer with Android platform tools installed.
3. Run `adb install -r Pick-a-Recipe-<version>.apk` (`-r` keeps your data on
   an update).

### With the advanced flow (on the phone)

A one-time setup:

1. Turn on Developer options in Settings.
2. Answer the check that nobody is coaching you to do this.
3. Restart the phone and unlock it again.
4. Wait the one-time 24-hour period, then confirm with fingerprint, face
   unlock or PIN.
5. Choose to allow apps from unverified developers for 7 days or
   indefinitely. You can turn Developer options off again afterwards.
6. Open the APK and tap "Install Anyway" at the warning.

Updates of an unregistered app also need the advanced flow to be on, or ADB;
with the flow off, the update fails.

**Owner:** after registration, check that a release APK from GitHub installs
on a certified phone without the warning.
