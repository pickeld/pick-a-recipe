# P0-4B: admin device list / revoke

Implement P0-4B as a small Flask Blueprint and an admin-only **App devices** card on the existing `/settings` page. Reuse Part A's family checks so revocation takes effect on the next authenticated request without changing token issuance, the bridge, or either native client.

## Server and API contract

Use `/api/users/...`, not the card's proposed `/api/admin/users/...`, to match the existing admin routes (ui/app.py:2161). Both endpoints use `api_admin_required` in **local and OIDC** modes: anonymous callers get `401`, non-admin cookie or Bearer callers get `403`, and cookies take precedence when both credentials are present. OIDC account mutations remain IdP-managed; app sign-ins are server-managed in both modes.

| Endpoint | Contract |
|---|---|
| `GET /api/users/<username>/devices` | `200` with `_private_json({"devices": [...]})` and `Cache-Control: private, no-store`. Each item has exactly `id` (family ID), `label` (string or null), `platform` (`ios`, `android`, or `other`), `signed_in_at`, `last_active_at`, `expires_at` (Unix seconds), and `current` (boolean). `404 {"error":"No such account."}` for an unknown username. With mobile auth off, a known account gets `200 {"devices":[]}`. |
| `DELETE /api/users/<username>/devices/<family_id>` | Empty `204` if any stored row belongs to that family and account, even if expired or already revoked. Return the same `404 {"error":"No such device."}` for a malformed ID, missing account, unknown family, or family belonging to another account. Validate with `re.fullmatch(r"[A-Za-z0-9_-]{24}", family_id)` before querying. Once all the family's rows are pruned, DELETE returns `404`. |

- **New ui/mobile_devices.py:** `list_families(username: str, user_id: int) -> list[dict]`, `family_exists_for(family_id: str, *, username: str, user_id: int, conn: sqlite3.Connection) -> bool`, `revoke_family(family_id: str, *, username: str, user_id: int) -> int | None`. Adapt the queries from 84473b5 to the current schema (ui/database.py:217). Join `users` on **both** `id = user_id` and `username`. Select only the live tip (`used_at IS NULL`, `revoked_at IS NULL`, `expires_at > now`), order by `created_at DESC, family_id`, map `created_at` → `signed_in_at`, `issued_at` → `last_active_at`. Rotation updates last activity but does not reorder devices. Never select `jti` or derive tokens.
- **Revoke atomically:** `database.get_db()` and `BEGIN IMMEDIATE` for the ownership check and update. Mirror the existing family revocation (ui/mobile_auth.py:197), scoped to `(family_id, username, user_id)`: stamp every row with `revoked_at IS NULL`, including spent rows. Return `None` for no match, `0` for already revoked, or the changed-row count. Leave DELETE usable while mobile auth is off.
- **New ui/admin_devices.py:** Register `api_list_devices(username: str)` and `api_revoke_device(username: str, family_id: str)` in `init_app(app: Flask, *, admin_required, current_identity, private_json, auth_log) -> None`. Resolve the target row with `database.get_user`. Set `current` only when the effective identity's `family_id` matches. Capture the actor before revoking, then log `app sign-in revoked: <fam[:8]>… for <user> by <actor>` on the first successful revocation, after commit. Repeats return `204` without duplicating the log. Leave database errors visible.
- **Wiring:** only the import and `init_app` call in ui/app.py after kitchen registration (~:2963), before the SPA catch-all. Inject existing helpers and logger; neither new module imports `app`. Bearer validation (ui/mobile_auth.py:303) already checks the live tip. In-flight requests and Socket.IO disconnects are out of scope.
- **Usernames:** OIDC usernames are stored without local validation (may contain `/`). Use Flask's `<path:username>` on these two routes and cover one such OIDC username in tests.

## Settings UI

In ui/frontend/src/pages/settings-page.tsx (~:565), mount `DevicesCard` alongside Accounts, **outside** the `localAuth` condition and after the non-admin return. Settings uses `/api/me`, which lacks the mobile flag; reuse the login page's `['authStatus']` query (login-page.tsx:121), enabled only for admins. Mount the card only when `mobile_auth_enabled === true`; show a localized status error if the check fails.

