#!/usr/bin/env bash
# Prints the next release tag, vYY.M.N, for the repo in the current directory.
set -euo pipefail
# RELEASE_YM=26.12 overrides the clock (tests only); otherwise the UTC month now.
if [[ -n ${RELEASE_YM:-} ]]; then
  IFS=. read -r YY M <<<"$RELEASE_YM"
else
  # One date call, so the year and the month come from the same instant even
  # at midnight on New Year's Eve.
  read -r YY M < <(date -u '+%y %m')
fi
M=$((10#$M))   # 10#: "08" and "09" are not valid octal in bash arithmetic
PREFIX="v$YY.$M."
# Highest N already used this month. max+1, not a count, so a deleted tag is never reused.
LAST_N=$(git tag --list "${PREFIX}*" \
  | sed -nE "s/^v${YY}\.${M}\.([0-9]+)$/\1/p" | sort -n | tail -1)
if [[ -n $LAST_N ]]; then
  N=$((10#$LAST_N + 1))   # 10# again, for a hand-made tag such as v26.12.08
else
  N=0
fi
TAG="$PREFIX$N"
# Calendar versions only move forward. If an existing tag sorts above this one,
# the clock or the tags are wrong: stop rather than publish out of order.
HIGHEST=$(git tag --list 'v[0-9]*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -1 || true)
if [[ -n $HIGHEST && $(printf '%s\n%s\n' "$HIGHEST" "$TAG" | sort -V | tail -1) != "$TAG" ]]; then
  echo "next-version: $TAG would sort below the existing $HIGHEST" >&2
  exit 1
fi
echo "$TAG"
