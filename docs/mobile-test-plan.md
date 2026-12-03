# Android device test plan

A checklist for each Android release candidate (rc), run by hand on the
owner's physical phone(s). It covers what emulators and CI cannot: real push,
WebView cookie loss after a long suspension, low-memory kills, OEM WebView
differences and camera file inputs. Card G-2.

Scope: **Android only.** iOS is parked by owner decision.

## 1. When to run it

- On every APK release candidate before it is promoted to a normal release
  (section 4 explains how rcs are named and published).
- The Kotlin app replaced the Flutter app in P1-11 (#246); v26.12.03-29 is
  the last Flutter build. The first Kotlin rc, v26.12.03-30-rc1, installed
  over the Flutter build v26.12.03-27 (T02 has the record).
- Run it on the primary phone for every rc, and on the full matrix when an rc
  changes `mobile/android/**`, `contracts/**`,
  `ui/frontend/src/lib/native/**`, the bridge `api_level`, or the WebView
  setup.

A run takes about an hour on one phone. Case T19 (more than 1 h in the
background) runs in parallel with the others: start it first.

**Skip what has not shipped.** Every case says which card it covers and
"available from". When that card is not merged into the rc, mark the case
`skip (not shipped)`. Check the card on the Planka "Mobile apps" board or in the
rc's release notes.

## 2. Device matrix

The app's `minSdk` is 29 and `targetSdk` is 36
(`docs/plans/p1-1-android-skeleton.md`). API 29 is Android 10 and API 36 is
Android 16 (https://developer.android.com/guide/topics/manifest/uses-sdk-element).

| Slot | Required | What it catches |
|---|---|---|
| Primary phone, newest Android (16) | **yes**, every rc | Predictive back and edge-to-edge as the target SDK enforces them |
| Older phone, Android 10 to 12 | ideally | `minSdk` floor, no notification permission prompt, older WebView |
| An OEM skin, e.g. Samsung One UI | ideally | OEM WebView and battery-saver differences, OEM back and gesture handling |
| Tablet or foldable | ideally, once per cutover/major change | Large-screen layout, rotation, fold/unfold |

One physical device can fill several slots (a Samsung phone on Android 16
fills the first and third). Record the slots you did not cover in the results.

Version facts that change what you see:

- **Edge-to-edge.** Apps targeting Android 15 (API 35) are edge-to-edge by
  default on Android 15 devices
  (https://developer.android.com/about/versions/15/behavior-changes-15). For
  apps targeting Android 16 the opt-out is disabled on Android 16 devices
  (https://developer.android.com/about/versions/16/behavior-changes-16).
- **Predictive back.** For apps targeting Android 16 on an Android 16 device,
  the predictive back system animations are on by default, `onBackPressed` is
  not called and `KEYCODE_BACK` is not dispatched
  (https://developer.android.com/about/versions/16/behavior-changes-16).
- **Notifications.** Android 13 (API 33) added the `POST_NOTIFICATIONS`
  runtime permission; on a new install on 13 or later, notifications are off
  until the user grants it
  (https://developer.android.com/develop/ui/views/notifications/notification-permission).
- **Exact alarms.** On Android 14 and later, `SCHEDULE_EXACT_ALARM` is denied
  by default for most newly installed apps targeting 13 or later. You can
  turn it on or off under Settings > Apps > Special app access > Alarms &
  reminders
  (https://developer.android.com/about/versions/14/changes/schedule-exact-alarms).
- **User CAs.** Apps targeting Android 7.0 (API 24) or later trust only the
  system CAs unless they opt in. This app opts in with `src="user"` in its
  network security config
  (https://developer.android.com/privacy-and-security/security-config;
  `mobile/android/app/src/main/res/xml/network_security_config.xml`).
- **Photo picker.** The system photo picker is on Android 11 (API 30) and
  later with Google System Updates. Android 4.4 to 10 can get a backport
  through Google Play services, and without either the app falls back to
  `ACTION_OPEN_DOCUMENT`
  (https://developer.android.com/training/data-storage/shared/photopicker).
  So on an Android 10 phone the file chooser may look different. That is
  expected.

## 3. Test setup

Do this once. Keep it for later runs.

### 3.1 Servers

| Name | What | Used by |
|---|---|---|
| **LAN-HTTP** | The Pick-a-Recipe server on the home network over plain HTTP, e.g. `http://192.168.1.10:5006`, local auth | Most cases |
| **CA-HTTPS** | The same or a second instance behind a reverse proxy, with a certificate signed by a private CA that is **not** in the system store; ideally OIDC sign-in | T05, T07, T25 |

Both servers run the commit the rc was built from: the server and the APK
come from the same tag. Server setup: README.md, "Manual Installation".

Keep the private CA's root certificate (`.crt`) where the phone can download
it. Do not install it on the phone yet; T05 needs it missing first.

### 3.2 Accounts and data

- `tester-admin`: local admin on LAN-HTTP.
- `tester-user`: a second, non-admin local user.
- An OIDC user on CA-HTTPS, if OIDC is configured there.
- Seeded on LAN-HTTP for `tester-admin`:
  - at least 3 recipes, one of them in Hebrew and one with ingredient
    sections, one with a photo
  - a planner entry for this week
  - a shopping list with at least 5 open items
- A TikTok or Instagram cooking video link that the server can extract
  (T24).
- Optional for T27: a UnifiedPush distributor app such as ntfy on the phone.

### 3.3 Phone

- Developer options and USB debugging on
  (https://developer.android.com/studio/debug/dev-options). A laptop with
  `adb` is needed for T02, T18 and T19.
- Note the Android version, security patch and the **Android System WebView**
  version (Settings > Apps > Android System WebView, or the provider the app
  reports). The app requires WebView major 111 or higher
  (`docs/plans/p1-1-android-skeleton.md`, "WebView version").
- Screen recording ready (the system recorder or `adb shell screenrecord`,
  https://developer.android.com/tools/adb) for T12 and T13.
- Battery saver off unless a case says otherwise. Note whether the OEM has
  its own app-sleep or battery list, and that the app is not on it.

### 3.4 Installing the rc

The previous normal release must already be installed and signed in, so the
upgrade path gets tested (T02). Then:

```bash
# On the laptop, from the rc's GitHub release assets
adb install -r pick-a-recipe-<rc-tag>.apk
adb shell dumpsys package com.pickel.pickarecipe | grep -E 'versionCode|versionName'
```

`-r` reinstalls an existing app and keeps its data
(https://developer.android.com/tools/adb). Do **not** pass `-d`, which allows a
version code downgrade. Android refuses an APK with a lower `versionCode`
than the installed one
(https://developer.android.com/studio/publish/versioning), so a refused
install means the rc's code is too low. That is a defect in the release, not
in the phone.

Check that `versionName` is the tag without the `v` and that `versionCode`
is higher than the previous build's. `scripts/version_code.py` computes it:
`v26.12.03` is `261203009`, `v26.12.03-2` is `261203029`, and
`v26.12.04-rc1` is `261204001` (section 4).

Installing by tapping the APK file on the phone also works: allow "Install
unknown apps" for the browser or file manager when asked.

**Android developer verification.** From 30 September 2026, Google checks
developer verification for users who install apps from participating stores
in Brazil, Indonesia, Singapore and Thailand. This applies to certified
devices running Android 8 (API 26) or later. It expands globally in 2027
(https://developer.android.com/developer-verification). If a test phone is
affected and the install is blocked, record it as a defect against the
release process (P3-6), and finish the run by installing with `adb`.

**Testing work that is not in an rc.** The GitHub release APK is the Kotlin
app (`release-apk.yml` builds `mobile/android`). To test a branch before it
is released:

- the CI artifact `android-debug-apk` installs as
  `com.pickel.pickarecipe.debug`, "Pick-a-Recipe (dev)", next to the
  published app. Debug builds skip the `min_app_build` block, so skip T04;
  or
- a release build made by hand as in `mobile/android/README.md`
  ("Release builds"), signed with the release keystore. This one replaces
  the published app, so T02 applies to it.

## 4. Distribution: rc prereleases

An rc is a GitHub **prerelease** with its own APK. It is never Latest, never
deploys the server and never publishes the Docker image.

**Naming.** An rc is tagged `<the final it precedes>-rc<K>`, K from 1 to 8
with no leading zero: `v26.12.04-rc1`, `v26.12.04-2-rc3`. The final is the
tag `release.yml` will give the next release, so take it from a clone with
every tag fetched:

```bash
git fetch --tags origin && bash scripts/next-version.sh   # e.g. v26.12.04-2
```

**Cutting one.** Push the commit to test (usually the PR's head commit, before
it merges: once it is on main, `release.yml` releases it within minutes), then:

```bash
gh release create v26.12.04-2-rc1 --prerelease --target <full sha> \
  --title v26.12.04-2-rc1 --notes "Release candidate for v26.12.04-2"
```

Created by a person, the prerelease fires `release: published`, and
`release-apk.yml` builds from the tag and uploads
`pick-a-recipe-v26.12.04-2-rc1.apk` to it. It refuses an rc whose GitHub
release is not a prerelease, and an rc that does not name the next release
(`bash scripts/next-version.sh`, so cut an rc on the UTC day of its final). The
commit must contain this workflow version: older commits do not know rc tags.
For a fix, cut `-rc2` on the new commit; the next rc always installs over the
previous one.

**What it is not.** `release.yml` never cuts an rc, and ignores rc tags: an
rc is never the previous release in the notes, does not count as releasing
its commit, and takes no number from the day (`scripts/release_tags.py`).
`deploy.yml`, which deploys production and tags the image `:latest`, runs
only after CI on a push to main, and CI never runs for a tag.

**Version codes.** `versionName` is the tag without the `v` (`26.12.04-rc1`).
`versionCode` is `(YYMMDD * 100 + N) * 10 + R`, with N the day's release
number (0 for the plain tag) and R = K for `-rcK`, 9 for the final:

| Tag | versionCode |
| --- | --- |
| `v26.12.04` (previous final) | `261204009` |
| `v26.12.04-2-rc1` | `261204021` |
| `v26.12.04-2-rc2` | `261204022` |
| `v26.12.04-2` (its final) | `261204029` |

So an rc installs over every earlier release, a later rc of the same release
installs over an earlier one, and the final installs over all its rcs. If
other releases ship first, the final gets a later tag and a higher code still.
An rc named after any other final (a stale clone's, a skipped number or a
later day) would sort below the installed release or above finals that ship
after it, so the workflow refuses an rc that does not name the next release,
and the rc is cut again under the right name. The x10 scale started with this
channel: every daily code jumped once from `26120300`-style codes to
`261203009`-style ones, all above every build shipped before.

## 5. Test cases

Each case gives the card it covers, when it is available, the steps and the
expected result. Unless a case says otherwise, use LAN-HTTP, English, the
light theme and gesture navigation. T21 and T22 cover en/he and
light/dark; cases marked **he** or **dark** repeat a step there too.

### Install and startup

**T01 Fresh launch and server picker.** P1-1 · available now (debug build).
1. Clear the app's data, or install it for the first time. Launch it.
2. Enter the LAN-HTTP address without a scheme, e.g. `192.168.1.10:5006`.

Expected: the system splash, then "Connect to your server". The address is
read as `https://`, so connecting fails with "Could not check the server". It
must never fall back to HTTP silently. Entering `http://…` shows the open
padlock and the HTTP warning, and **Connect** goes on to sign-in. The
address field stays left to right in Hebrew.

**T02 Upgrade in place.** P0-7 for every rc · available now.
1. With the previous release installed and signed in, install the rc as in
   3.4.
2. Launch.

Expected: no `INSTALL_FAILED_UPDATE_INCOMPATIBLE` (same signing key), a
higher `versionCode`, and the saved server is kept. A Kotlin-to-Kotlin
upgrade also keeps the session: the app opens signed in.

Record of the Flutter-to-Kotlin step (P1-11), on emulators:
- v26.12.03-30-rc1 installed over v26.12.03-27 in place, with the same key, and
  opened on the server picker (it had no import yet).
- The import (#264, first released in v26.12.03-34) was checked from its
  branch: the v26.12.03-27 APK, re-signed with the debug key, upgraded in
  place to a build of the branch without the `.debug` suffix. It took over the
  saved server once, deleted the Flutter app's secure storage (tokens
  included), and asked for one sign-in.

Phones below Android 10 (API 29) cannot install the Kotlin app and stay on
v26.12.03-29, the last Flutter build. A phone that
still runs the Flutter build can repeat that check; otherwise T02 is the
Kotlin-to-Kotlin regression check above.

**T03 Server too old or wrong address.** P1-1 · available now.
1. **Change server**, enter `http://<LAN-HTTP>/nope` (a path that returns
   404).

Expected: "Server update needed or wrong address" with **Try again** and
**Change server**. **Change server** returns to the picker with the address
filled in, and the previously accepted server is still saved.

**T04 Minimum app build.** P0-6, P1-1 · available now (release build only).
1. On a scratch copy of LAN-HTTP, set `min_app_build.android` in
   `contracts/app-compat.json` to one above the rc's `versionCode` and
   restart it.
2. Relaunch the app.

Expected: "Update the app". Put the value back afterwards. Skip this on a
debug build, which logs and carries on by design.

**T05 HTTPS with a private CA.** P1-1 · available now.
1. Without the CA installed, connect to CA-HTTPS.
2. Install the root certificate on the phone as a user CA certificate. The
   path is in Settings and varies by OEM; search Settings for "CA
   certificate".
3. **Try again**.

Expected: step 1 shows "Could not check the server" with the certificate text
and **no** button to ignore the error. After step 3 the handshake passes.
From P1-3 on, the web pages load in the WebView over the same CA, with images
and live job updates (Socket.IO) working.

### Sign-in

**T06 Local sign-in and restore.** P1-2 · available from P1-2.
1. Sign in as `tester-admin`. Let the password manager offer to save it.
2. Swipe the app away from Recents and launch it again.

Expected: after step 2 it opens signed in, with no sign-in screen. A wrong
password shows a native error, not the web `/login` page.

**T07 OIDC sign-in.** P1-2, P0-5 · available from P1-2 (CA-HTTPS with OIDC).
1. Start SSO sign-in. Close the browser tab once without finishing.
2. Start it again and finish.

Expected: step 1 returns to sign-in with a "cancelled" message and no error
dialog. Step 2 opens the app signed in. The identity provider page is a
Chrome tab (Auth Tab or Custom Tab), not a WebView inside the app.

**T08 Sign out and change server.** P1-2 · available from P1-2.
1. More > Sign out. Press Back.
2. Sign in, then More > Server & account > Change server (before P1-3: the
   button on the placeholder main screen), and cancel.

Expected: after sign-out, Back does not return to a signed-in screen.
Cancelling the change rechecks the saved server and stays signed in.

### Navigation

**T09 Tabs and back stack.** P1-3 · available from P1-3.
1. Visit all five tabs: Extract, Library, Planner, Shopping, More.
2. In Library open a recipe, then a second one from it. Press Back twice.
3. On the Planner root, press Back, and press it again on Extract.

Expected: each tab keeps its own stack and scroll position. Back pops one
screen at a time to the library list. From a tab root Back goes to Extract,
then leaves the app. Titles are native and match the page.

**T10 Predictive back with an open sheet.** P1-3 · available from P1-3.
1. Open a recipe and then a sheet or overlay on it, e.g. Sous Chef.
2. Start a back swipe, hold it to see the preview, then cancel.
3. Swipe back fully. Then swipe back again.
4. Repeat in Hebrew (**he**).

Expected: the cancelled swipe leaves the sheet open. The first full swipe
closes only the sheet. The second pops the screen, and the screen follows the
finger. In Hebrew the gesture still works and the sheet's close control is
still there afterwards (ADR 0001, question 3).

**T11 Cook mode and external links.** P1-3 · available from P1-3.
1. Open a recipe, start cook mode, then leave it.
2. Open a link that goes to `/setup` or an external site.

Expected: cook mode covers the tab bar. Leaving it goes **back** to the
recipe; it does not push a second copy of it (ADR 0001, question 1).
`/setup` and external links open in a browser tab, not in the app's stack.

**T12 Push speed.** P1-3, P1-4 · available from P1-4.
1. Record the screen. From Library, open 10 recipes one after another,
   pressing Back each time.

Expected: each native transition finishes within 300 ms. A repeat push paints
the page within 1,000 ms at p90 (ADR 0001, question 5). Record the slowest
time. Missing either target reopens the navigator decision; file it as a
defect with the recording.

### WebView native feel

**T13 Launch with no white flash.** P1-4 · available from P1-4.
1. Swipe the app from Recents, record the screen and launch it, in light
   and then dark (**dark**).

Expected: the splash holds until the first page has painted (at most about
4 s). No frame is white in dark mode, and no frame is blank between the splash
and the page.

**T14 Edge-to-edge and the keyboard.** P1-4 · available from P1-4.
1. On Shopping, tap the add-item field.
2. Switch to 3-button navigation in system settings and repeat.

Expected: the field and its button stay above the keyboard. No content sits
under the status bar, the navigation bar or a display cutout. The bottom tab
bar is not hidden or doubled.

**T15 Pull to refresh.** P1-4 · available from P1-4.
1. Pull down at the top of Library. Then try on Settings.
2. Scroll a long Library list down a little and pull down.

Expected: Library shows the native refresh spinner and its data reloads,
without a full page reload. Settings has no pull-to-refresh
(`pull_to_refresh: false` in `contracts/parity.yaml`). Pulling while scrolled
down scrolls up instead of refreshing.

**T16 File inputs and downloads.** P1-4 · available from P1-4.
1. On a recipe, add a photo: once from the gallery, once **from the
   camera**.
2. In Import, pick a `.json` or `.pdf` file.
3. In Settings, export the data.

Expected: the system's photo picker or document picker opens, never a dead
button. The photo uploads and shows on the recipe. The export saves a file or
opens the share sheet, and the file opens. Record whether the camera was
offered (open question, section 8).

**T17 Offline while in use.** P1-4 · available from P1-4.
1. Turn Wi-Fi and mobile data off, then open a recipe you have not opened
   yet.
2. Turn the network back on and tap **Retry**.

Expected: a native error screen (Retry / Change server / Details) or an
offline banner. Never a Chrome "No internet" page or a blank page. **Retry**
loads the same route.

**T18 Low-memory kill.** P1-3, P1-4 · available from P1-4.
1. Open Planner, then a recipe from it. Press Home.
2. `adb shell am kill com.pickel.pickarecipe` (kills the process the way the
   system does under memory pressure; https://developer.android.com/tools/adb).
   Alternatively set Developer options > Background process limit to "No
   background processes" and open a few other apps.
3. Return to the app from Recents.

Expected: the same tab and the same recipe, with Back still leading to
Planner. No sign-in screen.

### Session and lifecycle

**T19 Background for more than 1 hour.** P1-3, P0-9 · available from P1-3.
Start this first.
1. Open Shopping and note the time. Press Home, lock the phone and leave it
   unplugged for at least 1 hour. To force Doze sooner on a USB-connected
   phone, run `adb shell dumpsys deviceidle force-idle`, then later
   `adb shell dumpsys deviceidle unforce` and `adb shell dumpsys battery reset`
   (https://developer.android.com/training/monitoring-device-state/doze-standby).
   The forced run does not replace one real hour per release.
2. Unlock and return to the app. Check off an item and open Library.

Expected: same screen, no sign-in screen, no web `/login` page, and the
check-off saves (it is still there after pull-to-refresh). If the web cookie
was lost, the app silently repeats the session handoff.

**T20 Rotation and multi-window.** P1-3 · available from P1-3.
1. Rotate on a recipe. On the tablet/foldable, also fold and unfold, and use
   split screen.

Expected: same route and scroll position, no reload to the tab root, no
layout cut off. Android 16 ignores orientation restrictions on displays
whose smallest width is at least 600 dp (sw600dp) for apps targeting it
(https://developer.android.com/about/versions/16/behavior-changes-16), so the
tablet must handle landscape.

### Language and appearance

**T21 Hebrew and RTL.** P1-9 · available from P1-9 (before that, only the
native startup screens, from P1-1).
1. Set the app's language to Hebrew from More > Language, or from Settings
   > System > Languages > App languages on Android 13 or later.
2. Go through the server picker, sign-in, an error screen (T03), the tabs and
   a recipe.

Expected: native screens and web pages are in Hebrew and laid out right to
left. The tab order is mirrored. Back swipes work from both edges. URLs and
the server address stay left to right. No English strings in native screens.

**T22 Light and dark.** P1-4, P2-2 · available from P1-4.
1. Switch the system theme with the app open, then use More > Appearance.

Expected: native bars, the splash, the WebView background and the page all
follow without a restart. No light strip under a dark page.

### Native capabilities

**T23 Copy, share and haptics on HTTP.** P2-2 · available from P2-2.
1. On LAN-HTTP (not a secure context), copy a recipe link and share a recipe.
2. Check off a shopping item and switch tabs.

Expected: copy works and the link pastes elsewhere. The system share sheet
opens. There is a light haptic tick on check-off and on tab change, and none
when vibration is off in system settings.

**T24 Share from TikTok or Instagram.** P2-5 · available from P2-5.
1. In TikTok or Instagram, share a cooking video to Pick-a-Recipe.
2. Repeat after signing out.

Expected: a native "Extracting…" sheet with **Open**, which opens the job.
The job finishes into a recipe. Signed out, it asks to open the app to sign
in and does not lose the link silently.

**T25 Cook mode wake lock.** P2-6 · available from P2-6.
1. Set the screen timeout to 30 s. Stay in cook mode for 1 minute without
   touching the screen, on LAN-HTTP and on CA-HTTPS.

Expected: the screen stays on in cook mode and times out normally after you
leave it.

**T26 Timer with the screen locked.** P2-7 · available from P2-7.
1. In cook mode, start a 1-minute timer. Accept the notification prompt when
   it appears (Android 13 or later). Lock the phone.
2. Repeat with Alarms & reminders turned off for the app (Android 14 or
   later; see section 2).
3. Repeat after swiping the app away from Recents.

Expected: the timer rings on time with the screen locked. Without exact
alarms there is an ongoing countdown notification and it still rings; record
how late. The fallback uses `setWindow`, whose smallest window is 10 minutes
(https://developer.android.com/about/versions/14/changes/schedule-exact-alarms),
so a late ring there is a P2-7 defect to file, not a tester error. Tapping the notification opens cook mode for
that recipe. A pause on one screen shows on the others.

**T27 Push with the app killed.** P2-9 · available from P2-9.
1. Turn on job notifications in Settings. Swipe the app away from Recents.
   Do **not** use Force stop. Force stop puts the app in the stopped state,
   and on Android 15 it also cancels its pending intents
   (https://developer.android.com/about/versions/15/behavior-changes-all).
2. From a browser on another device, start an extraction as the same user.
3. With a UnifiedPush distributor (ntfy) installed, repeat.

Expected: a "job done" notification arrives within about a minute, through
FCM and through ntfy. Tapping it opens the job or recipe. After sign-out, no
more notifications arrive.

**T28 Airplane-mode cold start.** P2-12 (P2-11 for the web cache) · available
from P2-12; before that, check only that T17's native error screen shows.
1. Open Shopping once online. Swipe the app away from Recents. Turn on
   airplane mode.
2. Launch the app. Check off two items.
3. Turn airplane mode off.

Expected: the shopping list shows natively offline, and the check-offs are
kept. When back online they reach the server (check from a browser) and the
WebView reloads. No white screen and no endless spinner.

## 6. Results template

Paste this into the release PR (the PR whose merge the rc was built from) as
a comment, one block per device:

```markdown
### Device test: <rc tag>

- Build: <rc tag>, versionName <…>, versionCode <…>, upgraded from <previous tag>
- Device: <maker model>, Android <version> (API <n>), patch <date>, OEM skin <…>
- WebView: <provider package> <version>
- Servers: LAN-HTTP <server tag>, CA-HTTPS <server tag> (OIDC: yes/no)
- Matrix slots not covered: <…>
- Tester, date: <…>

| Case | Result | Notes / defect card |
|---|---|---|
| T01 Fresh launch and server picker | pass / fail / skip | |
| T02 Upgrade in place | | |
| T03 Server too old or wrong address | | |
| T04 Minimum app build | | |
| T05 HTTPS with a private CA | | |
| T06 Local sign-in and restore | | |
| T07 OIDC sign-in | | |
| T08 Sign out and change server | | |
| T09 Tabs and back stack | | |
| T10 Predictive back with an open sheet | | |
| T11 Cook mode and external links | | |
| T12 Push speed (slowest transition / p90 paint) | | |
| T13 Launch with no white flash | | |
| T14 Edge-to-edge and the keyboard | | |
| T15 Pull to refresh | | |
| T16 File inputs and downloads | | |
| T17 Offline while in use | | |
| T18 Low-memory kill | | |
| T19 Background for more than 1 hour | | |
| T20 Rotation and multi-window | | |
| T21 Hebrew and RTL | | |
| T22 Light and dark | | |
| T23 Copy, share and haptics on HTTP | | |
| T24 Share from TikTok or Instagram | | |
| T25 Cook mode wake lock | | |
| T26 Timer with the screen locked | | |
| T27 Push with the app killed | | |
| T28 Airplane-mode cold start | | |

Verdict: promote / hold (blocking cards: <…>)
```

Use `skip (not shipped)` for a case whose card is not in the rc, and
`skip (<reason>)` for anything else. A skip for any other reason needs a
note.

## 7. Filing defects

- **One Planka card per defect** on the "Mobile apps" board, in Backlog, with
  the `android` label, plus `web`, `backend` or `security` when they apply.
- Title: `BUG (G-2 T<nn>): <what goes wrong>`, for example
  `BUG (G-2 T19): sign-in screen after 1 h in the background`.
- The description holds: the rc tag and versionCode, the device, Android
  version, WebView version, the server (LAN-HTTP or CA-HTTPS) and its tag,
  numbered steps, the expected and actual result, a screen recording or
  screenshot, and a short logcat excerpt.
- **Never paste secrets.** Logcat, recordings and screenshots must not show
  passwords, tokens, cookies, session codes or the private CA key. Cut them
  out or redact them before you attach anything.
- Link the card in the results row, and note on the card the results comment
  it came from.
- A defect **blocks promotion** when it loses data, loses the session (a
  second sign-in), breaks install or upgrade, lets the app trust a
  certificate it should not, crashes, or misses a T12 target. Anything else
  can ship and is fixed in a later release; say which in the verdict line.
- A failure already filed: add the new rc and device to the existing card
  instead of opening a duplicate.

## 8. Open questions

- Which PR is "the release PR" when an rc covers several merged PRs. This
  plan uses the PR the rc was built from.
- How to force WebView cookie loss on a real device without root (the
  P1-0 spike could not kill the network process alone). Until P1-3 adds a
  way, T19's real hour is the check.
- Whether P1-4's file chooser offers the camera for `accept="image/*"`
  inputs (T16).
- Android 16 is adding a local network permission. It is opt-in for now, and
  Google says it "will be enforced at a later Android release". WebView
  traffic inherits the host app's permission
  (https://developer.android.com/about/versions/16/behavior-changes-16). Once
  enforced, LAN-HTTP may need a permission prompt; add a case then.
