# Authentication

[← Back to README](../README.md)

Sign-in is always required. Settings holds your LLM, Mealie and Tandoor API
keys, so an instance anyone can reach is an instance that hands those out.

Two modes, selected with `AUTH_MODE`:

| `AUTH_MODE` | Behaviour |
|-------------|-----------|
| `local` (default) | Username and password accounts stored by this app. No identity provider needed. |
| `oidc` | Single sign-on through any OpenID Connect provider — Authentik, Authelia, Keycloak, Pocket ID, Zitadel, Okta … Accounts and groups come from that provider. |

## `local` — accounts stored by this app (default)

Start the app and open it in a browser. With no account yet, every page redirects
to `/setup`, where you choose a username and password:

```bash
docker run -d --name pick-a-recipe -p 5006:5006 \
  -v pick-a-recipe-data:/app/data \
  pickeld/pick-a-recipe:latest
```

The setup page is reachable only while no account has a password, and closes
permanently once one does — so nobody can use it to add a second admin or
reset your password. (Accounts without a password, such as ones left over from
`AUTH_MODE=none` or from an earlier OIDC setup, leave it open; under `oidc` it
never appears.) If your instance is already reachable from the internet
when you first start it, create the account promptly: until you do, whoever
loads that page first gets it. `AUTH_LOCAL_USERNAME` prefills the username
field, nothing more. Usernames are at most 64 characters, with no spaces or
control characters.

Passwords must be 10 to 1024 characters, with no composition rules: length is
what makes a password hard to guess, while forced symbols mostly produce
predictable substitutions. They are stored as Argon2id hashes with a per-account
salt, and rehashed automatically if the cost parameters are ever raised.

Repeated failures are slowed progressively rather than locking the account,
which would let anyone who knows your username lock you out at will: three
free attempts, then a delay that starts at 2 seconds and doubles up to a
minute, counted per address and username and forgotten after 15 minutes (and
on restart). The same throttle guards password changes and account deletion. Wrong
password and no-such-user return the same message and take comparable time, so
the login form cannot be used to discover which accounts exist.

## Accounts and admins

The account created on the setup page is an admin. Admins see the whole settings
page and manage accounts there; everyone else gets a sign-in and a password form.
That split exists because settings holds your API keys, so an ordinary account
should not be able to read them.

Admins can add accounts, grant or revoke admin rights, set a password for someone
who forgot theirs, and delete accounts. There is no self-registration: on a
self-hosted instance, an open sign-up form is a way in for anyone who finds the
URL. Two rules cannot be worked around, because either would leave the instance
with no way back in: you cannot remove your own admin rights, and you cannot
remove the last admin's.

Everyone can delete their own account under **Delete my account** in Settings
(`DELETE /api/me`), after typing their current password; with `oidc`, their
username. The last admin cannot, so the instance always keeps one. Admins delete
other accounts in the accounts list (with `oidc`, which has no list, through
`DELETE /api/users/<username>`); their own goes through **Delete my account**.

Deleting an account removes its queued and in-progress jobs, its pending
uploads, its extraction history, its app sign-ins and push subscriptions, and
its favorites, ratings, notes, cook log, share links and calendar feed token.
Recipes saved to the Library, Mealie or Tandoor are left alone (Library recipes,
collections and meal plan entries it created lose their author), and so are
older history entries that could not be traced to an account. Deleting or
demoting someone takes effect on their next request rather than whenever their
cookie expires, so revoking access is immediate. With `oidc`, the identity
provider's account is not touched, and signing in again creates a fresh, empty
account.

Extraction history (the Done and Failed rows on the Tasks page) is per account:
everyone sees and manages their own, and admins see everyone's. Entries recorded
before this existed, whose owner could not be worked out from their job, are
visible to everyone but only an admin can delete, retry or re-upload them.

Changing your own password requires your current one, so a borrowed session
cannot be used to lock you out of your own account. A password change, yours
or an admin reset, ends app sign-ins (see below) but leaves browser sessions
signed in. A browser session lasts 30 days.

