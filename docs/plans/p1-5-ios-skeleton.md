# P1-5 implementation plan: unsigned iOS server setup

Build a UIKit app that lets a user choose a server, checks whether it is compatible, and stops at a **Server connected** screen. Keep the compatibility check independent of UIKit and hand the validated server address, handshake response, and negotiated bridge level to one coordinator. P1-6 can replace the success screen with sign-in; P1-7 can install the tab and path-config navigator after sign-in; P1-8 can add the WebView without changing server setup.

Use **two serial PRs** to stay near the 600-line limit.

## Files and responsibilities

| File | Work | PR A / B lines |
|---|---|---:|
| `.github/workflows/ci.yml` | Add unsigned `mobile-ios` simulator test job. | 47 / — |
| `mobile/ios/.gitignore` | Ignore the generated `.xcodeproj` and local build artifacts. | 4 / — |
| `mobile/ios/project.yml` | XcodeGen application target, XCTest target, and shared scheme. | 32 / — |
| `mobile/ios/Config/Info.plist` | Bundle metadata, UIKit scene, URL scheme, permissions, and ATS. Keep outside target resource discovery. | 48 / — |
| `mobile/ios/README.md` | Simulator and CI commands, build stamping, handshake dependency, HTTP/TLS behavior, and device-test limits. | 24 / 10 |
| `mobile/ios/PickARecipe/App/AppLifecycle.swift` | `@main AppDelegate` and `SceneDelegate`; boot a minimal window in A, retain and start the coordinator in B. | 26 / 4 |
| `mobile/ios/PickARecipe/App/AppCoordinator.swift` | `@MainActor` owner of picker → checking → problem or ready. Owns the current attempt, persistence, retry, and server switching. | — / 80 |
| `mobile/ios/PickARecipe/Server/ServerURL.swift` | Foundation-only `ServerURL.normalise(_:)`, `isInsecure`, and `handshakeURL`. Port the Flutter normalizer (mobile/lib/src/core/server_store.dart). | 47 / — |
| `mobile/ios/PickARecipe/Server/ServerStore.swift` | `KeyValueStore`, `UserDefaultsKeyValueStore`, and `ServerStore.read/save/clear` under `server.base_url`. No credentials. | 25 / — |
| `mobile/ios/PickARecipe/Server/HandshakeResponse.swift` | `Decodable & Sendable` wire types, including opaque revisions and `[String: JSONValue]` features. | 60 / — |
| `mobile/ios/PickARecipe/Server/HandshakeCheck.swift` | `HandshakeClient`, pure response/transport verdict functions, and the ready result carrying response + bridge level. Wire in the denial probe in B. | 76 / 10 |
| `mobile/ios/PickARecipe/Server/LocalNetworkProbe.swift` | `LocalNetworkProbing` and bounded `NWConnection` implementation. | — / 39 |
| `mobile/ios/PickARecipe/Screens/ServerPickerViewController.swift` | URL entry, inline validation, HTTP warning before Connect, and submit callback. | — / 58 |
| `mobile/ios/PickARecipe/Screens/ServerStatusViewController.swift` | One view controller for checking, problems, and ready. Renders localized text and actions; does not decide navigation. | — / 83 |
| `mobile/ios/PickARecipe/Resources/InfoPlist.xcstrings` | Localize the app name and three system permission prompts. | 73 / — |
| `mobile/ios/PickARecipe/Resources/Localizable.xcstrings` | English source keys with manual Hebrew translations. | — / 280 |
| `mobile/ios/PickARecipeTests/ServerStoreTests.swift` | Port all Flutter fixtures and add endpoint-construction regressions. Use an in-memory store. | 54 / — |
| `mobile/ios/PickARecipeTests/HandshakeVerdictTests.swift` | Fixture-driven wire and compatibility tests; add injected denial classification in B. | 69 / 10 |
| **Estimated total** | Catalogs count; generated project does not. | **585 / 574** |

**PR A — foundation:** Bootable unsigned app, build configuration, CI, URL/store code, handshake decoding and classification, unit tests. No network request on launch yet. **PR B — server setup:** Coordinator, screens, permission diagnosis, and the complete bilingual flow. Land A before B or keep them in a serial stack.

**Parity note for both PRs:** No web route, backend endpoint, or bridge wire format changes. The existing Android client is unaffected; its native counterpart is P1-1 in mobile/android-next. Neither PR bumps the bridge contract.

