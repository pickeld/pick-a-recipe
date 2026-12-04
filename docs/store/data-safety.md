# Google Play Data safety form

Play Console > Policy > App content > Data safety. Draft answers for the
Kotlin Android app (`mobile/android`), first written at commit 00a0004 and
rechecked against its storage, permissions and libraries at e09b9fbb, with the
reasoning, so the owner can decide.
Where Google's rules leave room, each answer gives a **recommended**
(conservative) choice and the **alternative**.

## Google's rules that decide the answers

All from [Provide information for Google Play's Data safety section](https://support.google.com/googleplay/android-developer/answer/10787469), read 2026-12-03:

- **Collected** means "transmitting data from your app off a user's device".
  It counts whoever receives it, you or a third party. Data processed only on
  the device is not collected.
- **Shared** means transferring collected data to a third party. Not sharing:
  transfers to a service provider acting for you, transfers for legal reasons,
  anonymous data, and transfers the user starts or reasonably expects
  ("user-initiated actions").
- **Ephemeral processing** (in memory only, not kept beyond the request) must
  still be declared, but can be marked ephemeral.
- **Encrypted in transit** may be declared only if it holds for all user data
  the app sends.
- **Deletion:** say whether users can request deletion. A web link is required
  when the account deletion policy applies ([answer/13327111](https://support.google.com/googleplay/android-developer/answer/13327111)).
- A **privacy policy** is required even if nothing is collected.
- The form is per package and must cover every version live on Play.

The page does not mention self-hosted or user-chosen servers. Data the app
sends to the user's own server still leaves the device, so by the definition
above it is **collected**, even though the developer never receives it. The
nearest exception Google gives (a user uploading to their own Drive or
Dropbox account, which the app never accesses) does not fit: the app reads
and shows that data. **Recommended: declare it as collected.**
Alternative: declare nothing collected, arguing the developer collects
nothing. That contradicts the literal definition and risks a rejection or a
policy strike; not advised.

## Section 1: Data collection and security

| Question | Recommended | Reasoning |
|---|---|---|
| Does your app collect or share any of the required user data types? | **Yes** | Sign-in, recipes and uploads go to the user's server. |
| Is all of the user data collected by your app encrypted in transit? | **No** | See below. |
| Do you provide a way for users to request that their data is deleted? | **Yes**, with the delete account URL https://recipes.pickel.me/account-deletion | Users delete their own account in Settings (in the app and on the web), in both local and single sign-on mode, and admins can delete any account. The page explains both. The server serves it itself, so there is nothing to host ([account-deletion.md](account-deletion.md)). |

**Encryption in transit.** The app allows plain `http://` servers (see
`mobile/android/README.md`, "Network trust"; signed off 2026-12-02), and
the user, not the developer, picks the server. So "all user data is
encrypted" cannot be promised. **Recommended: No.** The privacy policy
explains why and tells users to prefer `https://`.
Alternative: **Yes**, only if the app refuses `http://` for every server
except private-network addresses and the owner accepts that Android cannot
enforce such a split in `network_security_config.xml`, which would need code
in the app. **Owner:** decide; until then answer No.

## Section 2: Data types

Purposes are from Google's list; every type below is "App functionality",
some also "Account management". None is used for analytics, advertising,
personalization by the developer, or developer communications.

| Google data type | Collected? | Shared? | Required or optional | Ephemeral? | What it is here |
|---|---|---|---|---|---|
| Personal info > User IDs | Yes | No | Required | No | The username sent at sign-in; the server keeps it with the account. Purposes: App functionality, Account management. |
| Personal info > Name, Email address | **No** (recommended) | No | n/a | n/a | The app never sends them. With single sign-on the server gets them from the sign-on provider, not from the app. Alternative: declare both as optional if the owner wants to cover SSO servers. |
| Personal info > Other info | **Yes** (recommended) | No | Required | No | The password typed at sign-in. Google's list has no password type; declaring it here is the cautious reading. Alternative: leave it out, since it only authenticates and the server keeps a hash. |
| Photos and videos > Photos | Yes | No | Optional | No | Recipe photos the user uploads through the WebView file picker (`nav/feel/FileChooser.kt`, P1-4 e1), and screenshots or photos shared to the app to import. |
| Photos and videos > Videos | Yes | No | Optional | No | A cooking video the user shares to the app, or picks on the web Extract page, to import a recipe from it (`share/VideoUploadService.kt`, #300–#303, #321). The server keeps it on disk only while the import job runs, then deletes it (`ui/video_upload.py`). Not ephemeral: Google's "ephemeral" means processed in memory only, and the file is stored for the job's life. |
| App activity > Other user-generated content | Yes | No | Optional | No | Recipes, notes, ratings, favorites, cook log, meal plans, shopping lists, pantry, Sous Chef questions. |
| App activity > In-app search history | Yes | No | Optional | **Yes** (recommended, to confirm) | Library searches go to the server, which answers and does not store the query. Owner or a reviewer should confirm no search is logged. |
| App activity > Other actions | Yes | No | Optional | No | Links to videos and recipe pages the user submits to import. The server keeps them in the job and history. Alternative: Web browsing > Web browsing history. Recommended against: these are links the user chose to import, not a record of sites visited. |
| Device or other IDs | **Yes** (recommended) | No | Required | No | The server keeps a record per app sign-in (device label, platform, sign-in ID). Once push ships (P2-8/P2-9), the FCM push token too. Alternative: No until push ships, treating the device model as not an identifier. |
| App info and performance | No | No | n/a | n/a | No crash, diagnostics or performance data. The user agent carries the build number and platform only. |
| Location, Financial, Health, Messages, Audio, Files, Calendar, Contacts | No | No | n/a | n/a | Not accessed. The permissions are network access and state, and for kitchen timers notifications, exact alarms, boot completed, a foreground service and a wake lock, and for shared video uploads a data sync foreground service; none reads personal data beyond the file the user shared. |

Notes:

- **Shared: No** throughout. The app sends data straight to the server the
  user entered, which is a transfer the user starts and expects. What that
  server then sends on (to the AI provider, Open Food Facts, Mealie or
  Tandoor) is done by the server under its admin's choice, not by the app.
  Alternative: declare "Other user-generated content" and "Photos" as
  shared for App functionality, to cover the AI provider step. Recommended
  against: the developer does not control or choose that transfer, and the
  privacy policy already describes it.
- **No SDKs collect data.** `mobile/android/gradle/libs.versions.toml`
  has AndroidX, Material components, Kotlin libraries and OkHttp only: no
  analytics, ads, crash reporting or Firebase. **Check again** when P2-9 adds
  push: an FCM library may send its own data (the FCM token, at least), and
  the form must then list it.
- **Android backup** of the server address goes to the user's own Google
  backup. The app does not send it anywhere; not declared.
- **On-device storage** is not collection. The session and a browser sign-in
  in progress are files under `files/datastore/`, each encrypted with its own
  AndroidKeyStore key (`pickarecipe.session.v1`,
  `pickarecipe.pending-sign-in.v1`). The server address is a DataStore file
  (`server.preferences_pb`), the only thing backed up. SharedPreferences hold
  app state only: appearance, the sign-out note, the exact-alarm prompt, the
  WebView profile ledger and the one-time Flutter import ledger. The offline
  shopping list is kept in `files/offline/shopping.json` until it syncs to
  the server, where it is already declared. Also kept on the device, none of
  it personal: running kitchen timers (`kitchen-timers.json`, not backed up),
  the cached path configuration, and camera photos taken for an upload, in
  the cache until sent.
- **Upgrade from the Flutter app.** On first launch the Kotlin app reads the
  server address the Flutter app saved, keeps it, and deletes what the
  Flutter app kept in its secure storage, tokens included. All of this stays
  on the device.

## When to revisit

- P1-3 (WebView, file picker, share target): photos and any share-to-import intent.
- Shared video upload (#321): Videos above; its `dataSync` foreground service is declared in [foreground-service.md](foreground-service.md).
- P2-8/P2-9 (push): Device or other IDs, and the FCM library's own data.
- Any new SDK, permission or server endpoint the app calls.
- The privacy policy changes.

**Owner:** fill the form in Play Console from this file and keep the two in step.
