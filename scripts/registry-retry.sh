#!/usr/bin/env bash
# Run a Docker registry or build command, and run it again when a registry
# refuses it for a rate limit (toomanyrequests / HTTP 429): Docker Hub's pull
# limit, mirror.gcr.io's per-minute quota. Any other failure fails at once.
#
#   scripts/registry-retry.sh docker buildx imagetools create --tag ... ...
#
# Up to REGISTRY_RETRY_ATTEMPTS tries (3), waiting REGISTRY_RETRY_DELAY
# seconds (30) and then three times as long before each new try. stdout is
# passed through untouched, so the output can be piped, e.g. into jq; stderr
# is shown as it comes, so a long build's progress is not held back.
set -uo pipefail

attempts=${REGISTRY_RETRY_ATTEMPTS:-3}
delay=${REGISTRY_RETRY_DELAY:-30}
err=$(mktemp); trap 'rm -f "$err"' EXIT

for ((try = 1; ; try++)); do
  # stderr through tee (shown live, and kept for the check below); stdout
  # around the pipe on fd 3, untouched.
  { "$@" 2>&1 1>&3 | tee "$err" >&2; } 3>&1
  status=${PIPESTATUS[0]}
  ((status == 0)) && exit 0
  if ((try >= attempts)) ||
     ! grep -qiE 'toomanyrequests|too many requests|(^|[^0-9a-f])429([^0-9a-f]|$)' "$err"; then
    exit "$status"
  fi
  # stderr: stdout may be piped (into jq), so no workflow annotation here.
  echo "Registry rate limit (try $try of $attempts); trying again in ${delay}s" >&2
  sleep "$delay"
  delay=$((delay * 3))
done
