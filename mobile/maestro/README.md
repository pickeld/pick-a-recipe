# Maestro smoke flows (Android)

End-to-end smoke tests for the Kotlin app in `mobile/android-next`, run with
[Maestro](https://docs.maestro.dev) against an emulator and a local server.
One set of flows covers English and Hebrew. CI does not run them yet.

Most flows target screens that land with P1-2 5/6 (native sign-in) and P1-3
(tabs, More, WebView host). Until then only `00-launch` and the first half of
`01-pick-server` can pass. Every selector written ahead of the code carries a
`VERIFY after P1-3` comment, listed [below](#verify-list).

## Files

| Flow | Checks |
| --- | --- |
| `00-launch` | Fresh install opens on the server picker, and again after a relaunch |
| `01-pick-server` | Malformed address refused; `SERVER_URL` passes the handshake; saved across a relaunch |
| `02-sign-in` | Wrong password refused; right one lands on Extract; session survives a relaunch |
| `03-tabs` | Five tabs open their roots; native More rows; each tab keeps its own stack |
| `04-open-recipe` | Seeded recipe opens from Library; up returns to the Library root |
| `05-back-navigation` | Back and the predictive back gesture, with and without an open sheet; tab root goes to Extract; Extract exits |
| `06-shopping-check-off` | Seeded item checks off and back on (leaves it unchecked) |
| `07-cook-timer` | Cook mode is full screen; a step timer starts and is dismissed; exit returns to the recipe |
| `08-sign-out` | Sign out from More returns to sign-in on the same server; stays signed out after a relaunch |
| `09-share-import`, `09-share-import-check` | Shared URL opens on Extract; needs an adb step, see [Share-to-import](#share-to-import) |

`common/` holds subflows (`launch-clean`, `pick-server`, `sign-in`,
`signed-in`, `open-recipe`) and `strings.js`. `config.yaml` sets the run order
and leaves the 09 flows out of a directory run. Every flow except
`09-share-import-check` starts from `launchApp: clearState: true`, so each one
runs alone; the 09 pair runs as described in Share-to-import.

## English and Hebrew

`common/setup.yaml` runs `common/strings.js`, which puts the strings for
`LOCALE` in `output.s` and the run settings in `output.cfg`. Flows use
`${output.s.connect}`, `${output.cfg.server}` and so on. Maestro's `runScript`
runs JavaScript only, so the strings live in one `.js` file rather than two
YAML files; one table keeps the en and he keys side by side.

Native strings come from `mobile/android-next/app/src/main/res/values{,-iw}`,
web strings from `ui/frontend/src/locales/{en,he}.ts`. Text selectors are
regular expressions, so `strings.js` escapes `.` and `()`. The Extract page
(`home-page.tsx`) is not translated yet, so its placeholder is English in both.

`LOCALE` only picks the strings. The app must also run in that language:

- **Per-app language (Android 13+).** Settings > Apps > Pick-a-Recipe (dev) >
  Language > עברית. The app lists Hebrew there because it builds with
  `generateLocaleConfig` ([developer.android.com/guide/topics/resources/app-languages](https://developer.android.com/guide/topics/resources/app-languages)).
  From a shell, recent Android images have
  `adb shell cmd locale set-app-locales com.pickel.pickarecipe.debug --locales iw`;
  developer.android.com does not document that command, so check
  `adb shell cmd locale help` on your image first.
- **Whole device.** `maestro start-device --platform android --device-locale he_IL`
  creates an emulator in that locale; `maestro test` itself cannot set one
  ([docs.maestro.dev, test in different locales](https://docs.maestro.dev/maestro-flows/flow-control-and-logic/test-in-different-locales)).

Android names Hebrew `iw`, as in the app's `values-iw` folder
([app-languages sample `locale_config.xml`](https://developer.android.com/guide/topics/resources/app-languages)).
The web app picks Hebrew when the WebView's first language starts with `he` or
`iw` (`ui/frontend/src/lib/language.ts`). `clearState` wipes the web app's
saved language choice. Whether it also wipes the per-app language is not
confirmed. If the Hebrew run shows English after a reset, use the device
locale instead.

## Run locally

1. **Server.** Start it from the root `docker-compose.yml`. Native sign-in needs
   `JWT_SECRET_KEY`, which that file does not set, so add a local, uncommitted
   `docker-compose.override.yml`:

   ```yaml
   services:
     pick-a-recipe:
       build: .   # test the checked-out code, not :latest
       environment:
         - JWT_SECRET_KEY=maestro-local-only
   ```

   Then `docker compose up -d --build`. Use a fresh volume for a fresh seed
   (`docker compose down -v` wipes it).

2. **Seed the server.** The flows need one user, one recipe with a timed step
   and one shopping item. Run this once against an empty server:

   ```bash
   S=http://localhost:5006 J=$(mktemp)
   curl -fsS -c "$J" -H 'Content-Type: application/json' "$S/api/setup" \
     -d '{"username":"maestro","password":"maestro-smoke-pass","confirm_password":"maestro-smoke-pass"}'
   curl -fsS -b "$J" -c "$J" -H 'Content-Type: application/json' "$S/auth/local/login" \
     -d '{"username":"maestro","password":"maestro-smoke-pass"}'
   curl -fsS -b "$J" -H 'Content-Type: application/json' "$S/api/kitchen/recipes" \
     -d '{"name":"Maestro soup","servings":2,"ingredients":["1 onion"],"steps":["Simmer the onion for 3 minutes.","Serve."]}'
   curl -fsS -b "$J" -H 'Content-Type: application/json' "$S/api/kitchen/shopping/items" \
     -d '{"food":"Maestro lemons"}'
   ```

   TODO: a committed seed step once CI runs these flows. These are throwaway
   test credentials; never reuse them on a real server.

3. **Emulator and app.** Start an emulator with gesture navigation (for
   `05`), then `cd mobile/android-next && ./gradlew installDebug`. The debug
   build is `com.pickel.pickarecipe.debug` (`applicationIdSuffix` in
   `app/build.gradle.kts`). The emulator reaches the host's `localhost` at
   `10.0.2.2`
   ([developer.android.com/studio/run/emulator-networking-address](https://developer.android.com/studio/run/emulator-networking-address)).

4. **Run.** Install the Maestro CLI ([docs.maestro.dev](https://docs.maestro.dev)), then from the repository root:

   ```bash
   maestro test mobile/maestro                           # English, defaults
   maestro test -e LOCALE=he mobile/maestro              # Hebrew, after the locale switch above
   maestro test -e SERVER_URL=http://10.0.2.2:5006 mobile/maestro/02-sign-in.yaml
   ```

### Variables

Pass with `-e NAME=value`. Defaults are in `common/strings.js`.

| Name | Default | Use |
| --- | --- | --- |
| `APP_ID` | `com.pickel.pickarecipe.debug` | Release builds are `com.pickel.pickarecipe` |
| `LOCALE` | `en` | `en` or `he`: which strings the flows expect |
| `SERVER_URL` | `http://10.0.2.2:5006` | Typed into the picker. An `http://` address also checks the HTTP warning |
| `USERNAME`, `PASSWORD` | `maestro`, `maestro-smoke-pass` | The seeded account |
| `RECIPE_NAME`, `SHOPPING_ITEM` | `Maestro soup`, `Maestro lemons` | The seeded data |
| `SHARE_URL` | `https://example.com/maestro-share` | Text sent by the share intent |

## Share-to-import

Maestro has no command that sends an Android intent, so the share test is three
steps. The `am start` options (`-a`, `-t`, `--es`, `-n`) are documented at
[developer.android.com/tools/adb](https://developer.android.com/tools/adb), and
a text share is `ACTION_SEND` with `text/plain` and `EXTRA_TEXT`
([developer.android.com/training/sharing/receive](https://developer.android.com/training/sharing/receive)).

```bash
APP=com.pickel.pickarecipe.debug URL=https://example.com/maestro-share
maestro test mobile/maestro/09-share-import.yaml        # signs in, then Home
adb shell am start -a android.intent.action.SEND -t text/plain \
  --es android.intent.extra.TEXT "$URL" \
  -n "$APP/com.pickel.pickarecipe.launch.LaunchActivity"
maestro test -e SHARE_URL="$URL" mobile/maestro/09-share-import-check.yaml
```

`-n` names the activity, so no chooser appears. Which activity declares the
share filter is decided in P1-3 (see the VERIFY list). For a cold start, run
`adb shell am force-stop "$APP"` before `am start`.

## Not covered

- The real Android Sharesheet UI (the intent is sent straight to the app),
  images or files shared in, and a share while signed out.
- Single sign-on (browser sign-in and its callback), `/setup`, the external
  browser, and account creation.
- Server picker error screens other than a malformed address (unreachable,
  TLS, too old, update app or server), and the WebView update screen.
- Push notifications, timer alerts when the app is in the background, wake lock.
- Pull-to-refresh, offline shopping sync, dark mode, the Language and
  Appearance rows' effects, rotation, tablets and three-button navigation.
- Typing Hebrew text: every typed value is ASCII (addresses, credentials).
- A cancelled predictive back gesture (swipe and return).

## VERIFY list

Each item is a `VERIFY after P1-3` comment. When P1-3 (and P1-2 5/6) land,
check it on a device with `maestro hierarchy`, fix the flow and drop the
comment. Compose `testTag`s reach Maestro as resource ids only under
`Modifier.semantics { testTagsAsResourceId = true }` high in the tree
([developer.android.com/develop/ui/compose/testing/interoperability](https://developer.android.com/develop/ui/compose/testing/interoperability)).

1. Sign-in screen testTags `signin_username`, `signin_password`,
   `signin_submit`, `signin_error` (`common/sign-in.yaml`,
   `common/pick-server.yaml`, `01`, `02`, `08`).
2. Tab bar testTags `tab_extract`, `tab_library`, `tab_planner`,
   `tab_shopping`, `tab_more`, and that the current tab reports
   `selected: true` (`common/sign-in.yaml`, `common/open-recipe.yaml`, `03`,
   `05`, `06`, `08`, `09`).
3. More rows: testTags `more_tasks`, `more_server_account`, `more_appearance`,
   `more_language`, `more_sign_out`, and labels Tasks, Import, Cook log,
   Settings, Log out in both languages (`03`, `05`, `08`,
   `common/strings.js`). The labels are borrowed from the web's `nav.*` keys.
4. Sign-out confirmation: whether one exists, testTag `signout_confirm` (`08`).
5. Top bar up button testTag `nav_up` (`04`).
6. The web checkbox's `aria-label` and checked state reach Maestro through the
   WebView, so `text` + `checked` finds the checkbox (`06`).
7. Cook mode (`fullscreen`) hides the tab bar (`07`).
8. With the native `timers` bridge component, the web timer tray still shows
   Pause and Dismiss; if not, use the native timer's testTags (`07`).
9. The predictive back edge swipe (start at 1% of the width) is taken as a
   back gesture on the test emulator, not as a WebView scroll (`05`).
10. The activity that receives `ACTION_SEND text/plain` (the README command
    assumes `LaunchActivity`), and that the share opens `/?url=<text>` on
    Extract without starting an extraction (`09-share-import-check`).

Also confirm on first run: that `appId: ${APP_ID || "..."}` with a default
resolves in the header, and that the `"*"` pattern in `config.yaml` does not
pick up `config.yaml` itself.
