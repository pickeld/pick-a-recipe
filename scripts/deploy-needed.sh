#!/usr/bin/env bash
# Decide whether a commit needs a new image, from what changed since the
# commit that was last deployed. Used by deploy.yml and deploy-relay.yml.
#
#   scripts/deploy-needed.sh <app|relay> <last-deployed-sha|""> <target-sha>
#
# Prints "true" (build and deploy) or "false" (nothing in the image changed)
# on stdout, and the reason on stderr. The base is the last *deployed* commit,
# not the previous one: CI on main cancels superseded runs, so one deploy often
# covers several commits.
#
# When in doubt it says true: no last deployed commit, one git does not know,
# or one that is not an ancestor of the target (a rollback happened).
set -euo pipefail

kind=${1:?usage: deploy-needed.sh <app|relay> <last-sha> <target-sha>}
last=${2-}
target=${3:?usage: deploy-needed.sh <app|relay> <last-sha> <target-sha>}

answer() { echo "$2" >&2; echo "$1"; exit 0; }

# Changes that never reach the app image.
app_skips() {
  case $1 in
    mobile/*|docs/*|*.md|contracts/fixtures/*|push-relay/*) return 0 ;;
    .github/workflows/release-*.yml|.github/workflows/maestro.yml) return 0 ;;
  esac
  return 1
}

# Changes that do reach the relay image or its deployment.
relay_needs() {
  case $1 in
    push-relay/*|portainer/push-relay-stack.yml|scripts/portainer-deploy.sh) return 0 ;;
    .github/workflows/deploy-relay.yml) return 0 ;;
  esac
  return 1
}

case $kind in app|relay) ;; *) echo "unknown kind '$kind'" >&2; exit 2 ;; esac

[[ -n $last ]] || answer true "no record of a deployed commit; building"
git cat-file -e "$last^{commit}" 2>/dev/null || answer true "last deployed commit $last is unknown here; building"
[[ $last != "$target" ]] || answer false "$target is already deployed"
git merge-base --is-ancestor "$last" "$target" || answer true "last deployed commit $last is not an ancestor of $target; building"

changed=$(git diff --name-only "$last" "$target")
[[ -n $changed ]] || answer false "no file changed since $last"

while IFS= read -r path; do
  if [[ $kind == app ]]; then
    app_skips "$path" || answer true "$path changed since $last"
  else
    relay_needs "$path" && answer true "$path changed since $last"
  fi
done <<<"$changed"

if [[ $kind == app ]]; then
  answer false "only files outside the app image changed since $last"
fi
answer false "nothing the relay uses changed since $last"
