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
**Change server** first ends the session on its server (asking when one is
signed in), then clears the saved address. Copy is in English and Hebrew, in
`PickARecipe/Resources/*.xcstrings`.

## Sign-in core (P1-6a)

`PickARecipe/Auth` ports the Android auth core (`docs/plans/p1-2-android-sign-in.md`,
PR 1): the token and login-url contracts, PKCE, the `par://auth/callback` parser and
the `/api/mobile/auth/*` and `/api/mobile/me` calls. Credentials live in the Keychain
as two generic-password items, the session and the pending browser sign-in, readable
after first unlock and on this device only, so they never travel in a backup (Android
keeps credentials out of backups too). Set `PARKeychainAccessGroup` in `Info.plist` to share them with
the Share Extension once both targets are signed. On an unsigned simulator the
Keychain may answer `errSecMissingEntitlement`; that test then skips. Tests read
`contracts/fixtures/{token-pair,login-url,auth-callback}.v1.json` from the test bundle.

## Session and refresh (P1-6b)

`SessionManager`, an actor, is the only writer of the stored session in the process,
as on Android (`docs/plans/p1-2-android-sign-in.md`, PR 2). It publishes the session,
the selected server and a generation that changes on every sign-in and sign-out, and
publishes a rotated pair only after its Keychain write. Work from an older generation
or server never installs; sign-out POSTs the captured refresh token to the server that
issued it, then clears the device even when offline.

`AuthorizedClient` adds the bearer only for the selected server's scheme, host, port
and path prefix, never to the credential endpoints. On a 401 it replays once with a
bearer that changed meanwhile, or joins the one refresh flight for that session. Only
a refused refresh (400 or 401) signs out; a timeout, a 5xx, a malformed answer or a
refused replay keeps the pair for a retry inside the server's 60 s grace window.
Refreshes take `RefreshLock`, a `flock` on a file in the App Group container named by
`PARAppGroup` in `Info.plist` (the temporary directory when it is unset), and re-read
the Keychain inside it, so the Share Extension (P2-5) and the app never spend the same
token twice. A stored session carries a random sign-in id, kept across rotations: a
pair is adopted only when its id matches, and a session that changed while the
refresh waited for the lock is not refreshed at all.

## Sign-in (P1-6c)

After the handshake, `SignInFlow` follows Android's startup
(`docs/plans/p1-2-android-sign-in.md`, "Startup and sign-in state machine"). The
handshake's `mobile_auth` must be a JSON `true`, and `local_auth` or `oidc` too, or
startup stops before any auth call. A stored pair for another server is ended on that
server; a stored pair for this one is checked with `/api/mobile/me` through
`AuthorizedClient`. If `/me` can't answer, the pair stays and the form offers Try
again; a newly issued pair `/me` won't vouch for is revoked and dropped. The password
form uses `textContentType` `.username` and `.password` for AutoFill and sends the
password as typed. A 429 shows the server's own text and locks the form for its
Retry-After; a 409 `setup_required` offers `/setup` in Safari. Signed in, a placeholder
offers **Sign out** and **Change server** until the tabs arrive (P1-7).

Browser sign-in (OIDC) asks `login-url` with a PKCE S256 challenge, stores the attempt
in the Keychain, then opens `ASWebAuthenticationSession` on the `par` scheme, not
ephemeral, so the identity provider's sign-in cookie is reused. The callback comes back
only to that session: the app's open-URL handler drops every `par://auth/*` link. A
callback is claimed once, by state, for the selected server, and its code goes with the
stored verifier to the server that started it; a sign-out or server change while the
browser is open ends the attempt, so a late callback exchanges nothing. Closing the
sheet ends the attempt too, since no callback can follow it. The button shows
`sso_provider_name` from `GET /api/auth/status` when there is one.

## Server handshake

The app checks `GET <server>/api/app/handshake` (P0-6) before anything else.
The tests read `contracts/fixtures/handshake.v1.json`, which `project.yml`
bundles into the test target.

HTTP addresses are allowed (`NSAllowsArbitraryLoads`, see `Config/Info.plist`).
HTTPS certificates get the system's normal checks, so a self-signed server
needs its root certificate installed and trusted on the simulator or device.

The simulator does not enforce Local Network privacy, so the permission prompt
and the denied-access screen can only be checked on a signed device build.
