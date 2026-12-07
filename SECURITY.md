# Security policy

Pick-a-Recipe holds API keys and account passwords, so security reports are
taken seriously and handled before anything else.

## Reporting a vulnerability

Please **do not open a public issue**. Report it privately through GitHub:
open the repository's **Security** tab and choose
[**Report a vulnerability**](https://github.com/pickeld/pick-a-recipe/security/advisories/new).

Include what you found, how to reproduce it, and which version you ran (the
image tag or commit). You should hear back within a week. Once a fix ships,
the advisory is published with credit to you, unless you'd rather stay
anonymous.

## Supported versions

Releases are cut from `main`, often several a day. Fixes land on `main` and
ship in the next release, so the latest release (and the `:latest` Docker
image) is the supported one. Please check that a problem still happens there
before reporting it.

## Scope

In scope: the server (`ui/`, the modules at the repository root, `kitchen/`),
the web app, the Android and iOS apps, the push relay, and the published
Docker image.

Out of scope: problems in upstream projects such as yt-dlp or Whisper (report
those upstream), and anything that needs an admin account to begin with,
since admins already control the instance's configuration and keys.
