#!/usr/bin/env bash
# P1-0 navigator spike only; never merged. Runs the shared Android harness
# against every Android variant that was built, on the emulator that is already
# booted. Called once by .github/workflows/spike-mobile.yml from inside
# reactivecircus/android-emulator-runner; also usable by hand against a local AVD.
#
# Needs: adb on PATH, serve.py answering on the host, the lane manifest made by
# `summarize.py init`, and APKs from `./gradlew assembleDebug assembleDebugAndroidTest`.
#
#   OUT=artifacts/android-api35 PROFILE=smoke API_LEVEL=35 mobile/spike/harness/run-android.sh
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
SPIKE="$ROOT/mobile/spike"
OUT=${OUT:?set OUT to the lane artifact directory}
PROFILE=${PROFILE:-smoke}
API_LEVEL=${API_LEVEL:-unknown}
SERVER=${SERVER:-http://10.0.2.2:5006}
RUN_ID=${RUN_ID:-local}
SOURCE_SHA=${SOURCE_SHA:-local}
MANIFEST="$OUT/manifest.json"
SUMMARIZE=(python3 "$SPIKE/harness/summarize.py")
TEST_CLASS=com.pickarecipe.spike.harness.NavigationInstrumentedTest

profile_value() {
  python3 -c "import json,sys; print(json.load(open('$SPIKE/shared/scenarios.json'))['profiles']['$PROFILE']['$1'])"
}
SAMPLES=$(profile_value push_samples_per_block)
BLOCKS=$(profile_value blocks)

note() { "${SUMMARIZE[@]}" set --manifest "$MANIFEST" --note "$*" >/dev/null; echo "$*"; }

# Gesture navigation, verified rather than assumed.
adb shell cmd overlay enable com.android.internal.systemui.navbar.gestural >/dev/null 2>&1
sleep 3
NAV_MODE=$(adb shell settings get secure navigation_mode | tr -d '\r')
"${SUMMARIZE[@]}" set --manifest "$MANIFEST" \
  "device.api_level=$API_LEVEL" "device.navigation_mode=\"$NAV_MODE\"" \
  "device.model=\"$(adb shell getprop ro.product.model | tr -d '\r')\"" \
  "device.abi=\"$(adb shell getprop ro.product.cpu.abi | tr -d '\r')\"" \
  "device.webview_package=\"$(adb shell dumpsys webviewupdate | grep -m1 'Current WebView package' | tr -d '\r' | sed 's/^ *//')\""
[[ $NAV_MODE == 2 ]] || note "gesture navigation is not on (navigation_mode=$NAV_MODE); predictive_back will be unmeasured"

run_variant() {
  local variant=$1 dir="$SPIKE/$1" pkg out="$OUT/$1"
  mkdir -p "$out"
  if [[ ! -f $dir/settings.gradle.kts && ! -f $dir/build.gradle.kts ]]; then
    "${SUMMARIZE[@]}" variant --manifest "$MANIFEST" --variant "$variant" --status absent --reason "no Gradle project in mobile/spike/$variant"
    return
  fi
  local app_apk test_apk
  app_apk=$(find "$dir" -path '*/build/outputs/apk/debug/*.apk' -print -quit)
  test_apk=$(find "$dir" -path '*/build/outputs/apk/androidTest/debug/*.apk' -print -quit)
  if [[ -z $app_apk || -z $test_apk ]]; then
    "${SUMMARIZE[@]}" variant --manifest "$MANIFEST" --variant "$variant" --status build_failed --reason "debug or androidTest APK missing"
    return
  fi
  pkg=$(python3 -c "import json; print(json.load(open('$SPIKE/shared/scenarios.json'))['variants']['$variant']['application_id'])")
  if ! adb install -r -t "$app_apk" >"$out/install.txt" 2>&1 || ! adb install -r -t "$test_apk" >>"$out/install.txt" 2>&1; then
    "${SUMMARIZE[@]}" variant --manifest "$MANIFEST" --variant "$variant" --status install_failed --reason "adb install failed; see install.txt"
    return
  fi
  local runner
  runner=$(adb shell pm list instrumentation | tr -d '\r' | grep "(target=$pkg)" | head -1 | sed -E 's/^instrumentation:([^ ]+) .*/\1/')
  if [[ -z $runner ]]; then
    "${SUMMARIZE[@]}" variant --manifest "$MANIFEST" --variant "$variant" --status install_failed --reason "no instrumentation targets $pkg"
    return
  fi

  # Fresh app state for every variant.
  adb shell pm clear "$pkg" >/dev/null
  adb logcat -c
  adb logcat -v threadtime >"$out/logcat.txt" 2>&1 &
  local logcat_pid=$!
  # screenrecord stops at 180 s, so record back-to-back segments until told to stop.
  (
    n=0
    while [[ ! -f $out/.stop-recording ]]; do
      adb shell screenrecord --time-limit 170 "/sdcard/par-$variant-$n.mp4" >/dev/null 2>&1
      n=$((n + 1))
    done
  ) &
  local record_pid=$!

  local failures=() ran=0
  instrument() {
    local method=$1; shift
    ran=$((ran + 1))
    local log="$out/instrument-$ran-$method.txt"
    adb shell am instrument -w -e class "$TEST_CLASS#$method" \
      -e par_server "$SERVER" -e par_variant "$variant" -e par_run_id "$RUN_ID" -e par_source_sha "$SOURCE_SHA" \
      -e par_samples "$SAMPLES" "$@" "$runner" >"$log" 2>&1
    grep -q '^OK (1 test)' "$log" || failures+=("$method")
  }

  instrument signin -e par_locale en
  local signin_failed=""
  if [[ " ${failures[*]-} " == *" signin "* ]]; then
    # Everything after this that needs a session will fail too; say so where it is seen first.
    signin_failed="SIGN-IN FAILED; "
    echo "::error title=Sign-in failed ($variant, API $API_LEVEL)::neither the P0-9 handoff nor the form signed the WebView in; see instrument-1-signin.txt"
    grep -A45 'SIGN-IN FAILED' "$out/instrument-1-signin.txt" | head -50
    note "$variant: sign-in failed, so every scenario that needs a session fails as well; instrument-1-signin.txt has the server's last requests"
  elif sleep 1 && grep -q '"reason":"signed in by form"' "$out/logcat.txt"; then
    echo "::warning title=Handoff fallback ($variant, API $API_LEVEL)::the P0-9 handoff did not sign in, so signin used the form"
    note "$variant: signed in through the form fallback, not the P0-9 handoff; see web_session_handoff"
  fi
  instrument uaAudit -e par_locale en
  instrument channelAudit -e par_locale en
  local pools
  pools=$(python3 -c "import json; print(' '.join(json.load(open('$SPIKE/shared/scenarios.json'))['variants']['$variant']['pool_states']))")
  for block in $(seq 1 "$BLOCKS"); do
    # Alternate the pool order between blocks so drift cannot favour one state.
    local order=$pools
    (( block % 2 == 0 )) && order=$(tr ' ' '\n' <<<"$pools" | tac | tr '\n' ' ')
    for pool in $order; do
      instrument pushToPaint -e par_locale en -e par_pool "$pool" -e par_block "$block"
    done
  done
  for pool in $pools; do
    instrument tabsMemory -e par_locale en -e par_pool "$pool"
  done
  for locale in en he; do
    instrument backRestore -e par_locale "$locale"
    instrument predictiveBack -e par_locale "$locale"
  done
  instrument cookPresentation -e par_locale en
  instrument rendererDeath -e par_locale en
  instrument appRelaunchPrepare -e par_locale en
  adb shell am force-stop "$pkg"
  instrument appRelaunchVerify -e par_locale en
  instrument errorHttp500 -e par_locale en
  instrument errorOffline -e par_locale en
  instrument missingRoute -e par_locale en

  touch "$out/.stop-recording"
  adb shell pkill -INT screenrecord >/dev/null 2>&1
  wait "$record_pid" 2>/dev/null
  rm -f "$out/.stop-recording"
  # adb reads stdin, so keep it off the file list or it swallows every segment after the first.
  adb shell ls /sdcard/ | tr -d '\r' | grep "^par-$variant-.*\.mp4$" | while read -r video; do
    adb pull "/sdcard/$video" "$out/$video" </dev/null >/dev/null 2>&1 && adb shell rm "/sdcard/$video" </dev/null
  done
  adb exec-out screencap -p >"$out/final.png" 2>/dev/null
  adb shell dumpsys meminfo "$pkg" >"$out/meminfo-final.txt" 2>&1
  kill "$logcat_pid" 2>/dev/null
  grep ' PAR_SAMPLE' "$out/logcat.txt" >"$out/logcat-samples.txt" 2>/dev/null

  if ((${#failures[@]} == ran)); then
    "${SUMMARIZE[@]}" variant --manifest "$MANIFEST" --variant "$variant" --status test_failed --reason "every test method failed"
  else
    "${SUMMARIZE[@]}" variant --manifest "$MANIFEST" --variant "$variant" --status tested \
      --reason "$signin_failed$((ran - ${#failures[@]}))/$ran methods passed${failures:+; failed: ${failures[*]}}"
  fi
}

for variant in android-hotwire android-navigator; do
  run_variant "$variant"
done
