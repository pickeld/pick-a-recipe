# Contributing to Pick-a-Recipe

Thanks for helping out! Bug fixes, new importers, translations, docs and ideas
are all welcome.

## Before you start

- **Bugs**: open an issue with the [bug report form](https://github.com/pickeld/pick-a-recipe/issues/new?template=bug_report.yml).
  It asks for the app version, your OS and the container log, since a bug can
  rarely be fixed without them. Set `LOG_LEVEL=debug`, restart, reproduce, then
  paste `docker logs pick-a-recipe --since 30m`.
- **Features**: open a [feature request](https://github.com/pickeld/pick-a-recipe/issues/new?template=feature_request.yml)
  before a large change, so we can agree on the approach first.
- **Security problems**: report them privately, as [SECURITY.md](SECURITY.md) describes.

## Development setup

Server (Python 3.11+ and FFmpeg):

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements-dev.txt
PYTHONPATH="$PWD" python ui/app.py        # http://localhost:5006
```

Web app (Node, with hot reload against the server above): see
"Frontend development" in [ui/README.md](ui/README.md).

Mobile apps: [mobile/android/README.md](mobile/android/README.md) and
[mobile/ios/README.md](mobile/ios/README.md).

## Checks

Run these before you push; CI runs the same ones.

```bash
python -m pytest tests/ -q                                       # server
cd ui/frontend && npm ci && npm run build && npm run lint && npm test   # web
```

## Project rules

[AGENTS.md](AGENTS.md) holds the rules every change follows, whether a person
or a coding agent wrote it. The ones you'll meet most often:

- **English and Hebrew.** Every new user-visible string ships in both. Add the
  key to `ui/frontend/src/locales/en.ts` and `he.ts`, and check the page in
  right-to-left layout.
- **Both apps.** A web or server change must work in the Android and iOS apps
  too. Adding a route to `ui/frontend/src/App.tsx` means adding a rule to
  `contracts/parity.yaml`; the tests tell you if you missed it.
- **Small pull requests.** About 600 changed lines or fewer, generated code
  excluded. Split bigger work into a series.
- **Commit messages** use conventional prefixes (`feat:`, `fix:`, `docs:`,
  `test:`, `chore:` …), with an optional scope such as `fix(web):`. The prefix
  decides the release notes; see [release.yml](.github/workflows/release.yml).

## Pull requests

Fill in the [PR template](.github/pull_request_template.md): what changed and
why, and what it means for the mobile apps. A maintainer reviews and merges.
By contributing you agree that your work is released under the
[MIT License](LICENSE).
