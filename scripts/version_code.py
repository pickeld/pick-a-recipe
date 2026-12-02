#!/usr/bin/env python3
"""Map a calendar release tag, vYY.M.N, to an integer build version.

Used by .github/workflows/release-apk.yml for the Android versionCode, and by
release.yml to refuse a tag that has no valid code before anything is
published.

    version_code.py v26.12.3                      prints 2612003

The code is YY * 100000 + M * 1000 + N, so it rises with every release that
scripts/next-version.sh hands out: by N within a month, by M within a year and
by YY across years. The limits follow from that:

  - YY is two digits and at least 26. Every APK shipped before the switch to
    calendar versions (v1.x, versionCode up to 36) sits below v26.1.0, which is
    2601000, and v99.12.999 is 9912999, far below Android's 2100000000 cap.
  - M is 1-12 and N is 0-999. A thousandth release in one month would run into
    the next month's codes, so v26.12.1000 is refused rather than wrapped.
  - Leading zeros are refused: v26.12.08 and v26.12.8 would share a code.
    The input is never trimmed or normalised, and SemVer tags such as v1.9.25
    are refused rather than read as 109025.

The APK must stay universal. `flutter build apk --split-per-abi` adds a
per-ABI offset to the versionCode, and those offsets can collide with
calendar codes.

iOS will use the same integer for CFBundleVersion, with YY.M.N as
CFBundleShortVersionString, just as Android's versionName is YY.M.N.
"""

import argparse
import re
import sys

_TAG = re.compile(r"v(\d{2})\.([1-9]|1[0-2])\.(0|[1-9]\d{0,2})", re.ASCII)
FIRST_YEAR = 26


def version_code(tag: str) -> int:
    """Return the build version for a calendar tag, or raise ValueError."""
    match = _TAG.fullmatch(tag)
    if not match or int(match.group(1)) < FIRST_YEAR:
        raise ValueError(f"{tag!r} is not a calendar version vYY.M.N")
    year, month, counter = (int(part) for part in match.groups())
    return year * 100_000 + month * 1_000 + counter


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tag", help="release tag, e.g. v26.12.0")
    args = parser.parse_args(argv)
    try:
        print(version_code(args.tag))
    except ValueError as exc:
        print(f"version_code: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