## Project and runtime design

**`project.yml` outline**
- `name: PickARecipe`; `options.developmentLanguage: en`, `options.useBaseInternationalization: false`, `options.deploymentTarget.iOS: "18.0"`. XcodeGen derives the `en`/`he` project regions from the catalogs. Keep configuration in the spec rather than adding an `.xcconfig`; direct settings override XcodeGen's Swift 5 and iPhone+iPad presets.
- Shared settings: `SWIFT_VERSION: "6.0"`, `SWIFT_STRICT_CONCURRENCY: complete`, `TARGETED_DEVICE_FAMILY: "1"`. Build against the iOS 26 SDK selected by Xcode 26; deployment target stays at iOS 18.0. No Catalyst target, SPM packages, signing team, capabilities, or entitlements.
- `PickARecipe`: `type: application`, `platform: iOS`, `sources: [PickARecipe]`, `PRODUCT_BUNDLE_IDENTIFIER: com.pickel.pickarecipe`, `INFOPLIST_FILE: Config/Info.plist`, `GENERATE_INFOPLIST_FILE: NO`, `SWIFT_EMIT_LOC_STRINGS: YES`, `LOCALIZATION_PREFERS_STRING_CATALOGS: YES`. Defaults: `CURRENT_PROJECT_VERSION: "1"` and `MARKETING_VERSION: "0.0.0"`.
- `PickARecipeTests`: `type: bundle.unit-test`, generated test plist, app target dependency so XcodeGen sets `TEST_HOST`. Include it under `PickARecipe.scheme.testTargets`.
- **Plist:** Map `CFBundleVersion` and `CFBundleShortVersionString` to the build settings above. Set `CFBundleLocalizations` to `en` and `he`, the single-scene UIKit manifest and launch screen, `CFBundleURLTypes` with `par`, the three usage descriptions, and `ITSAppUsesNonExemptEncryption=NO`. Omit `UIDesignRequiresCompatibility`. Set only `NSAppTransportSecurity.NSAllowsArbitraryLoads=YES`; comment that adding either scoped ATS key makes iOS ignore the global key and can block HTTP on public names. This permits HTTP but does **not** disable default HTTPS certificate validation.

**Flow and networking**
- Normalize pasted input before sending any request. Default to HTTPS, lowercase the scheme and DNS host, strip userinfo/query/fragment and trailing path slashes, preserve a subpath and a non-default port, and serialize IPv6 with exactly one pair of brackets. Keep escaped path delimiters such as `%2F` encoded; test dot-segment behavior against Dart. Reject interior whitespace, unsupported schemes, malformed hosts, and explicit ports outside `1...65535`. The port range is an intentional guard for usable TCP destinations, not a claim that Dart rejects every such value. Append `api`, `app`, `handshake` as path components so `/recipes` deployments keep their prefix.
- Show a warning before Connect for normalized `http://` addresses; do not silently upgrade or block them. Save only after `.ready`. On launch, recheck a valid saved address; missing, empty, or invalid stored addresses go to the picker without a request. **Change server** cancels the attempt, clears the saved address, and prefills the last normalized address for editing. This is the hook where P1-6 adds sign-out and token invalidation before switching servers.
- Use an ephemeral `URLSession`, no auth or cookies, no cache, `waitsForConnectivity` enabled and a roughly 10-second resource deadline. Refuse redirects for this endpoint: check the exact selected address rather than silently accepting a different origin, a sign-in page, or an HTTPS downgrade. Use normal system trust with no authentication-challenge override, exception storage, or TOFU. Log classifications and error codes, not URLs, credentials, or bodies.
- Decode `schema`, optional `server_version`, `web_build`, `bridge_api.{min,max}`, `min_app_build.{ios,android}`, `path_config_version`, and `features`. Require schema `1` and valid bounds; ignore unknown keys and preserve arbitrary JSON feature values. Until P0-6 lands, treat the two revision values as opaque nonempty strings or nonnegative integers. Read the actual integer `CFBundleVersion`; do not substitute a fallback for malformed packaging. Use the highest overlap with `1...1`, from the current bridge contract (contracts/bridge-contract.json).
- For DNS/connectivity failures and timeouts, probe the same host and effective port using TCP for at most three seconds. Only `NWConnection.State.waiting` with `currentPath.unsatisfiedReason == .localNetworkDenied` warrants the Settings screen, per Apple TN3179. A failed or timed-out probe is inconclusive. No private error keys, IP-range guesses, Bonjour, or probe after a TLS failure. Use a cancellation-aware `AsyncStream` or equivalent single-completion adapter; cancel both connection and deadline on exit.
- The coordinator cancels its task when the attempt is replaced or the scene disconnects. Check attempt identity before rendering **or saving**, so a late success cannot replace a newer server. After returning from Settings, the user taps **Try again**; no automatic duplicate attempt. Use system fonts, Dynamic Type, and natural alignment for Hebrew; keep URL input LTR.

