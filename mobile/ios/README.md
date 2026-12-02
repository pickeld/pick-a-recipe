# Pick-a-Recipe — iOS app

UIKit app, iPhone only, iOS 18 and later, built with Xcode 26. Unsigned for now:
it runs in the simulator, not on a device.

## Building

The Xcode project is generated from `project.yml` and not committed. Install
[XcodeGen](https://github.com/yonaskolb/XcodeGen) 2.49.0, then from this
directory:

```bash
xcodegen generate
xcodebuild test -project PickARecipe.xcodeproj -scheme PickARecipe \
  -destination 'platform=iOS Simulator,name=iPhone 17' CODE_SIGNING_ALLOWED=NO
```

The `mobile-ios` job in `.github/workflows/ci.yml` runs the same on every pull
request. It stamps `CFBundleVersion` from a fixed tag through
`scripts/version_code.py` (`v26.12.03-2` is `26120302`), the integer the
server's `min_app_build.ios` is compared with. `CFBundleShortVersionString`
stays `0.0.0` until there is an iOS release workflow.

## Server setup

On first launch the app asks for a server address, normalised by the rules in
`docs/plans/p1-5-ios-skeleton.md` (shared with the Android app), and warns
before connecting to a plain-`http://` one. The address is saved only once the
server passes the handshake; a saved address is checked again on every launch.
A server that redirects the handshake is not followed: enter its final address.
**Change server** clears the saved address. This build stops at **Server
connected**; sign-in is P1-6. Copy is in English and Hebrew, in
`PickARecipe/Resources/*.xcstrings`.

## Server handshake

The app checks `GET <server>/api/app/handshake` (P0-6) before anything else.
The tests read `contracts/fixtures/handshake.v1.json`, which `project.yml`
bundles into the test target.

HTTP addresses are allowed (`NSAllowsArbitraryLoads`, see `Config/Info.plist`).
HTTPS certificates get the system's normal checks, so a self-signed server
needs its root certificate installed and trusted on the simulator or device.

The simulator does not enforce Local Network privacy, so the permission prompt
and the denied-access screen can only be checked on a signed device build.
