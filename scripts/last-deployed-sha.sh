#!/usr/bin/env bash
# Print the commit the last successful deploy of a workflow recorded, or
# nothing when there is no record (none yet, or every record has expired).
#
#   scripts/last-deployed-sha.sh <workflow file> <artifact name>
#
# The deploy job of deploy.yml and deploy-relay.yml uploads a one-line
# artifact with the commit it deployed. Only runs of that workflow on main,
# from this repository and started by CI or by hand, count, so an artifact
# from a pull request run can never stand in for a deploy.
#
# Needs GH_TOKEN with actions:read and GITHUB_REPOSITORY. Any API error prints
# nothing, and the caller then builds.
set -uo pipefail

workflow=${1:?usage: last-deployed-sha.sh <workflow file> <artifact name>}
name=${2:?usage: last-deployed-sha.sh <workflow file> <artifact name>}
repo=${GITHUB_REPOSITORY:?}
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

runs=$(gh api "repos/$repo/actions/workflows/$workflow/runs?branch=main&status=success&per_page=50" \
  --jq '.workflow_runs[]
        | select(.event == "workflow_run" or .event == "workflow_dispatch")
        | select(.head_repository.id == .repository.id)
        | .id' 2>/dev/null) || exit 0

for run in $runs; do
  id=$(gh api "repos/$repo/actions/runs/$run/artifacts?name=$name" \
    --jq '[.artifacts[] | select(.expired | not)] | first | .id // empty' 2>/dev/null) || exit 0
  [[ -n $id ]] || continue
  gh api "repos/$repo/actions/artifacts/$id/zip" > "$tmp/a.zip" 2>/dev/null || exit 0
  sha=$(unzip -p "$tmp/a.zip" deployed-sha 2>/dev/null | tr -d '[:space:]')
  [[ $sha =~ ^[0-9a-f]{40}$ ]] && echo "$sha"
  exit 0
done