## Handshake verdicts and actions

Apply response rows in order. **Retry** means a fresh request to the same address; **Change** means return to the picker. There is no App Store link or sign-in button in P1-5.

| Input | Verdict / screen | Buttons |
|---|---|---|
| Invalid typed address | Picker, inline validation; no request | Connect after editing |
| Missing, nonnumeric, nonpositive, or overflowing bundle build | `.invalidAppBuild` — Invalid app build; no request | Change |
| Valid selection, request or probe outstanding | Checking server… | Change |
| Cancelled or superseded attempt | Discard; no error screen or persistence | Leave current screen unchanged |
| HTTP 404 from the exact handshake endpoint, any body | `.serverTooOld` — Server update needed | Retry, Change |
| Other non-200, refused redirect, non-HTTP response, or 200 with invalid payload/schema | `.notPickARecipe` — Server not recognized | Retry, Change |
| Valid 200; `min_app_build.ios > CFBundleVersion` | `.appTooOld` — App update needed | Retry, Change |
| Valid 200; app meets build minimum but bridge ranges do not overlap | `.bridgeIncompatible` — App and server are incompatible | Retry, Change |
| Valid 200; build minimum met and bridge overlaps | `.ready` — Server connected; save URL and retain context | Change |
| TLS trust or secure-connection failure | `.unreachable(.tls)` — Couldn't reach the server, with certificate guidance | Retry, Change |
| Connectivity failure and positive denial signal for this endpoint | `.localNetworkDenied` — Local network access is off | Open Settings, Retry, Change |
| Any remaining transport failure, or inconclusive probe | `.unreachable` — Couldn't reach the server | Retry, Change |
| iOS refuses to open Settings | Stay on denial screen; show manual Settings instructions | Open Settings, Retry, Change |

A 404 is intentionally a compatibility signal, not proof the address runs Pick-a-Recipe. A wrong reverse-proxy prefix can return the same status, which is why the update screen also offers **Change server**.

## English and Hebrew copy

Use the English values as the `Localizable.xcstrings` source keys. System prompts use the plist key in `InfoPlist.xcstrings`, with English also supplied in the source plist.

| English | Hebrew |
|---|---|
| Choose your server | בחירת שרת |
| Server address | כתובת השרת |
| `recipes.example.com` | `recipes.example.com` |
| Connect | חיבור לשרת |
| Enter a valid HTTP or HTTPS server address. | יש להזין כתובת שרת תקינה ב־HTTP או ב־HTTPS. |
| HTTP is not encrypted. Anyone on the network may be able to read your traffic. | חיבור HTTP אינו מוצפן. אנשים אחרים ברשת עלולים לקרוא את המידע שעובר בחיבור. |
| Checking server… | בודקים את השרת… |
| Server connected | החיבור לשרת הצליח |
| This server is compatible. Sign-in is not available in this build. | השרת תואם. הכניסה לחשבון עדיין לא זמינה בגרסה הזו. |
| Server update needed | נדרש עדכון לשרת |
| Update the Pick-a-Recipe server, then try again. | יש לעדכן את שרת Pick-a-Recipe ולנסות שוב. |
| App update needed | נדרש עדכון לאפליקציה |
| This server needs a newer build of Pick-a-Recipe. | השרת דורש גרסה חדשה יותר של Pick-a-Recipe. |
| App and server are incompatible | האפליקציה והשרת אינם תואמים |
| Use compatible versions of the app and server, or choose another server. | יש להשתמש בגרסאות תואמות של האפליקציה והשרת או לבחור שרת אחר. |
| Server not recognized | השרת לא זוהה |
| The address didn't return a compatible Pick-a-Recipe response. Check the address and try again. | לא התקבלה מהכתובת תשובה תואמת של Pick-a-Recipe. כדאי לבדוק את הכתובת ולנסות שוב. |
| Couldn't reach the server | לא הצלחנו להתחבר לשרת |
| Check your network connection and the server address, then try again. | כדאי לבדוק את החיבור לרשת ואת כתובת השרת ולנסות שוב. |
| The secure connection failed. Check that the server uses a certificate trusted by this iPhone. | החיבור המאובטח נכשל. יש לוודא שהשרת משתמש בתעודה שה־iPhone הזה נותן בה אמון. |
| Local network access is off | הגישה לרשת המקומית כבויה |
| In Settings, allow Pick-a-Recipe to access the local network, then try again. | בהגדרות, יש לאפשר ל־Pick-a-Recipe גישה לרשת המקומית ולנסות שוב. |
| Couldn't open Settings. Open it manually, then try again. | לא הצלחנו לפתוח את ההגדרות. יש לפתוח אותן ידנית ולנסות שוב. |
| Invalid app build | גרסת האפליקציה אינה תקינה |
| Rebuild Pick-a-Recipe with a valid build number. | יש לבנות את Pick-a-Recipe מחדש עם מספר בנייה תקין. |
| Try again | ניסיון חוזר |
| Change server | בחירת שרת אחר |
| Open Settings | פתיחת ההגדרות |

