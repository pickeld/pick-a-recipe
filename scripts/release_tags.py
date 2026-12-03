#!/usr/bin/env python3
"""Pick and order release tags for the repo in the current directory.

    release_tags.py next             the next tag, vYY.MM.DD or vYY.MM.DD-N
    release_tags.py highest          the highest release tag, if any
    release_tags.py containing SHA   the lowest release tag containing SHA

Tags are compared by meaning, never as strings: mixed with the old monthly
tags, sort -V and git's v:refname put v26.12.5 above v26.12.03. The order is
SemVer v1.x.y by number, then the legacy monthly and daily tags by their
version_code.py code. Anything else (recovered-wip-*, v26.12.3x, v26.12.03-02)
is not a release tag and is ignored. So is a release candidate such as
v26.12.04-rc1: it has a build code but is never a release, so it is never the
highest or containing tag and never takes a number from the day.

`next` uses the UTC day, or RELEASE_DATE=YY.MM.DD (tests only). It refuses to
go backwards when a daily tag is dated after today, and stops at 99 releases
in one day.
"""

import datetime
import os
import re
import subprocess
import sys

import version_code as vc

_SEMVER = re.compile(r"v(0|[1-9][0-9]?)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", re.ASCII)
_RELEASE_DATE = re.compile(r"[0-9]{2}\.[0-9]{2}\.[0-9]{2}", re.ASCII)


def order_key(tag):
    """Return a sort key for a release tag, or None for any other tag."""
    if vc.split_rc(tag)[1] is not None:
        return None
    try:
        return (2, vc.version_code(tag))
    except ValueError:
        pass
    match = _SEMVER.fullmatch(tag)
    if match and int(match.group(1)) < vc.FIRST_YEAR:
        return (1, *(int(part) for part in match.groups()))
    return None


def _daily_tags(tags):
    for tag in tags:
        if tag in vc.LEGACY_MONTHLY_TAGS:
            continue
        try:
            yield tag, vc.parse_daily(tag)
        except ValueError:
            continue


def next_tag(tags, today):
    """Return the next daily tag for `today`, or raise ValueError."""
    daily = list(_daily_tags(tags))
    future = [tag for tag, (day, _) in daily if day > today]
    if future:
        highest = max(future, key=vc.version_code)
        raise ValueError(f"the existing {highest} is dated after today ({today:%y.%m.%d})")
    plain = f"v{today:%y.%m.%d}"
    taken = max((ordinal for _, (day, ordinal) in daily if day == today), default=0)
    if plain in vc.LEGACY_MONTHLY_TAGS and plain in tags:
        taken = max(taken, 1)
    ordinal = taken + 1
    if ordinal > vc.MAX_PER_DAY:
        raise ValueError(f"{plain} already has {vc.MAX_PER_DAY} releases")
    return plain if ordinal == 1 else f"{plain}-{ordinal}"


def _today():
    value = os.environ.get("RELEASE_DATE")
    if value is None:
        return datetime.datetime.now(datetime.timezone.utc).date()
    if not _RELEASE_DATE.fullmatch(value):
        raise ValueError(f"RELEASE_DATE must be YY.MM.DD, got {value!r}")
    day, _ = vc.parse_daily(f"v{value}")
    return day


def _git_tags(*args):
    result = subprocess.run(
        ["git", "tag", "--list", "v[0-9]*", *args],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git tag failed: {result.stderr.strip()}")
    return result.stdout.split()


def _ordered(tags):
    return sorted((tag for tag in tags if order_key(tag)), key=order_key)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    command = args[0] if args else ""
    prefix = "next-version" if command == "next" else "release_tags"
    try:
        if command == "next" and len(args) == 1:
            print(next_tag(set(_git_tags()), _today()))
        elif command == "highest" and len(args) == 1:
            ordered = _ordered(_git_tags())
            if ordered:
                print(ordered[-1])
        elif command == "containing" and len(args) == 2:
            ordered = _ordered(_git_tags("--contains", args[1]))
            if ordered:
                print(ordered[0])
        else:
            print("usage: release_tags.py next | highest | containing SHA", file=sys.stderr)
            return 2
    except (ValueError, RuntimeError) as exc:
        print(f"{prefix}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
