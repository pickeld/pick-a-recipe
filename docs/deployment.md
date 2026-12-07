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
with a known version. Don't bump it by hand:
`.github/workflows/yt-dlp-update.yml` checks PyPI once a day, and when a new
stable `yt-dlp` is out it commits `fix: update yt-dlp to X` on a
`bot/yt-dlp-X` branch, runs CI and the Mobile impact check there, pushes that commit to main once CI
passes, and then dispatches a release and a deploy. Nightly builds are ignored.

- **Run it by hand** from Actions → *Update yt-dlp* → *Run workflow*. `dry_run`
  is on by default and only reports what it would do; untick it for a real run.
- **A failed bump**: CI's failed jobs are re-run once to rule out a flake. If
  they fail again, the `bot/yt-dlp-X` branch stays behind with a link to the CI
  run in the run summary. Later runs skip that version while the branch exists
  but still try any newer `yt-dlp`; delete the branch to let X try again.

The container still upgrades `yt-dlp` when it starts (see the `Dockerfile`
`CMD`), so it can run a newer version than the pin between image updates.

## Maintainers: production on srv2 (Portainer)

Production on srv2 is managed by **Portainer**. Add credentials to `portainer/stack.env.local`, then deploy:

```bash
cd /opt/pick-a-recipe
cp portainer/stack.env portainer/stack.env.local
# Edit stack.env.local: FLASK_SECRET_KEY, PORTAINER_URL and PORTAINER_API_KEY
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
docker run -p 5006:5006 -e FLASK_SECRET_KEY="your-secret" pick-a-recipe
```