| Plist key | English | Hebrew |
|---|---|---|
| `CFBundleDisplayName` | Pick-a-Recipe | Pick-a-Recipe |
| `NSLocalNetworkUsageDescription` | Pick-a-Recipe connects to the server you choose, which may be on your local network. | Pick-a-Recipe מתחברת לשרת שבחרת, שעשוי להימצא ברשת המקומית שלך. |
| `NSCameraUsageDescription` | Pick-a-Recipe uses the camera to take photos for recipes. | Pick-a-Recipe משתמשת במצלמה כדי לצלם תמונות למתכונים. |
| `NSPhotoLibraryUsageDescription` | Pick-a-Recipe lets you choose photos from your photo library to use in recipes. | Pick-a-Recipe מאפשרת לבחור תמונות מספריית התמונות שלך לשימוש במתכונים. |

## CI and validation

Run on every existing CI trigger, consistent with the current workflow. No path filter, changes job, or branch-protection change. The iOS job is not a required check, but its failure still prevents the success-triggered release workflow (.github/workflows/release.yml) from tagging. Pin the runner family, Xcode, and simulator, and verify the XcodeGen release archive before unpacking it. Only the download is retried; tests use no live server and are not retried. Use a fixed tag solely to exercise real build stamping: scripts/version_code.py yields `2612003` for v26.12.3, and the marketing version is `26.12.3`. CI cannot depend on the head's release tag, since release runs afterward.

```yaml
  mobile-ios:
    name: iOS app (simulator)
    runs-on: macos-26
    timeout-minutes: 30
    defaults:
      run:
        shell: bash
        working-directory: mobile/ios
    env:
      DEVELOPER_DIR: /Applications/Xcode_26.6.app/Contents/Developer
      VERSION_TAG: v26.12.3
    steps:
      - uses: actions/checkout@v4

      - name: Install XcodeGen 2.49.0
        run: |
          archive="$RUNNER_TEMP/xcodegen.zip"
          curl --fail --silent --show-error --location \
            --connect-timeout 10 --max-time 60 --retry 3 --retry-all-errors \
            --output "$archive" \
            https://github.com/yonaskolb/XcodeGen/releases/download/2.49.0/xcodegen.zip
          printf '%s  %s\n' \
            <SHA256-VERIFIED-BY-IMPLEMENTER> \
            "$archive" | shasum -a 256 -c -
          unzip -q "$archive" -d "$RUNNER_TEMP"

      - name: Generate and test unsigned simulator app
        run: |
          xcodebuild -version
          "$RUNNER_TEMP/xcodegen/bin/xcodegen" generate
          build_number="$(python3 ../../scripts/version_code.py -- "$VERSION_TAG")"
          xcodebuild test -project PickARecipe.xcodeproj -scheme PickARecipe \
            -configuration Debug \
            -destination 'platform=iOS Simulator,name=iPhone 17,OS=26.5' \
            -destination-timeout 120 -parallel-testing-enabled NO \
            -derivedDataPath "$RUNNER_TEMP/PickARecipeDerivedData" \
            -resultBundlePath "$RUNNER_TEMP/PickARecipeTests.xcresult" \
            CODE_SIGNING_ALLOWED=NO "CURRENT_PROJECT_VERSION=$build_number" \
            "MARKETING_VERSION=${VERSION_TAG#v}"

      - name: Upload failed test results
        if: failure()
        uses: actions/upload-artifact@v4
        with:
          name: ios-test-results
          path: ${{ runner.temp }}/PickARecipeTests.xcresult
          if-no-files-found: ignore
```

