# Account deletion on Google Play

## What Play requires

From [Understanding Google Play's app account deletion requirements](https://support.google.com/googleplay/android-developer/answer/13327111), read 2026-12-03:

- It applies "if your app allows users to create an account from within your
  app". An app that "directs the user to an app account creation flow outside
  of the app" is in scope too.
- The app must give "an in-app path to delete their app accounts and associated
  data", or a link in the app to the web resource below.
- There must be "a web link resource where users can request app account
  deletion and associated data deletion", usable without reinstalling the app,
  naming the app or developer as shown on Play. The link goes in the Data
  safety form.
- Deleting the account deletes its associated data. Data kept for security,
  fraud prevention or legal reasons must be disclosed.
- Exempt: "Permanently private and enterprise device management apps", and
  accounts "created and operated offline".

## How accounts work here

- The app does not create accounts by itself. Accounts come from three places:
  1. **First-run setup.** On a server with no accounts, `/setup` creates the
     first admin. `contracts/parity.yaml` presents `/setup` as `external`, so
     the app opens it in the system browser.
  2. **The admin.** An admin creates accounts in Settings, which the app shows
     in its WebView (`/settings`, `presentation: push`). This works only with
     local accounts; with `AUTH_MODE=oidc` the identity provider owns accounts.
  3. **Single sign-on.** With `AUTH_MODE=oidc`, the server creates an account
     the first time someone signs in through the provider, including from the
     app (`upsert_oidc_user` in `ui/app.py`).
- **Self-service.** Every signed-in user can delete their own account in
  Settings ("Delete my account"), which the app shows in its WebView, so it is
  the in-app path. It calls `DELETE /api/me` (`ui/app.py`,
  `api_delete_own_account`), by cookie session or by the app's Bearer token.
  - A local account confirms with its current password. Wrong passwords are
    throttled like sign-in (`ui/login_throttle.py`).
  - A single sign-on account confirms by typing its username exactly: the
    server cannot re-check the identity provider's password.
  - The last admin cannot delete their account. The message says to make
    another account an admin first.
- **Admin.** An admin can delete any other account with
  `DELETE /api/users/<username>`, in both `AUTH_MODE=local` and
  `AUTH_MODE=oidc`. It refuses the admin's own account (it points to "Delete
  my account") and the last admin. With local accounts the accounts list in
  Settings has the button; under `AUTH_MODE=oidc` Settings has no accounts
  list yet, so an admin uses the API.
- **What is deleted** (`delete_user` in `ui/database.py`), in one database
  transaction:
  - the account row;
  - its queued and finished jobs, pending uploads and extraction history;
  - its app sign-ins: the refresh-token records (deleted, not just revoked)
    and any unspent one-time sign-in or WebView-session codes;
  - its push notification subscriptions;
  - its per-user library data: favorites, ratings, private notes, cook log,
    the share links it created and its calendar feed token. Those public links
    stop working at once.
- **What stays:** recipes saved to the shared library, collections and meal
  plan entries, because the library belongs to every user on the server. The
  ones the account created are kept with no author. Older history entries
  that were never traced to an account stay too, as before.
- **Sessions end at once.** Every request re-reads the account, so a browser
  session, a WebView session handed off from the app, an access token and a
  refresh token of the deleted account stop working on their next use. A
  browser cookie is also bound to the account's row id, so it does not come
  back to life if a new account later takes the same name. Live Socket.IO
  connections of the account are closed.
- **If it fails part-way** (disk full, database locked), the transaction rolls
  back and nothing is deleted; the user sees an error and can try again. The
  kitchen tables live in the same SQLite file as the accounts, so there is no
  second database to get out of step.
- **Single sign-on.** Deleting removes this server's account and data. The
  account at the identity provider is separate and is not touched; the
  Settings dialog says so. Signing in again through the provider creates a
  fresh, empty account here (`upsert_oidc_user`). That is expected. To keep
  someone out for good, remove them in the provider or from its group.

## Does it apply?

**Recommended answer: yes, treat the app as in scope.** The app sends users to
`/setup` in the browser and creates SSO accounts on first app sign-in; both
match the policy's wording. The "permanently private" exemption is for apps
not offered to the public; a Play listing anyone can install does not fit.

The developer holds no account data, so the developer cannot delete anything
itself. The public page below therefore tells users to delete the account on
their server, or to ask the server's admin.

## Public page: "Delete your Pick-a-Recipe account"

Every server publishes this page itself, in English and Hebrew, at
`https://<your server>/account-deletion` (`account_deletion` in `ui/app.py`,
text in `ui/account_deletion_page.py`, template
`ui/templates/account_deletion.html`). For the developer's own instance it is
<https://recipes.pickel.me/account-deletion>; that URL goes in the Data safety
form ("Delete account URL") and in the privacy policy.

- It needs no sign-in and works before first-run setup, with no JavaScript.
- The language follows `Accept-Language` (`he` or `iw` gives Hebrew, anything
  else English); the `?lang=en` and `?lang=he` links override it.
- It is static: `Cache-Control: public, max-age=300` with
  `Vary: Accept-Language`, and a Content-Security-Policy that allows no script.
- The apps never link to it, so `contracts/parity.yaml` has no rule for it;
  the parity contract only covers routes in `App.tsx`.

The served English text, which `ui/account_deletion_page.py` keeps in step
with this section:

> # Delete your Pick-a-Recipe account
>
> This page is for Pick-a-Recipe, including the Pick-a-Recipe app for Android.
>
> Your Pick-a-Recipe account lives on the Pick-a-Recipe server you sign in
> to, which you or your server's admin runs. The developer of the app holds no
> account data, so the deletion happens on that server.
>
> **Delete it yourself**
>
> 1. Open the app, or your server's address in a browser, and sign in.
> 2. Open **Settings** and find **Delete my account**.
> 3. Confirm with your password. If you sign in with single sign-on, type your
>    username instead.
>
> If you are your server's only admin, make another account an admin first.
>
> **Or ask your admin.** Your server's admin can delete your account for you.
>
> **What is deleted:** your account, your extraction history and queued
> jobs, your favorites, ratings, private notes and cook log, the share links
> and calendar feed you created, your notification subscriptions and your
> signed-in devices. It happens at once and cannot be undone.
>
> **What stays:** recipes saved to the server's shared library, and shared
> meal plans and collections, because other people on the server use them.
> They no longer show you as their author. Ask your admin if you want them
> removed too.
>
> **Single sign-on:** your account at the sign-on provider (for example your
> company or home identity server) is separate and is not deleted. If you sign
> in again, the server starts a new, empty account.
>
> **On your phone:** uninstall the app, or clear its storage, to remove the
> server address and sign-in it keeps.
>
> Can't reach your admin? The developer of the app has no access to your
> server, so only you or your server's admin can delete an account there.
