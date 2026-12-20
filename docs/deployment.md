# Deployment

[← Back to README](../README.md)

## Docker Hub Image

The official image is available on Docker Hub: [`pickeld/pick-a-recipe`](https://hub.docker.com/r/pickeld/pick-a-recipe)

```bash
# Pull the latest image
docker pull pickeld/pick-a-recipe:latest

# Or pin an exact build by its full commit SHA
docker pull pickeld/pick-a-recipe:<commit-sha>
```

Those are the only tags: `:latest` and one per published commit; release
versions (`vYY.MM.DD`) are not image tags. Published for `linux/amd64` and `linux/arm64`, so the same tag works on
Intel/AMD machines, a Raspberry Pi 4 or 5 running a 64-bit OS, Apple Silicon
and ARM cloud servers. 32-bit ARM (`linux/arm/v7`, e.g. 32-bit Raspberry Pi OS)
is not supported: faster-whisper's CTranslate2 backend and deno ship no builds
for it.

## Building and Publishing to Docker Hub

CI publishes the multi-arch image (`linux/amd64`, `linux/arm64`) after CI
passes on a push to main — see [`deploy.yml`](../.github/workflows/deploy.yml) —
and will not move `:latest` unless both architectures built. Commits that
cannot change the image (docs, the mobile apps, release workflows; see
`scripts/deploy-needed.sh`) are skipped, so not every commit gets a SHA tag. A
manual run of the workflow always builds, and can redeploy an older main
commit as a rollback. To push one by hand:

```bash
docker logout && docker login -u pickeld   # or pickeld@gmail.com
./build-and-push.sh latest
```

Published as [`pickeld/pick-a-recipe`](https://hub.docker.com/r/pickeld/pick-a-recipe) on Docker Hub.

### yt-dlp updates

`yt-dlp` is pinned in `requirements.txt`, so every image is built and tested
with a known version. Dependabot (`.github/dependabot.yml`) checks PyPI daily
at 06:17 UTC and opens a PR for a newer stable version. It does not push to
`main` or merge its own PRs. Wait for CI (including both Docker image checks)
and Mobile impact, then merge the `fix:` PR. A green CI run on `main` starts
the normal release and deploy.

- **Check for a bump now**: in GitHub, go to Insights → Dependency graph →
  Dependabot and open the pip update jobs. If you already have an update PR,
  use its checks to diagnose CI failures rather than deleting the branch.

The container still upgrades `yt-dlp` when it starts (see the `Dockerfile`
`CMD`), so it can run a newer version than the pin between image updates.

## Session key storage

Leave `FLASK_SECRET_KEY` unset or blank to have Pick-a-Recipe generate a key in
`DATA_DIR/.flask_secret_key`. Keep that directory across upgrades (the Docker
examples mount it at `/app/data`) and protect its backups. The file must be
owned by the app's user, have mode `0600` or `0400`, and not be a symlink. With
no explicit override, startup stops if the file is unsafe or invalid, or if a
new key cannot be saved. Fix the ownership or permissions, or restore the key
from a trusted backup.

A private, explicitly configured `FLASK_SECRET_KEY` still takes precedence.
Old example values are ignored. If no key has been saved in `DATA_DIR` yet,
the app reuses a valid owner-only key from `ui/.flask_secret_key` when that file
is still available. If the old key can't be kept, browser and native WebView
sessions may need a one-time sign-in. The separate native `JWT_SECRET_KEY` is
unchanged.

## Maintainers: production on srv2 (Portainer)

Production on srv2 is managed by **Portainer**. The deployment and migration
scripts need `python3` on the host. Add credentials to `portainer/stack.env.local`,
then deploy:

```bash
cd /opt/pick-a-recipe
cp portainer/stack.env portainer/stack.env.local
# Edit stack.env.local: PORTAINER_URL and PORTAINER_API_KEY
# FLASK_SECRET_KEY is optional; keep an existing private value if already set.
# (PORTAINER_USER / PORTAINER_PASSWORD still work as a fallback)

./scripts/portainer-migrate.sh
```

Or deploy/update directly:

```bash
./scripts/portainer-deploy.sh --pull --force-recreate
```

> **Important:** Do not use `docker compose up` directly — Portainer will show *"created outside of Portainer"* and limit control. Always deploy via the scripts above or the Portainer UI.

> **Note:** Existing srv2 installs may still use the legacy Docker volume `social_recipe_social-recipes` for data; the stack preserves it automatically.

## Building from Source

If you prefer to build the image yourself:

```bash
git clone https://github.com/pickeld/pick-a-recipe.git
cd pick-a-recipe
docker build -t pick-a-recipe .
docker run -p 5006:5006 -v pick-a-recipe-data:/app/data pick-a-recipe
```