In `oidc` mode the rest of this section does not apply: accounts, passwords and
group membership live in the identity provider, and the settings page says so
instead of offering controls that could not work. Deleting accounts still works,
as above.

## Upgrading from `AUTH_MODE=none`

That mode is gone; authentication can no longer be switched off. An instance
still setting it boots with a warning and is treated as `local`, landing on the
setup page. Ownership of recipes and history is recorded against the username
that mode used, so the setup page offers that name and reuses the account rather
than creating a second one — accept it, pick a password, and your history
carries over. Typing a different name starts with an empty history. Update your
configuration to `AUTH_MODE=local`, or drop the variable entirely.

## `oidc` — single sign-on

Works with any OpenID Connect provider: [Authentik](https://goauthentik.io/),
[Authelia](https://www.authelia.com/), [Keycloak](https://www.keycloak.org/),
[Pocket ID](https://pocket-id.org/), Zitadel, Okta and the rest. Nothing here is
specific to one of them — the app only uses OIDC discovery, the authorization
code flow and standard claims.

Register a confidential OAuth2/OIDC client for the app with the redirect URI
`https://your-host/auth/callback`, then set:

```bash
AUTH_MODE=oidc
OIDC_ISSUER_URL=https://auth.example.com/application/o/pick-a-recipe
OIDC_CLIENT_ID=...
OIDC_CLIENT_SECRET=...
OIDC_PROVIDER_NAME=Authentik   # optional, names the sign-in button
```

`OIDC_ISSUER_URL` is the URL whose `/.well-known/openid-configuration` describes
the provider. Everything else is discovered from there.

Access is gated on group membership: users need `OIDC_USER_GROUP` (default
`pick-a-recipe-users`), and members of `OIDC_ADMIN_GROUP` (default `admins`)
are let in as admins whether or not they are in the user group. **Set `OIDC_USER_GROUP=` (empty) to let every authenticated
user in**, which is what you want from a provider that does not publish groups.

Each sign-in records on the account whether the groups made it an admin, and
every request (browser, app or app WebView) reads the role from that record,
never from the session cookie. The record is trusted for **24 hours**: after
that the account works as a plain user until its next sign-in through the
provider, which re-reads the groups and restores admin rights. An admin who
needs them again opens `/auth/login`, or signs out and in. So removing someone
from `OIDC_ADMIN_GROUP` takes effect at their next sign-in, and within 24 hours
at most. A sign-in the provider's groups refuse drops the role at once. Being
removed from `OIDC_USER_GROUP` does not end sessions that are already open;
delete the account with `DELETE /api/users/<username>` for that, or end its
app sign-ins in the **App devices** card.

Groups are read from the claim named by `OIDC_GROUPS_CLAIM` (default `groups`),
accepting a list of names, a space- or comma-separated string, or a list of
objects with `name`/`path`. Keycloak's leading `/` on path-style groups is
ignored, so configure the plain name. Publishing that claim is provider-specific:
Authentik needs the *authentik read groups* scope mapping on the provider,
Keycloak a group membership mapper, Authelia the `groups` scope.

The username is taken from `preferred_username`, then the part of `email`
before `@`, then `sub`. `OIDC_SCOPES` (default `openid email profile groups`)
sets the scopes requested, and `OIDC_TOKEN_ENDPOINT` / `OIDC_USERINFO_ENDPOINT`
override discovery for a provider that does not publish those endpoints.
Signing out of the app also signs you out at the provider when it offers an
`end_session_endpoint`.

Behind a reverse proxy, set `PUBLIC_URL` (or `OIDC_REDIRECT_URI`) so the OIDC
callback URL matches what you registered with the provider, and set
`SESSION_COOKIE_SECURE=true` when serving over HTTPS. The callback is
`OIDC_REDIRECT_URI`, else `<PUBLIC_URL>/auth/callback`, else derived from the
request. `TRUST_PROXY` (on by default) makes the app honour the proxy's
`X-Forwarded-*` headers; turn it off when nothing sits in front of the app.

*Authelia* (4.39 or later) is a client entry in its `configuration.yml`:

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: pick-a-recipe
        client_name: Pick-a-Recipe
        client_secret: '$pbkdf2-sha512$...'  # authelia crypto hash generate
        authorization_policy: two_factor
        redirect_uris:
          - https://recipes.example.com/auth/callback
        scopes: [openid, email, profile, groups]
        token_endpoint_auth_method: client_secret_basic
```

with `OIDC_ISSUER_URL=https://auth.example.com` (Authelia's own URL) and
`OIDC_PROVIDER_NAME=Authelia`. Authelia serves groups and the username from its
UserInfo endpoint rather than the ID token; the app reads both. Do not also put
the app behind Authelia's forward-auth middleware: the native apps sign in with
bearer tokens, which forward-auth cannot see.

Password sign-in is refused outright in this mode, so an account that happens to
carry a password cannot be used to go around single sign-on.

With `AUTH_MODE=oidc` set but no issuer or client credentials configured, nobody
can sign in and the login page says so. It fails closed on purpose; drop
`AUTH_MODE` to fall back to local accounts.

*Upgrading:* `AUTH_MODE=authentik` and the `AUTHENTIK_*` variables still work —
they map onto `oidc` and the matching `OIDC_*` names, with a note in the log.
Nothing needs changing to keep an existing Authentik setup running.

## Mobile app sign-in

The [mobile apps](mobile.md) authenticate with bearer tokens.
Set a signing key to enable them:

```bash
JWT_SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
```

Keep the value stable across restarts: a new one signs every app out. With
`JWT_SECRET_KEY` unset the whole mobile surface stays disabled: the
`/api/mobile/*` endpoints return 503 and the handshake reports
`mobile_auth: false`.

The app asks for your server's address on first launch — nothing is compiled in,
since everyone runs their own instance — then reads `/api/auth/status` and offers
whichever sign-in that instance has. Under `local` it posts the username and
password to `/api/mobile/auth/login`, which applies the same throttle ladder as
the web form, so neither is a way around the other. Under `oidc` a password
is refused there: group membership governs access, not any password an account
happens to carry.

For single sign-on the app cannot hold the OIDC client secret, so it opens the system
browser and the server completes the code exchange with the provider. The app
sends a PKCE challenge (`code_challenge`, `code_challenge_method=S256`) to
`GET /api/mobile/auth/login-url`, which confirms it with
`code_challenge_method: "S256"` in its reply. After sign-in the browser returns to
exactly `par://auth/callback?code=…&state=…` (the scheme is configurable with
`MOBILE_DEEP_LINK_SCHEMES`). The code is single-use, lasts 60 seconds and is
worthless without the verifier: the app trades it for a token pair at
`POST /api/mobile/auth/token` with `{code, code_verifier, device_label, platform}`.
An app that intercepts the deep link therefore gets nothing it can use. No token
is ever put in a URL. Single sign-on needs an app release that supports PKCE;
older releases are refused with a request to update. Password sign-in is
unaffected.

Access tokens last 15 minutes and refresh tokens 30 days. `POST
/api/mobile/auth/refresh` rotates them: each refresh spends the token it is given
and returns the next pair. The same token presented again within 60 seconds gets
that pair back, so a lost response does not cost the session; presented later, it
ends the session. Every app session ends after 90 days however often it is
refreshed, and sooner on `POST /api/mobile/auth/logout` or when the account is
deleted. Changing your own password signs out your other app devices but keeps
the one making the change; an admin reset signs out all of them. Identity-provider
group changes are not re-checked until the next sign-in, at most 90 days later.
Clients follow the [session contract](mobile.md#session-contract).

Bearer tokens are accepted on the existing API endpoints alongside cookie
sessions; cookies take precedence when both are present. The app's WebView
gets an ordinary cookie session from a one-time code
(`POST /api/mobile/web-session`, then `/auth/app-session`); [AGENTS.md](../AGENTS.md)
("WebView session") has the rules.

## App devices

With `JWT_SECRET_KEY` set, admins get an **App devices** card in Settings, in
both auth modes. It lists each account's app sign-ins (device name, platform,
when it signed in and was last active) and can end one; that device is signed
out on its next request.