- **New src/lib/devices-api.ts:** define `AdminDevice` locally; `listDevices(username): Promise<{ devices: AdminDevice[] }>`, `revokeDevice(username, familyId): Promise<void>`, `deviceListKey(username)`. Encode path parameters, reuse `request`, use `ApiError` to detect a stale-target `404`. Leave lib/api.ts unchanged.
- **New src/components/settings/devices-card.tsx:** `DevicesCard()` shares `['users']` with UsersCard (api.listUsers works in OIDC too). Expand each username on demand and fetch only while its device list is mounted; don't retain a collapsed user's device data. Show count, label or unnamed fallback, platform, three dates, current-session badge. Single controlled `AlertDialog` with the current-session warning when applicable. Disable repeat submit while pending; on success close, invalidate that user's list, toast. On `404`, refresh and explain the sign-in no longer exists; other errors show localized failure and allow retry. Distinct loading, failed and empty states.
- **Formatting and reset copy:** new src/lib/devices.ts `formatDeviceDate(seconds: number, language: string): string` using browser-local time and `he-IL` / `en-GB` (like planner-page.tsx:32). In users-card.tsx (~:159-194), replace the stale reset description ("Their existing sessions stay signed in") and invalidate that user's device list on successful reset. Browser sessions stay signed in; app sign-ins end.
- **Docs:** short Settings note in ui/README.md (~:97). PR body: "No native client changes. This adds an admin card to the existing `/settings` web route and uses the existing revoked-session response. Flutter has no admin UI; no route, mobile endpoint, or bridge contract changes."

## Locale copy

Add to ui/frontend/src/locales/en.ts and he.ts (users block ~:397). Reuse `common.loading` and `common.cancel`. Keys under `users.devices.` unless shown in full.

| Key | English | Hebrew |
|---|---|---|
| `title` | App devices | מכשירים מחוברים לאפליקציה |
| `description` | View or end app sign-ins for any account. | כאן אפשר לראות ולנתק התחברויות לאפליקציה עבור כל חשבון. |
| `none` | No signed-in app devices. | אין מכשירים שמחוברים לאפליקציה. |
| `revoke` | Sign out device | ניתוק מכשיר |
| `revokeTitle` | End this app sign-in? | לסיים את ההתחברות הזו לאפליקציה? |
| `revokeBody` | This app sign-in will end. Other app and browser sessions stay signed in. | ההתחברות הזו לאפליקציה תסתיים. שאר ההתחברויות לאפליקציה ולדפדפן יישארו פעילות. |
| `revokeCurrentBody` | This ends your current app sign-in. You'll need to sign in again to continue. | ההתחברות הנוכחית שלך לאפליקציה תסתיים. כדי להמשיך, צריך להתחבר מחדש. |
| `revoked` | App sign-in ended. | ההתחברות לאפליקציה הסתיימה. |
| `current` | Current app session | ההתחברות הנוכחית לאפליקציה |
| `signedIn` | Signed in | מועד ההתחברות |
| `lastActive` | Last active (sign-in or refresh) | פעילות אחרונה (התחברות או חידוש התחברות) |
| `expires` | Expires | תפוגה |
| `unnamed` | Unnamed device | מכשיר ללא שם |
| `platform.ios` | iOS | iOS |
| `platform.android` | Android | Android |
| `platform.other` | Other | אחר |
| `count_one` | `{{count}} device` | מכשיר אחד |
| `count_two` | — | שני מכשירים |
| `count_other` | `{{count}} devices` | `{{count}} מכשירים` |
| `statusError` | Could not check whether app sign-in is enabled. | לא הצלחנו לבדוק אם ההתחברות לאפליקציה מופעלת. |
| `usersError` | Could not load accounts. | לא הצלחנו לטעון את החשבונות. |
| `listError` | Could not load app devices. | לא הצלחנו לטעון את המכשירים המחוברים לאפליקציה. |
| `revokeError` | Could not end the app sign-in. | לא הצלחנו לסיים את ההתחברות לאפליקציה. |
| `missing` | This app sign-in no longer exists. | ההתחברות הזו לאפליקציה כבר לא קיימת. |
| `users.resetPasswordBody` | For `{{username}}`. The new password applies the next time they sign in. Browser sessions stay signed in, but app sign-ins end. | עבור `{{username}}`. הסיסמה החדשה תחול בהתחברות הבאה. ההתחברויות בדפדפן יישארו פעילות, אבל ההתחברויות באפליקציה יסתיימו. |

