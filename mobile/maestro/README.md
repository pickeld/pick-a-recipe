# Maestro smoke flows (Android)

End-to-end smoke tests for the Kotlin app in `mobile/android`, run with
[Maestro](https://docs.maestro.dev) against an emulator and a local server.
One set of flows covers English and Hebrew. They run on demand, locally or
through the `Maestro (Android)` workflow; no push or pull request runs them.

## Files

| Flow | Checks |
| --- | --- |
| `00-launch` | Fresh install opens on the server picker, and again after a relaunch |
| `01-pick-server` | Malformed address refused; `SERVER_URL` passes the handshake; saved across a relaunch |
| `02-sign-in` | Wrong password refused; right one lands on Library, the first tab; session survives a relaunch |
| `03-tabs` | Five tabs open their roots; native More rows; each tab keeps its own stack |
| `04-open-recipe` | Seeded recipe opens from Library; the toolbar's up button returns to the Library root |
| `05-back-navigation` | Back and the predictive back gesture, with and without an open sheet; another tab root goes to Library; Library exits |
| `06-shopping-check-off` | Seeded item checks off and back on (leaves it unchecked) |
| `07-cook-timer` | Cook mode is full screen; a step timer starts and is dismissed; exit returns to the recipe |
| `08-sign-out` | Sign out from More, confirmed, returns to sign-in on the same server; stays signed out after a relaunch |
| `09-share-import`, `09-share-import-check` | A shared URL opens the share sheet with that link; Cancel closes it. Needs an adb step, see [Share-to-import](#share-to-import) |

`common/` holds subflows (`launch-clean`, `pick-server`, `sign-in`,
`signed-in`, `open-recipe`) and `strings.js`. `config.yaml` sets the run order
and leaves the 09 flows out of a directory run. Every flow except
`09-share-import-check` starts from `launchApp: clearState: true`, so each one
runs alone. `ci/seed.py` seeds a server, `ci/run-flows.sh` runs everything on
a booted emulator.

## Selectors

The app sets no Compose `testTag`s, so the flows find native screens by their
text: the server picker, sign-in, More and the dialogs. Each string in
`common/strings.js` names its resource (`values{,-iw}/strings*.xml`) or web
locale key (`ui/frontend/src/locales/{en,he}.ts`). The tab bar is the one
native view with ids: `tab_extract`, `tab_library`, `tab_planner`,
`tab_shopping` and `tab_more` from `res/values/ids.xml`, used as the menu item
ids in `MainActivity`; the selected tab reports `selected: true`.

Text selectors are regular expressions matched against the whole text, so
`strings.js` escapes `.`, `?` and `()`.

## English and Hebrew

`common/setup.yaml` runs `common/strings.js`, which puts the strings for
`LOCALE` in `output.s` and the run settings in `output.cfg`. Maestro's
`runScript` runs JavaScript only, so the strings live in one `.js` file with
the en and he keys side by side.

`LOCALE` only picks the strings. The device must also run in that language:
native strings follow the app's locale, and the web app picks Hebrew when the
WebView's first language starts with `he` or `iw`
(`ui/frontend/src/lib/language.ts`). Use a Hebrew device:

- `maestro start-device --platform android --device-locale he_IL` creates an
  emulator in that locale
  ([docs.maestro.dev, test in different locales](https://docs.maestro.dev/maestro-flows/flow-control-and-logic/test-in-different-locales));
- or, on a `google_apis` (userdebug) emulator, let `ci/run-flows.sh` switch
  it with `LOCALE=he`, as the workflow does (`adb root`, `persist.sys.locale`,
  then a framework restart). Booting with `-change-locale he-IL` works too,
  but not under `android-emulator-runner`, whose unlock step fails after the
  framework restart it causes.

A per-app language (Settings > Apps > Pick-a-Recipe (dev) > Language) is not
enough: `clearState` may reset it, and the flows clear state at every start.

## Run locally

1. **Server.** From the repository root, with the app's Python dependencies
   (README "Manual Installation") and the web app built
   (`cd ui/frontend && npm ci && npm run build`):

   ```bash
   mkdir -p /tmp/par-maestro
   PYTHONPATH="$PWD" DATA_DIR=/tmp/par-maestro JWT_SECRET_KEY=maestro-local-only \
     python ui/app.py
   ```

   Native sign-in needs `JWT_SECRET_KEY`; `AUTH_MODE` stays `local`, the
   default, so the app shows its password form. Use an empty `DATA_DIR`:
   seeding runs first-run setup.

2. **Seed.** One admin user, one recipe with a timed step, one shopping item:

   ```bash
   python mobile/maestro/ci/seed.py --server http://localhost:5006
   ```

   These are throwaway test credentials; never seed a real server with them.

3. **Emulator and app.** Start an emulator (API 36, as the workflow uses:
   `google_apis`, `x86_64`, `pixel_6`; the API 34 image's WebView is too old
   for the app), then
   `cd mobile/android && ./gradlew installDebug`. The debug build is
   `com.pickel.pickarecipe.debug` (`applicationIdSuffix` in
   `app/build.gradle.kts`). The emulator reaches the host's `localhost` at
   `10.0.2.2`
   ([developer.android.com/studio/run/emulator-networking-address](https://developer.android.com/studio/run/emulator-networking-address)).

4. **Run.** Install the Maestro CLI ([docs.maestro.dev](https://docs.maestro.dev)),
   then from the repository root either the whole set, as CI runs it:

   ```bash
   APK=mobile/android/app/build/outputs/apk/debug/app-debug.apk LOCALE=en \
     mobile/maestro/ci/run-flows.sh
   ```

   or single flows:

   ```bash
   maestro test -e APP_ID=com.pickel.pickarecipe.debug mobile/maestro
   maestro test -e LOCALE=he -e APP_ID=com.pickel.pickarecipe.debug mobile/maestro/02-sign-in.yaml
   ```

   `run-flows.sh` also switches the emulator to gesture navigation, which
   `05` needs. Output lands in `maestro-out/<locale>/`.

   With more than one device attached, `run-flows.sh`'s bare `adb` and
   `maestro` calls need a target: export `ANDROID_SERIAL=<serial>` and put a
   `maestro` wrapper first on `PATH` that runs `maestro --device <serial> "$@"`.
   Keep the screen on for the run (a full set takes about 9 minutes; the
   flows fail on the lock screen), and leave no other UiAutomation client
   (such as another automation tool's session) connected, or the Maestro
   driver dies at startup.

### Variables

Pass with `-e NAME=value`. Defaults are in `common/strings.js` (and the flow
headers for `APP_ID`).

| Name | Default | Use |
| --- | --- | --- |
| `APP_ID` | `com.pickel.pickarecipe.debug` | Release builds are `com.pickel.pickarecipe`. Pass it explicitly: see [Open checks](#open-checks) |
| `LOCALE` | `en` | `en` or `he`: which strings the flows expect |
| `SERVER_URL` | `http://10.0.2.2:5006` | Typed into the picker. An `http://` address also checks the HTTP warning |
| `USERNAME`, `PASSWORD` | `maestro`, `maestro-smoke-pass` | The seeded account |
| `RECIPE_NAME`, `SHOPPING_ITEM` | `Maestro soup`, `Maestro lemons` | The seeded data |
| `SHARE_URL` | `https://example.com/maestro-share` | Text sent by the share intent |

## In CI

`.github/workflows/maestro.yml` runs only on `workflow_dispatch` (Actions >
Maestro (Android) > Run workflow, on any branch). Per locale (`en`, `he`) it
builds the debug APK, builds the web app, starts the server with a temporary
data dir, seeds it with `ci/seed.py`, boots an API 36 emulator with
`reactivecircus/android-emulator-runner`, and runs `ci/run-flows.sh`, which
also switches the Hebrew run's emulator to Hebrew. The artifact
`maestro-<locale>` holds the JUnit report, Maestro's screenshots and logs, and
the server log.

## Share-to-import

Maestro has no command that sends an Android intent, so the share test is
three steps. `ShareActivity` declares the `ACTION_SEND` `text/plain` filter;
`-n` names it, so no chooser appears
([developer.android.com/tools/adb](https://developer.android.com/tools/adb)).

```bash
APP=com.pickel.pickarecipe.debug URL=https://example.com/maestro-share
maestro test -e APP_ID=$APP mobile/maestro/09-share-import.yaml   # signs in, then Home
adb shell am start -a android.intent.action.SEND -t text/plain \
  --es android.intent.extra.TEXT "$URL" \
  -n "$APP/com.pickel.pickarecipe.share.ShareActivity"
maestro test -e APP_ID=$APP -e SHARE_URL="$URL" mobile/maestro/09-share-import-check.yaml
```

The check taps Cancel, so no import starts on the server.

## Not covered

- The real Android Sharesheet UI (the intent goes straight to the app),
  images or files shared in, a share while signed out, and Import itself.
- Single sign-on (browser sign-in and its callback), `/setup`, the external
  browser, and account creation.
- Server picker error screens other than a malformed address (unreachable,
  TLS, too old, update app or server), and the WebView update screen.
- Push notifications, timer alerts when the app is in the background, wake lock.
- Pull-to-refresh, offline shopping, dark mode, the Language and Appearance
  rows' effects, rotation, tablets and three-button navigation.
- Typing Hebrew text: every typed value is ASCII (addresses, credentials).
- A cancelled predictive back gesture (swipe and return).

## Open checks

Settled on a local Android 16 emulator (WebView 158), English and Hebrew:

1. The WebView does **not** report the Extract input's placeholder as hint
   text, so `03` finds the Extract page by its
   button (`extract.submit`).
2. The shopping checkbox is found by its `aria-label`, but its node reports
   `checkable=false checked=false` even when ticked, so `06` reads the state
   from the "In the cart (1)" heading instead of a `checked:` selector.
3. The predictive back edge swipe (start at 1% of the width) is taken as a
   back gesture, not as a WebView scroll (`05`).
4. A filled native field is found by its value (`01` taps `not a server` to
   empty the address field), since Compose shows the label only while empty.

Timing the flows wait for: the tab bar reports `tab_library` selected before
`MainActivity`'s open transition ends, and a tab tap during it is dropped
(`common/sign-in.yaml` waits for the seeded recipe in the Library list); the timer prompts (exact
alarms, notifications) show a moment after the chip tap, in either order
(`07`); and a checked shopping item moves to the cart section, so `06` waits
for that before tapping again.

Also unconfirmed: whether `appId: ${APP_ID || "..."}` falls back when
`APP_ID` is not passed (the workflow and `run-flows.sh` always pass it).

Found by the first CI run (2026-12-04): the API 34 image's WebView is below
the app's minimum, and `-change-locale` breaks `android-emulator-runner`'s
unlock step. The workflow now uses API 36 and lets `run-flows.sh` switch the
locale.

Skipped in CI: `07` (cook timer). On the API 36 `google_apis` CI image
Maestro does not find the timer tray's Pause button by its `aria-label`,
though the tray shows (run 47356577669); it passes on a local Android 16
emulator. Under GitHub Actions `run-flows.sh` passes `SKIP_FLOWS=07`, and the
flow's body runs only when its number is not listed. Set `SKIP_FLOWS=` to run
it anyway. Tracked on PAR-045.