**XCTest:** Port the Flutter suite (mobile/test/server_store_test.dart): bare host, explicit HTTP, trimming, trailing slashes, port/subpath, dropping credentials/query/fragment, bracketed IPv6, invalid inputs, HTTP detection, and store round-trip/empty value. Add uppercase/default ports, port boundaries, escaped paths, and exact handshake URL construction for subpaths and IPv6. Use status plus JSON fixtures for the verdicts: 404 precedence, representative non-200s, malformed/unsupported schema, min-build equality and precedence, bridge overlap and invalid ranges, missing optional version, and unknown keys/feature values. Inject the denial signal to verify that an inconclusive probe and a TLS failure never suggest network permissions. No live server, `URLProtocol` global state, or permission prompts in CI.

**Linux sanity checks** after the files exist:
```bash
git diff --check
python3 scripts/version_code.py -- v26.12.3
python3 -m plistlib ... (validate mobile/ios/Config/Info.plist parses)
python3 -m json.tool mobile/ios/PickARecipe/Resources/InfoPlist.xcstrings >/dev/null
python3 -m json.tool mobile/ios/PickARecipe/Resources/Localizable.xcstrings >/dev/null
actionlint .github/workflows/ci.yml   # if installable
python3 -c 'import pathlib, yaml; yaml.safe_load(pathlib.Path("mobile/ios/project.yml").read_text())'
swiftc -swift-version 6 -typecheck mobile/ios/PickARecipe/Server/ServerURL.swift mobile/ios/PickARecipe/Server/ServerStore.swift   # if a toolchain is available
```
The macOS job is the build authority for UIKit, XcodeGen, and XCTest. Its iOS 26.5 simulator does not prove runtime behavior on iOS 18 or enforce Local Network privacy.

## Risks and owner sign-offs
- P0-6 is not present at this base. A passing simulator test proves behavior against the planned fixtures, not a live handshake.
- Unsigned only. No App Store update link, provisioning, release artifact, App Group, or Keychain work. A self-signed HTTPS endpoint needs a trusted root installed on the test device or simulator.
- Hosted images rotate. Replace the Xcode/runtime pairing deliberately if GitHub removes it. Keep the initial job to one simulator leg.
- Product sign-offs: the simulator build stops at the connected screen; the configured URL must be canonical rather than redirecting; physical-device permission QA waits for signed builds.

## Changes from the plan

**PR A (`t3/p1-5a-ios-foundation`)**

