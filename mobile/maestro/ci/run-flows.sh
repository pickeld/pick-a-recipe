#!/usr/bin/env bash
# Runs the Maestro smoke flows on the one booted emulator: installs the APK,
# switches to gesture navigation, runs the directory (config.yaml order), then
# the 09 share trio with its adb step. Used by .github/workflows/maestro.yml
# inside android-emulator-runner; works the same against a local emulator.
#
#   APK=path/to/app-debug.apk LOCALE=en OUT=maestro-out mobile/maestro/ci/run-flows.sh
#
# Env: APK (required), LOCALE (en|he, default en), APP_ID (default the debug
# id), SERVER_URL (default http://10.0.2.2:5006), SHARE_URL, OUT (default
# maestro-out). Exits non-zero when any flow failed.
set -uo pipefail

: "${APK:?set APK to the debug APK path}"
LOCALE="${LOCALE:-en}"
APP_ID="${APP_ID:-com.pickel.pickarecipe.debug}"
SERVER_URL="${SERVER_URL:-http://10.0.2.2:5006}"
SHARE_URL="${SHARE_URL:-https://example.com/maestro-share}"
OUT="${OUT:-maestro-out}/$LOCALE"
FLOWS="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$OUT"

adb wait-for-device
adb install -r -g "$APK" || exit 1

# Hebrew runs need the device in Hebrew: the native strings follow the app
# locale and the web follows the WebView's first language. The workflow boots
# the emulator with -change-locale; this is the fallback when that did not take.
device_locale() { adb shell getprop persist.sys.locale | tr -d '\r'; }
if [[ "$LOCALE" == he && ! "$(device_locale)" =~ ^(he|iw) ]]; then
  echo "Device locale is '$(device_locale)'; switching to he-IL"
  adb root >/dev/null && sleep 2 && adb wait-for-device
  adb shell setprop persist.sys.locale he-IL
  adb shell setprop ctl.restart zygote
  sleep 10
  until adb shell pm path android >/dev/null 2>&1; do sleep 2; done
  sleep 15
  [[ "$(device_locale)" =~ ^(he|iw) ]] || { echo "::error::Could not switch the emulator to Hebrew"; exit 1; }
fi
echo "Device locale: $(device_locale)"

# 05-back-navigation's edge swipe needs gesture navigation.
adb shell cmd overlay enable com.android.internal.systemui.navbar.gestural || true

envs=(-e "LOCALE=$LOCALE" -e "APP_ID=$APP_ID" -e "SERVER_URL=$SERVER_URL" -e "SHARE_URL=$SHARE_URL")
status=0

maestro test "${envs[@]}" --format junit --output "$OUT/report.xml" \
  --test-output-dir "$OUT/smoke" "$FLOWS" || status=1

# Share-to-import: prepare, send the intent to ShareActivity, check.
if maestro test "${envs[@]}" --test-output-dir "$OUT/share" "$FLOWS/09-share-import.yaml"; then
  adb shell am start -a android.intent.action.SEND -t text/plain \
    --es android.intent.extra.TEXT "$SHARE_URL" \
    -n "$APP_ID/com.pickel.pickarecipe.share.ShareActivity" || status=1
  maestro test "${envs[@]}" --test-output-dir "$OUT/share-check" "$FLOWS/09-share-import-check.yaml" || status=1
else
  status=1
fi

adb exec-out screencap -p > "$OUT/last-screen.png" || true
exit "$status"
