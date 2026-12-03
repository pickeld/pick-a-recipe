#!/usr/bin/env bash
# Run a Docker registry command, and run it again when Docker Hub refuses it
# for its pull rate limit (toomanyrequests / HTTP 429). Any other failure
# fails at once.
#
#   scripts/registry-retry.sh docker buildx imagetools create --tag ... ...
#
# Up to REGISTRY_RETRY_ATTEMPTS tries (3), waiting REGISTRY_RETRY_DELAY
# seconds (30) and then three times as long before each new try. stdout is
# passed through untouched, so the output can be piped, e.g. into jq.
set -uo pipefail

attempts=${REGISTRY_RETRY_ATTEMPTS:-3}
delay=${REGISTRY_RETRY_DELAY:-30}
err=$(mktemp); trap 'rm -f "$err"' EXIT

for ((try = 1; ; try++)); do
  "$@" 2>"$err"
  status=$?
  cat "$err" >&2
  ((status == 0)) && exit 0
  if ((try >= attempts)) ||
     ! grep -qiE 'toomanyrequests|too many requests|(^|[^0-9a-f])429([^0-9a-f]|$)' "$err"; then
    exit "$status"
  fi
  # stderr: stdout may be piped (into jq), so no workflow annotation here.
  echo "Docker Hub rate limit (try $try of $attempts); trying again in ${delay}s" >&2
  sleep "$delay"
  delay=$((delay * 3))
done
