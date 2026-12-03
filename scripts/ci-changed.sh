#!/usr/bin/env bash
# Did any of the given paths change in this CI run? Prints true or false.
#
#   scripts/ci-changed.sh Dockerfile requirements.txt push-relay/
#
# Reads the event from EVENT (github.event_name), PR_BASE and PR_HEAD (the pull
# request's base and head SHAs), PUSH_BEFORE (github.event.before) and SHA
# (github.sha). Needs the full history (checkout with fetch-depth: 0).
#
# A push compares its old and new tips, so a force-push that removed a file
# still counts. A pull request compares against the merge base of its base and
# head; a dispatch against its merge base with origin/main. When no base can
# be found (a new branch, a shallow clone) it prints true: in doubt, build.
set -uo pipefail

is_sha() { [[ "$1" =~ ^[0-9a-f]{40}$ && "$1" != 0000000000000000000000000000000000000000 ]]; }
have() { is_sha "$1" && git cat-file -e "$1^{commit}" 2>/dev/null; }

from='' head=''
case "${EVENT:-}" in
  push) head="${SHA:-}"; have "${PUSH_BEFORE:-}" && from="$PUSH_BEFORE" ;;
  pull_request)
    head="${PR_HEAD:-}"
    have "${PR_BASE:-}" && have "$head" && from="$(git merge-base "$PR_BASE" "$head" 2>/dev/null || true)"
    ;;
  workflow_dispatch)
    head="${SHA:-}"
    from="$(git merge-base origin/main "$head" 2>/dev/null || true)"
    [[ "$from" == "$head" ]] && from=''
    ;;
esac

if ! have "$from" || ! have "$head"; then
  echo "No usable base commit for ${EVENT:-unknown event}; treating the paths as changed" >&2
  echo true
  exit 0
fi
git diff --quiet --no-renames "$from" "$head" -- "$@"
case $? in
  0) echo false ;;
  1) echo true ;;
  *) echo "git diff failed" >&2; exit 2 ;;
esac
