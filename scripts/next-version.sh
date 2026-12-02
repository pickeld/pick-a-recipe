#!/usr/bin/env bash
# Prints the next release tag, vYY.MM.DD or vYY.MM.DD-N, for the repo in the
# current directory. RELEASE_DATE=26.12.03 overrides the UTC day (tests only).
# The rules are in scripts/release_tags.py.
set -euo pipefail
exec python3 "$(dirname "$0")/release_tags.py" next
