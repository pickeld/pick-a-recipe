# Pick-a-Recipe for Android: Privacy Policy

<!-- **Owner:** fill every <...> placeholder, then host this page (GitHub Pages or a
link from the README) and put its URL in Play Console. Based on the code at
commit 00a0004; re-check it when the app gains features. -->

Effective date: <effective date>

This policy covers the Pick-a-Recipe Android app (package
`com.pickel.pickarecipe`), published by <developer name>.

## The short version

- The app connects only to the Pick-a-Recipe server whose address you enter.
  That server is run by you or by someone you trust (your server admin). It
  holds your data, and its admin controls it.
- The app's developer runs no server that receives your data. We do not see
  your account, your recipes or what you do in the app.
- No ads, no tracking, no analytics, no crash reporting. The app contains no
  third-party analytics, advertising or crash-reporting code.

## What the app keeps on your device

- **The server address** you enter. Android may include it in your device
  backup and in a transfer to a new phone. Nothing else is backed up.
- **Your sign-in.** After you sign in, the server gives the app tokens that
  keep you signed in. The app stores them encrypted, with a key held by the
  Android Keystore on this device. They are never backed up or moved to
  another device. While a browser sign-in is in progress, the app keeps a
  short-lived encrypted record of it in the same way.
- **Web content** from your server (pages, cookies, cached files), kept by
  Android's WebView as in a browser.

Signing out removes the tokens. Uninstalling the app, or clearing its storage
in Android settings, removes everything above.

## What the app sends to your server

The app sends data only to the server you entered:

- **At sign-in:** the username and password you type, or, if your server uses
  single sign-on, the result of that sign-in from your browser. The app also
  sends a device label (the phone's manufacturer and model, for example
  "Google Pixel 9") and the platform name "android", so you and your admin can
  see and sign out your devices.
- **With every request:** the app's name, build number and platform, added to
  the user agent.
- **When you use the app:** what you enter or upload, such as links to videos
  and recipe pages, recipes, photos, ratings, favorites, private notes, your
  cook log, meal plans, shopping lists, pantry items and Sous Chef questions.

## What your server does with it

This describes the Pick-a-Recipe server software. Your admin may run a
modified copy or change its settings; ask them how they run it.

- **Accounts:** username, a password hash, and an admin flag. With single
  sign-on, also the email address, name, picture URL and ID that the sign-on
  provider passes on.
- **Recipes:** the recipe library, meal plans, shopping lists and pantry are
  shared with every user on the same server. Your extraction history,
  favorites, ratings, private notes and cook log are kept per user.
- **Signed-in devices:** one record per app sign-in, with the device label,
  platform and times. Tokens are not stored in a form that can be reused.
- **Share links and calendar feeds:** when you create one, anyone with the link
  can see that recipe (read only) or your meal plan feed. The server keeps
  only a hash of the link's token. Regenerating a link turns the old one off.

To do its work, the server contacts other services. Your admin chooses which:

- **The sites you link to.** To import a recipe, the server downloads the
  video or page at the link you submit.
- **AI providers.** The server sends page text, video transcripts, video
  frames or whole videos, and Sous Chef questions with matching recipes, to
  the AI provider your admin set up (for example OpenAI, Google Gemini,
  Anthropic, OpenRouter, or a model on the admin's own machine). If your admin
  turns it on, audio is sent there for transcription instead of being
  transcribed on the server.
- **Open Food Facts.** If nutrition lookup is on, ingredient names (not your
  account) are sent to Open Food Facts to estimate nutrition.
- **Mealie or Tandoor.** If your admin connects one, recipes you export are
  sent to it.
- **A single sign-on provider**, if your server uses one.

Each of these services handles data under its own privacy policy.

## Notifications (to be confirmed)

<!-- TO CONFIRM when P2-8 (push relay) and P2-9 ship. The relay does not exist
yet; rewrite this section to match what ships, or remove it. -->

If notifications are enabled, your server tells you when a recipe is ready.
To reach your phone, a notification passes through a relay run by the
developer and through Google's push service (Firebase Cloud Messaging). The
content is encrypted by your server before it leaves, so the relay and Google
see only an encrypted message, a device push token, and the time it was sent.
The relay keeps nothing beyond what it needs to deliver the message.

## Security

The app stores sign-in tokens encrypted on the device. Use an `https://`
server address when you can. The app also accepts plain `http://` addresses,
for servers on a home network; on such a connection, data travels
unencrypted and anyone on the same network may be able to read it. The app
trusts certificate authorities that you or your device admin installed, so
servers signed by your own authority work.

## Deleting your data

- **On the device:** sign out, clear the app's storage, or uninstall it.
- **On the server:** sign in and use **Delete my account** in Settings, in
  the app or in a browser. Confirm with your password, or with single
  sign-on, by typing your username. Your server admin can also delete your
  account. Deleting removes, at once, your account, queued jobs, extraction
  history, favorites, ratings, private notes, cook log, share links, calendar
  feed, notification subscriptions and signed-in device records. Recipes
  already saved to the shared library, and shared meal plans and collections,
  stay, since other users may rely on them; they no longer name you. Ask the
  admin to remove them too. With single sign-on, your account at the sign-on
  provider is separate and is not deleted. See
  [Delete your Pick-a-Recipe account](https://recipes.pickel.me/account-deletion).
  If you run the server yourself, you control all of this directly.

The developer holds none of your data, so there is nothing for us to delete.
If you cannot reach your admin, contact us and we will explain your options.

## Children

The app is not directed at children under 13 and we do not knowingly collect
data from them. The app's developer receives no data from anyone, including
children. The data the app sends to your server is described above.

## Changes

We will post any change to this policy on this page and update the effective
date. Significant changes will also be noted in the app's release notes.

## Contact

<developer name>, <support email>
