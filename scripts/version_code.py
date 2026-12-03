#!/usr/bin/env python3
"""Map a calendar release tag, vYY.MM.DD[-N][-rcK], to an integer build version.

Used by .github/workflows/release-apk.yml for the Android versionCode, and by
release.yml to refuse a tag that has no valid code before anything is
published.

    version_code.py v26.12.03                     prints 261203009
    version_code.py v26.12.03-2                   prints 261203029
    version_code.py v26.12.04-rc1                 prints 261204001

Releases are tagged by UTC day. The first release of a day is vYY.MM.DD, and
later ones that day are vYY.MM.DD-2, -3 and so on: the suffix is the release's
number that day, so there is no -1. A release candidate is tagged by hand as
<final tag>-rcK, K 1-8, naming the final it precedes: v26.12.04-rc1,
v26.12.04-2-rc3. The code is

    (YYMMDD * 100 + S) * 10 + R

where S is 0 for the plain tag and N for -N, and R is K for -rcK and 9 for
the final. It rises with every release scripts/release_tags.py hands out: by
S within a day, then by day, month and year, and within one release from rc1
to rc8 to the final. Two consequences the release order depends on:

  - the final of a release is above its rc8, since R is 9 against 8;
  - any rc is above the previous release's final: YYMMDD * 100 + S is at
    least one higher, which is worth 10, more than R can make up.

The limits follow from that:

  - YY is two digits and at least 26, and the date must exist: v26.02.30 and
    v27.02.29 are refused, v28.02.29 is not.
  - MM and DD are always two digits, N is 2-99 and K is 1-8, neither with a
    leading zero, so no two spellings share a code. A hundredth release in one
    day would run into the next day's codes, so release_tags.py refuses it
    rather than wrap. Only a daily tag takes -rcK, never a legacy monthly one.
  - v99.12.31-99 is 991231999, below Android's 2100000000 cap.
  - The input is never trimmed or normalised, and SemVer tags such as v1.9.25
    are refused rather than read as a date.

The x10 scale replaced YYMMDD * 100 + S, which had no room for an rc: after
the -99 slot, consecutive days were only 1 apart. The jump happens once, for
every daily tag at the same time, and only upwards. The old daily codes were
at most 99123199 (the ones shipped are near 26120300), and the lowest new
code, v26.01.01-rc1, is 260101001, so every new build installs over every
build shipped before it. iOS (parked) will use the same integer for
CFBundleVersion and starts on the new scale.

LEGACY_MONTHLY_TAGS are the tags cut under the earlier monthly scheme,
vYY.M.N with N counting the month's releases from 0. They keep their old code
YY * 100000 + M * 1000 + N, at most 9912999, so every daily code is above
them, and every APK shipped before calendar versions (v1.x, versionCode up to
36) is below both. The set is explicit and frozen: an old-shaped tag outside it
is refused, because v26.12.10 could be the month's eleventh release or
10 December.

The Gradle release lanes pass this code as -PversionCode and the tag without
its 'v' as -PversionName. The APK must stay universal: ABI splits that add a
per-ABI offset to the versionCode could collide with calendar codes.

CFBundleShortVersionString is left to the iOS release workflow: it takes at
most three numeric components, and a second App Store release on the same
day needs a higher one than the first. Never derive it from the tag by
stripping the non-numeric characters: 26.12.03-2 would become 26.12.032,
which sorts above the next day's 26.12.04.
"""

import argparse
import datetime
import re
import sys

FIRST_YEAR = 26
MAX_PER_DAY = 99
MAX_RC = 8
FINAL = 9  # R for a final release; an rc's R is its K.

LEGACY_MONTHLY_TAGS = frozenset({
    "v26.12.0", "v26.12.1", "v26.12.2", "v26.12.3", "v26.12.4", "v26.12.5",
})

_DAILY = re.compile(
    r"v([0-9]{2})\.([0-9]{2})\.([0-9]{2})(?:-([2-9]|[1-9][0-9]))?", re.ASCII
)
_RC = re.compile(r"(.*)-rc([1-8])", re.ASCII)
_MONTHLY = re.compile(r"v([0-9]{2})\.([1-9]|1[0-2])\.(0|[1-9][0-9]{0,2})", re.ASCII)


def parse_daily(tag: str) -> tuple[datetime.date, int]:
    """Return (day, ordinal) for a daily final tag, or raise ValueError.

    The plain vYY.MM.DD is the day's first release, ordinal 1; -N is ordinal N.
    An rc tag is refused here: it is not a release of its own.
    """
    match = _DAILY.fullmatch(tag)
    if not match:
        raise ValueError(f"{tag!r} is not a calendar version vYY.MM.DD[-N][-rcK]")
    year, month, day = (int(part) for part in match.groups()[:3])
    if year < FIRST_YEAR:
        raise ValueError(f"{tag!r} is older than the calendar versions (20{FIRST_YEAR} on)")
    try:
        date = datetime.date(2000 + year, month, day)
    except ValueError:
        raise ValueError(f"{tag!r} is not a real date") from None
    return date, int(match.group(4) or 1)


def split_rc(tag: str) -> tuple[str, int | None]:
    """Return (final tag, K) for a tag shaped <final>-rcK, else (tag, None).

    Only the shape is read here; version_code() checks the final part.
    """
    match = _RC.fullmatch(tag)
    if not match:
        return tag, None
    return match.group(1), int(match.group(2))


def version_code(tag: str) -> int:
    """Return the build version for a calendar tag, or raise ValueError."""
    if tag in LEGACY_MONTHLY_TAGS:
        year, month, counter = (int(part) for part in _MONTHLY.fullmatch(tag).groups())
        return year * 100_000 + month * 1_000 + counter
    final, rc = split_rc(tag)
    try:
        date, ordinal = parse_daily(final)
    except ValueError as exc:
        if rc is None:
            raise
        raise ValueError(f"{tag!r}: -rcK must follow a daily tag ({exc})") from None
    suffix = 0 if ordinal == 1 else ordinal
    day = (date.year - 2000) * 10_000 + date.month * 100 + date.day
    return (day * 100 + suffix) * 10 + (FINAL if rc is None else rc)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tag", help="release tag, e.g. v26.12.03 or v26.12.04-rc1")
    args = parser.parse_args(argv)
    try:
        print(version_code(args.tag))
    except ValueError as exc:
        print(f"version_code: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