- **Base and build stamping.** main moved to daily release tags (#92) before this branch was cut. CI stamps `CFBundleVersion` from `v26.12.03-2`, which `scripts/version_code.py` maps to `26120302`, and no longer overrides `MARKETING_VERSION`: the script's docstring leaves `CFBundleShortVersionString` to a future iOS release workflow, and a daily tag such as `26.12.03-2` is not a valid one. It stays `0.0.0`.
- **XcodeGen digest.** `ae5598b33a19ad1e23e775d6648f97375c3529c970905f489358a21055b65e53`, computed with `sha256sum` on the downloaded `xcodegen.zip` (5,799,747 bytes) and equal to the `digest` GitHub's release API reports for that asset. The release notes publish no checksum.
- **Handshake fields follow P0-6** (`901dd80`, `contracts/fixtures/handshake.v1.json`). There is no `server_version`; it is ignored like any unknown key. `web_build` and `path_config_version` decode as nonempty strings only, not integers. The fixture is inlined in `HandshakeVerdictTests.swift` until P0-6 is on main.
- **Files.** The `URLSession` client is in its own `Server/URLSessionHandshakeClient.swift`, so `HandshakeCheck.swift` stays Foundation-only and its tests also run on Linux. `HandshakeCheck.run` takes the client as a protocol, and the tests drive it with a stub.
- **User agent.** The handshake request sends `User-Agent: PickARecipeApp/<build> (ios; bridge 1)`, the token from AGENTS.md on its own: `URLSession` gives no stock user agent to append to. P0-6 logs these three fields.
- **Device family** is set on each target, because XcodeGen's iOS platform preset sets `TARGETED_DEVICE_FAMILY: '1,2'` at target level and would override a project-level value. `SWIFT_VERSION` stays project-level, overriding the project-level `base.yml` preset.
- **Stored address.** `ServerStore.read()` returns the saved value normalised again, and nil if it no longer normalises.

**Server address rules**, which the Android app (P1-1) implements identically:

1. Trim leading and trailing Unicode whitespace. Empty, or any remaining character that is not printable ASCII (`0x21`–`0x7E`), is nil. This rejects interior whitespace of any kind and non-ASCII hosts.
2. No `://` means prefix `https://`. The scheme is the text before the first `://`, lowercased, and must be `http` or `https`.
3. The authority runs to the first `/`, `?` or `#`; the path from there to the first `?` or `#`. Query and fragment are dropped. Userinfo, up to the last `@` in the authority, is dropped.
4. A host in brackets must be a valid IPv6 address (hex groups of 1–4 digits, at most one `::` standing for at least one group, an optional trailing dotted IPv4, no zone ID). It is lowercased and written with exactly one pair of brackets; after `]` only `:port` may follow. Otherwise the host is everything before the first `:`, lowercased, and must match `[a-z0-9]([a-z0-9.-]*[a-z0-9])?`; a second `:` is nil. An unbracketed IPv6 address is nil.
5. A port must be ASCII digits with a value in `1...65535`, leading zeros allowed (`08443` is `8443`). An empty port after `:` means none. 443 for https and 80 for http are dropped.
6. The path may only hold RFC 3986 path characters (`A-Za-z0-9-._~!$&'()*+,;=:@/`) and well-formed `%XX` escapes, kept as typed (`%2F` stays encoded). Trailing slashes are removed. A dot segment, literal or `%2e`-encoded, is nil, as on Android (2026-12-03 review): a client or proxy would resolve it away, so the checked address would differ from the saved one.
7. The result is `scheme://host[:port][path]`. The handshake URL is that plus `/api/app/handshake`, so a subpath is kept.

Every case below is in `PickARecipeTests/ServerStoreTests.swift`. Inputs are JSON strings.

| Input | Normalised |
|---|---|
| `"recipes.example.com"` | `https://recipes.example.com` |
| `"http://192.168.1.10:5006"` | `http://192.168.1.10:5006` |
| `"  https://recipes.example.com  "` | `https://recipes.example.com` |
| `"https://recipes.example.com/"` | `https://recipes.example.com` |
| `"https://example.com/recipes///"` | `https://example.com/recipes` |
| `"example.com:8443/recipes"` | `https://example.com:8443/recipes` |
| `"https://example.com/app?tab=1#top"` | `https://example.com/app` |
| `"http://[::1]:5006"` | `http://[::1]:5006` |
| `"https://bob:hunter2@example.com"` | `https://example.com` |
| `""` | nil |
| `"   "` | nil |
| `"ftp://example.com"` | nil |
| `"javascript://example.com"` | nil |
| `"https://"` | nil |
| `"where are my recipes"` | nil |
| `"HTTPS://Recipes.Example.COM/Recipes"` | `https://recipes.example.com/Recipes` |
| `"https://example.com:443"` | `https://example.com` |
| `"http://example.com:80/recipes"` | `http://example.com/recipes` |
| `"http://example.com:443"` | `http://example.com:443` |
| `"https://example.com:80"` | `https://example.com:80` |
| `"example.com:08443"` | `https://example.com:8443` |
| `"example.com:"` | `https://example.com` |
| `"example.com:1"` | `https://example.com:1` |
| `"example.com:65535"` | `https://example.com:65535` |
| `"example.com:0"` | nil |
| `"example.com:65536"` | nil |
| `"example.com:99999999999999999999"` | nil |
| `"example.com:80a"` | nil |
| `"example.com:-1"` | nil |
| `"example.com:8080:1"` | nil |
| `"[::1]"` | `https://[::1]` |
| `"https://[2001:DB8::1]:8443/r/"` | `https://[2001:db8::1]:8443/r` |
| `"http://[::ffff:192.168.1.1]"` | `http://[::ffff:192.168.1.1]` |
| `"http://[1:2:3:4:5:6:7:8]:443"` | `http://[1:2:3:4:5:6:7:8]:443` |
| `"http://::1"` | nil |
| `"http://[::1"` | nil |
| `"http://[[::1]]"` | nil |
| `"http://[::1]x"` | nil |
| `"http://[1::2::3]"` | nil |
| `"http://[fe80::1%25en0]"` | nil |
| `"http://[1:2:3:4:5:6:7::8]"` | nil |
| `"http://[example.com]"` | nil |
| `"http://[::1.2.3.256]"` | nil |
| `"https://example.com/a%2Fb/"` | `https://example.com/a%2Fb` |
| `"https://example.com/a/./b/../recipes"` | `https://example.com/a/recipes` |
| `"https://example.com/recipes/.."` | `https://example.com` |
| `"https://example.com/me@home"` | `https://example.com/me@home` |
| `"https://-example.com"` | nil |
| `"https://example.com."` | nil |
| `"https://exa_mple.com"` | nil |
| `"rezepte.b\u00e4ckerei.de"` | nil |
| `"https://example.com/{x}"` | nil |
| `"https://example.com/%zz"` | nil |
| `"\u00a0recipes.example.com\u3000"` | `https://recipes.example.com` |
| `"\u3000"` | nil |
| `"recipes\u2003example.com"` | nil |
| `"recipes.\texample.com"` | nil |
| `"https://example.com/a\nb"` | nil |

Handshake URL: `https://example.com` gives `https://example.com/api/app/handshake`, `https://example.com/recipes` gives `https://example.com/recipes/api/app/handshake`, and `http://[::1]:5006` gives `http://[::1]:5006/api/app/handshake`. `isInsecure` is true for `http://192.168.1.10:5006` and false for `https://recipes.example.com`.

Checked against the Flutter `normaliseServerUrl` with Dart 3.14.2: 51 of the 58 cases agree, including dot segments, IPv6 lowercasing, empty and zero-padded ports, `%2F` and Unicode trimming. The 7 that differ are intentional. Dart returns `https://example.com:0`, `:65536` and `:-1`, percent-encodes `{x}` and `%zz` in the path, and throws on `example.com:99999999999999999999` (`FormatException`) and `http://[1:2:3:4:5:6:7::8]` (`IndexError`). Those two exceptions are bugs in the Flutter app, not covered here.

### Coordinator change (2026-12-02)
- A 2xx JSON body with an integer `schema` greater than 1 now maps to `.appTooOld` ("App update needed"), not `.notPickARecipe`, matching the Android app (P1-1b). `schema` 0, missing or non-integer still maps to `.notPickARecipe`. A 404 still wins. Test: `testNewerSchemaNeedsAppUpdate`. Not yet compiled: the Linux Swift sandbox could not link when re-run, and the owner parked iOS before CI ran.
- 2026-12-02: the owner parked iOS (P1-5) in favour of Android. These branches stay local and unpushed until iOS resumes.

**PR B (`t3/p1-5b-ios-server-setup`)**

- **HTTP warning** appears under the field as soon as the typed address normalises to `http://`, so it is on screen before Connect; Connect then proceeds without a second confirmation.
- **Status screen** also shows the address being checked, left to right, under the message.
- **Probe wiring.** `LocalNetworkProbing` lives in `HandshakeCheck.swift` so the denial tests run without Network.framework; only `NWLocalNetworkProbe` is in `LocalNetworkProbe.swift`. The probe runs after `timedOut`, `cannotFindHost`, `cannotConnectToHost`, `networkConnectionLost`, `notConnectedToInternet` or `dnsLookupFailed`, never after a TLS code. The first `waiting` state decides: denial only with `unsatisfiedReason == .localNetworkDenied`; otherwise it is inconclusive. `ServerURL.endpoint(of:)` takes host and effective port from the canonical address itself, IPv6 without brackets, rather than from `URLComponents`.
- **Catalogs.** `Localizable.xcstrings` holds the Hebrew values only; the English source keys are the values. The `recipes.example.com` placeholder is a plain string, not a catalog entry, since it is the same in both languages.
- **Size.** B is about 770 changed lines, 276 of them `Localizable.xcstrings` (27 keys at about 10 lines of JSON each). Without the catalog it is under 500. If that is too large, the Hebrew can move to `he.lproj/Localizable.strings` (one line per key, about 30 lines) at the cost of Xcode's catalog tooling; no string is dropped either way.
