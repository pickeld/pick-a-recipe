#!/usr/bin/env python3
"""Map a calendar release tag, vYY.MM.DD[-N], to an integer build version.

Used by .github/workflows/release-apk.yml for the Android versionCode, and by
release.yml to refuse a tag that has no valid code before anything is
published.

    version_code.py v26.12.03                     prints 26120300
    version_code.py v26.12.03-2                   prints 26120302

Releases are tagged by UTC day. The first release of a day is vYY.MM.DD, and
later ones that day are vYY.MM.DD-2, -3 and so on: the suffix is the release's
number that day, so there is no -1. The code is

    YY * 1000000 + MM * 10000 + DD * 100 + S

where S is 0 for the plain tag and N for -N. It rises with every release
scripts/release_tags.py hands out: by S within a day, then by day, month and
year. The limits follow from that:

  - YY is two digits and at least 26, and the date must exist: v26.02.30 and
    v27.02.29 are refused, v28.02.29 is not.
  - MM and DD are always two digits and N is 2-99 with no leading zero, so no
    two spellings share a code. A hundredth release in one day would run into
    the next day's codes, so release_tags.py refuses it rather than wrap.
  - v99.12.31-99 is 99123199, below Android's 2100000000 cap.
  - The input is never trimmed or normalised, and SemVer tags such as v1.9.25
    are refused rather than read as a date.

LEGACY_MONTHLY_TAGS are the tags cut under the earlier monthly scheme,
vYY.M.N with N counting the month's releases from 0. They keep their old code
YY * 100000 + M * 1000 + N, at most 9912999, so every daily code is above
them, and every APK shipped before calendar versions (v1.x, versionCode up to
36) is below both. The set is explicit and frozen: an old-shaped tag outside it
is refused, because v26.12.10 could be the month's eleventh release or
10 December.

The APK must stay universal. `flutter build apk --split-per-abi` adds a
per-ABI offset to the versionCode, and those offsets can collide with
calendar codes.

iOS will use the same integer for CFBundleVersion. CFBundleShortVersionString
is left to the iOS release workflow: it takes at most three numeric
components, and a second App Store release on the same day needs a higher one
than the first. Never pass the tag as Flutter's iOS --build-name: Flutter
strips the non-numeric characters, so 26.12.03-2 becomes 26.12.032, which
sorts above the next day's 26.12.04.
"""

import argparse
import datetime
import re
import sys

FIRST_YEAR = 26
MAX_PER_DAY = 99

LEGACY_MONTHLY_TAGS = frozenset({
    "v26.12.0", "v26.12.1", "v26.12.2", "v26.12.3", "v26.12.4", "v26.12.5",
})

_DAILY = re.compile(
    r"v([0-9]{2})\.([0-9]{2})\.([0-9]{2})(?:-([2-9]|[1-9][0-9]))?", re.ASCII
)
_MONTHLY = re.compile(r"v([0-9]{2})\.([1-9]|1[0-2])\.(0|[1-9][0-9]{0,2})", re.ASCII)


def parse_daily(tag: str) -> tuple[datetime.date, int]:
    """Return (day, ordinal) for a daily tag, or raise ValueError.

    The plain vYY.MM.DD is the day's first release, ordinal 1; -N is ordinal N.
    """
    match = _DAILY.fullmatch(tag)
    if not match:
        raise ValueError(f"{tag!r} is not a calendar version vYY.MM.DD[-N]")
    year, month, day = (int(part) for part in match.groups()[:3])
    if year < FIRST_YEAR:
        raise ValueError(f"{tag!r} is older than the calendar versions (20{FIRST_YEAR} on)")
    try:
        date = datetime.date(2000 + year, month, day)
    except ValueError:
        raise ValueError(f"{tag!r} is not a real date") from None
    return date, int(match.group(4) or 1)


def version_code(tag: str) -> int:
    """Return the build version for a calendar tag, or raise ValueError."""
    if tag in LEGACY_MONTHLY_TAGS:
        year, month, counter = (int(part) for part in _MONTHLY.fullmatch(tag).groups())
        return year * 100_000 + month * 1_000 + counter
    date, ordinal = parse_daily(tag)
    suffix = 0 if ordinal == 1 else ordinal
    return (date.year - 2000) * 1_000_000 + date.month * 10_000 + date.day * 100 + suffix


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tag", help="release tag, e.g. v26.12.03")
    args = parser.parse_args(argv)
    try:
        print(version_code(args.tag))
    except ValueError as exc:
        print(f"version_code: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
