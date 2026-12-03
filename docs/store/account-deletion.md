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
- Only an admin can delete an account, and only with `AUTH_MODE=local`:
  `DELETE /api/users/<username>` (`ui/app.py`, `api_delete_user`) refuses
  "You cannot delete your own account." and refuses to delete the last admin.
  Under `AUTH_MODE=oidc` the API refuses every user change (`_LOCAL_ONLY`),
  so an SSO account cannot be deleted at all today, even by an admin.
- Deletion (`delete_user` in `ui/database.py`) removes the account, its jobs,
  pending uploads, extraction history and push subscriptions. It revokes the
  account's app sign-ins; the revoked records (username, device label,
  platform, times) stay in `mobile_refresh_tokens` until they expire and are
  pruned.
  Recipes saved to the shared library stay, because the library belongs to
  every user on the server. Per-user library rows (favorites, ratings, notes,
  cook log, share links, calendar feed token) are keyed by username and are
  **not** removed today: nothing in `kitchen/` hooks into `delete_user`.

## Does it apply?

**Recommended answer: yes, treat the app as in scope.** The app sends users to
`/setup` in the browser and creates SSO accounts on first app sign-in; both
match the policy's wording. The "permanently private" exemption is for apps
not offered to the public; a Play listing anyone can install does not fit.

The developer holds no account data, so the developer cannot delete anything
itself. The web resource therefore has to explain that deletion is done by
the server's admin, and how to ask.

## The gap

1. No user can delete their own account, in the app or on the web.
2. There is no public page explaining how to request deletion.
3. Deleting an account leaves the user's per-user library data behind
   (favorites, ratings, private notes, cook log, share links, calendar feed
   token), and keeps the revoked app sign-in records until they expire.
4. On OIDC servers no account can be deleted, even by an admin.

## Recommended follow-up (one card, no code in this PR)

**Card: "Delete my account" (Play account deletion)**

- Server: `DELETE /api/me` that deletes the signed-in account through the same
  `delete_user` path, after the current password (local accounts) or a fresh
  sign-in (SSO). Refuse for the last admin, with a message saying to make
  another admin first. Also remove the user's per-user `kitchen/` rows and
  revoke their share links and calendar feed token. Make `delete_user` delete
  the user's `mobile_refresh_tokens` rows instead of only revoking them.
- OIDC: `DELETE /api/me` and admin deletion must also work with
  `AUTH_MODE=oidc`. They delete the local record and its data; the identity
  provider's account stays.
- Web: a "Delete my account" button in the account part of Settings, with a confirm
  dialog stating what is deleted and that shared library recipes stay. Shown
  in the app's WebView as well, so it is the in-app path. English and Hebrew
  strings.
- SSO: say that the sign-on provider's account is separate and not deleted.
- Public page: a static page (next to the privacy policy) titled
  "Delete your Pick-a-Recipe account". It says: the developer holds no
  account data; your account lives on your server; sign in and use "Delete my account" in Settings, or ask your server
  admin; admins delete accounts in the users part of Settings; what is deleted and what stays. Link it from
  the app's About screen and the privacy policy.
- Contracts and tests: no new web route if the button lives in `/settings`;
  otherwise add a `parity.yaml` rule. Android needs no native change.

**Owner:** host the public page and put its URL in the Data safety form
("Delete account URL") once the card ships.
