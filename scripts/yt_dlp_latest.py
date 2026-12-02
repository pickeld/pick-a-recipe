#!/usr/bin/env python3
"""Read, compare and rewrite the yt-dlp pin in requirements.txt.

Used by .github/workflows/yt-dlp-update.yml, which bumps the pin whenever
yt-dlp publishes a release, and by the image smoke check in ci.yml.

    yt_dlp_latest.py current                      print the pinned version
    yt_dlp_latest.py check --pypi-json FILE       print a newer release, or nothing
    yt_dlp_latest.py pin VERSION                  rewrite the pin to VERSION

FILE is the body of https://pypi.org/pypi/yt-dlp/json. The workflow fetches it
itself, so this script never touches the network and the tests can feed it
whatever PyPI might plausibly send.

Versions are compared with packaging, never as strings: yt-dlp numbers its
releases YYYY.M.D (now and then with a fourth part for a hotfix), so
"2026.10.21" sorts above "2026.9.30" only numerically, and the module itself
reports "2026.08.19" for what PyPI calls 2026.8.19.
"""

import argparse
import json
import re
import sys

from packaging.version import InvalidVersion, Version

DEFAULT_REQUIREMENTS = "requirements.txt"

# A requirement line for yt-dlp with optional extras, as pip would read it.
# The name is matched the way pip normalises it, so yt_dlp and YT-DLP count,
# but yt-dlp-ejs and other packages that merely start with the name do not.
_REQUIREMENT = re.compile(
    r"^(?P<lead>\s*yt[-_.]dlp(?![\w.-])\s*(?:\[[^\]]*\])?\s*)"
    r"(?P<spec>[^#;\s][^#;]*?)?(?P<tail>\s*(?:[;#].*)?)$",
    re.IGNORECASE,
)
_PIN = re.compile(r"^==\s*(?P<version>[^\s,=]+)$")


class PinError(ValueError):
    """requirements.txt does not hold exactly one exact yt-dlp pin."""


def _find_pin(lines):
    """Return (index, match, version) for the single yt-dlp requirement line."""
    found = []
    for index, line in enumerate(lines):
        match = _REQUIREMENT.match(line.rstrip("\r\n"))
        if match:
            found.append((index, match))
    if not found:
        raise PinError("no yt-dlp requirement found")
    if len(found) > 1:
        lines_at = ", ".join(str(index + 1) for index, _ in found)
        raise PinError(f"yt-dlp is listed more than once (lines {lines_at})")

    index, match = found[0]
    spec = (match.group("spec") or "").strip()
    pin = _PIN.match(spec)
    if not pin:
        raise PinError(
            f"yt-dlp on line {index + 1} is not pinned with == "
            f"(found {spec or 'no version'!r})"
        )
    version = pin.group("version")
    try:
        Version(version)
    except InvalidVersion as exc:
        raise PinError(f"yt-dlp is pinned to an invalid version {version!r}") from exc
    return index, match, version


def read_pin(path=DEFAULT_REQUIREMENTS):
    """Return the version yt-dlp is pinned to in a requirements file."""
    with open(path, encoding="utf-8") as handle:
        lines = handle.readlines()
    return _find_pin(lines)[2]


def newer_version(pinned, pypi_json):
    """Return PyPI's latest yt-dlp release if it is newer than pinned, else None.

    Only info.version is considered: that is PyPI's own pick of the latest
    final release. yt-dlp also uploads a nightly to PyPI every day, and those
    must never land in the image, so a pre- or dev release there is ignored
    rather than chased. A release whose files are all yanked is ignored too.
    """
    try:
        latest = pypi_json["info"]["version"]
    except (KeyError, TypeError) as exc:
        raise ValueError("PyPI response has no info.version") from exc
    if not isinstance(latest, str):
        raise ValueError(f"PyPI info.version is not a string: {latest!r}")
    try:
        latest_version = Version(latest)
    except InvalidVersion as exc:
        raise ValueError(f"PyPI info.version is not a valid version: {latest!r}") from exc

    if latest_version.is_prerelease or latest_version.is_devrelease:
        return None
    if latest_version <= Version(pinned):
        return None

    if pypi_json["info"].get("yanked"):
        return None
    files = (pypi_json.get("releases") or {}).get(latest)
    if files is None:
        # The top-level urls list describes the release info.version names.
        files = pypi_json.get("urls") or []
    if not files or all(f.get("yanked") for f in files):
        return None
    return latest


def rewrite_pin(path, new_version):
    """Point the yt-dlp pin at new_version, leaving every other byte alone."""
    try:
        version = Version(new_version)
    except InvalidVersion as exc:
        raise PinError(f"not a valid version: {new_version!r}") from exc
    if version.is_prerelease or version.is_devrelease:
        raise PinError(f"refusing to pin a pre-release: {new_version}")

    with open(path, encoding="utf-8", newline="") as handle:
        lines = handle.readlines()
    index, match, current = _find_pin(lines)
    if version < Version(current):
        raise PinError(
            f"refusing to downgrade yt-dlp from {current} to {new_version}; "
            "edit requirements.txt by hand if that is really wanted"
        )

    line = lines[index]
    ending = line[len(line.rstrip("\r\n")):]
    lines[index] = f"{match.group('lead')}=={version}{match.group('tail')}{ending}"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.writelines(lines)
    return str(version)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--requirements", default=DEFAULT_REQUIREMENTS,
        help=f"requirements file holding the pin (default: {DEFAULT_REQUIREMENTS})",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("current", help="print the pinned version")
    check = commands.add_parser("check", help="print a newer release, or nothing")
    check.add_argument("--pypi-json", required=True, help="saved https://pypi.org/pypi/yt-dlp/json")
    pin = commands.add_parser("pin", help="rewrite the pin")
    pin.add_argument("version")
    args = parser.parse_args(argv)

    try:
        if args.command == "current":
            print(read_pin(args.requirements))
        elif args.command == "check":
            pinned = read_pin(args.requirements)
            with open(args.pypi_json, encoding="utf-8") as handle:
                data = json.load(handle)
            newer = newer_version(pinned, data)
            if newer:
                print(newer)
        else:
            print(rewrite_pin(args.requirements, args.version))
    except (OSError, ValueError) as exc:
        # json.JSONDecodeError and PinError are both ValueErrors.
        print(f"yt_dlp_latest: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