Define the count with `pl('count', ...)` in each locale (check how pl() is used) and look it up with `t('users.devices.count', { count })`.

## Tests

New tests/test_admin_devices.py using app_harness, the Part A fake-clock pattern for both modules, and OIDC cookie seeding without an external IdP. Cover:
1. Exact GET fields and types, `private, no-store`, no token or `jti`, newest sign-in first. Rotate the older family: appears once, keeps its position and sign-in time, gets new activity and expiry. At the exact expiry boundary omit expired rows, and logged-out and revoked rows.
2. DELETE returns empty `204`, then the family's access and refresh requests return `401`, including a spent refresh token still inside grace. Another family keeps working. A second DELETE returns `204` without changing the revocation timestamp or logging twice.
3. Unknown user GET returns the exact `404` body. Unknown family, unknown owner, malformed ID and another user's family get indistinguishable DELETE `404`s. The other user's family stays live.
4. Both methods return `401` anonymously and `403` for non-admin cookies and Bearer tokens. A Bearer admin sees `current: true` for its own family only, gets `204` on self-revoke, then `401` next request. A valid cookie plus that Bearer reports `current: false`.
5. A recreated username cannot list or revoke a predecessor's family: seed a still-live orphan row deliberately.
6. OIDC: a seeded family lists with `label: null` and `platform: 'other'`, can be revoked, then rejects access and refresh; a username containing `/` works. Mobile auth off: GET returns an empty list for a known user even with stored rows, and `404` for unknown.

Add src/lib/devices.test.ts for seconds-to-date conversion and both locale selections without hard-coding the machine timezone.

```bash
python -m pytest -q tests/test_admin_devices.py
python -m pytest -q tests
cd ui/frontend && npm ci && npm test && npx tsc -p tsconfig.test.json && npm run lint && npm run build
```

Size: ~450–550 changed lines. One implementer.

## Changes from the plan

- **Size.** The change is about 820 lines without this plan file: about 490 of code, copy and docs, and 336 of tests. That is over both the plan's estimate and the ~600-line PR guideline. Every test case the plan listed is kept; splitting it would mean shipping the endpoints without their authorization and revocation tests.
- **Status error placement.** The localized `statusError` is a line of text where the card would go, not a toast, so it stays visible while the page is open.
- **404 on revoke** invalidates the whole `['users']` prefix, not only that user's device list. The device keys are `['users', username, 'devices']`, so this refreshes the account list as well, in case the account itself was deleted.
- **Reset copy.** `users.resetPasswordBody` interpolates the bare username. The backticks in the plan's table were formatting, not part of the string.
- **Reset mutation** now receives the username as its variable, so the toast and the device-list invalidation don't depend on the dialog's `user` prop after it closes.
- **Tests.** The "mobile auth off" case runs at the end of the OIDC script by clearing `JWT_SECRET_KEY` in the process (`mobile_auth_enabled()` reads it on each call), rather than in a third forked interpreter. It also checks that DELETE still returns `204` with mobile auth off.

### After review

- Revoke log formats the account and actor with `%r`, so an identity-provider
  username with a newline cannot forge auth-log lines.
- Comment corrected: local usernames may contain `/` too; noted the limits
  (a leading `/` cannot be matched; proxies that refuse `%2F`). Rejecting `/`
  in `_validate_username` is left for a separate PR.
- Tests: an expired-but-unpruned family still revokes (204) and a pruned one is
  404; malformed family ids are refused before any query.
- The confirm dialog keeps the last target while it animates closed; usernames
  and device labels render with `dir="auto"` for RTL.
- Size: the "can't split" reasoning above was wrong. A clean split is server +
  its tests (~480 lines) then web card (~350 lines); left to the owner.
