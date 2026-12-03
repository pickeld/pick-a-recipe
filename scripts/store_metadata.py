#!/usr/bin/env python3
"""Generate the Play store listing files from docs/store/play-listing.md.

docs/store/play-listing.md is the one place the listing text is edited. This
writes it out in the fastlane layout that the Play upload reads:

    mobile/fastlane/metadata/android/<locale>/title.txt
                                             /short_description.txt
                                             /full_description.txt

Run from the repository root after editing the listing, and commit the
result. `--check` writes nothing and exits 1 when a file is stale;
tests/test_store_metadata.py runs it in the Server tests job.

Parsing rules for the markdown:
- `## English (en-US)` and `## Hebrew (iw-IL)` start a locale.
- `**App name** (N): text` is the title.
- The first `>` quote after `**Short description**` is the short
  description; the one after `**Full description**` is the full one.
- In the full description, hard-wrapped lines are joined. A line starting
  with `•` starts a new line, and a short first line of a paragraph with no
  final punctuation is a heading that keeps its own line.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "docs", "store", "play-listing.md")
OUT = os.path.join(ROOT, "mobile", "fastlane", "metadata", "android")
# Play's limits (docs/store/play-listing.md cites the page).
LIMITS = {"title": 30, "short_description": 80, "full_description": 4000}
HEADING_MAX = 45


def _join_paragraph(lines):
    first = lines[0]
    heading = len(lines) > 1 and len(first) <= HEADING_MAX and not re.search(r"[.,:;!?]$", first)
    out = [first]
    for i, line in enumerate(lines[1:], start=1):
        if line.startswith("•") or (i == 1 and heading):
            out.append(line)
        else:
            out[-1] = f"{out[-1]} {line}"
    return "\n".join(out)


def _quote(lines, start):
    """The `>` block that begins at or after lines[start], as paragraphs."""
    i = start
    while i < len(lines) and not lines[i].startswith(">"):
        i += 1
    block = []
    while i < len(lines) and lines[i].startswith(">"):
        block.append(lines[i][1:].strip())
        i += 1
    paragraphs, cur = [], []
    for line in block + [""]:
        if line:
            cur.append(line)
        elif cur:
            paragraphs.append(cur)
            cur = []
    return paragraphs


def parse(text):
    """{locale: {title, short_description, full_description}}."""
    lines = text.splitlines()
    result, locale = {}, None
    for i, line in enumerate(lines):
        m = re.match(r"## \w+ \(([a-zA-Z]{2}-[A-Z]{2})\)\s*$", line)
        if m:
            locale = m.group(1)
            result[locale] = {}
            continue
        if line.startswith("## "):
            locale = None
        if not locale:
            continue
        m = re.match(r"\*\*App name\*\* \(\d+\): (.+)$", line)
        if m:
            result[locale]["title"] = m.group(1).strip()
        elif line.startswith("**Short description**"):
            result[locale]["short_description"] = " ".join(sum(_quote(lines, i + 1), []))
        elif line.startswith("**Full description**"):
            result[locale]["full_description"] = "\n\n".join(_join_paragraph(p) for p in _quote(lines, i + 1))
    for loc, fields in result.items():
        for key, limit in LIMITS.items():
            if not fields.get(key):
                raise ValueError(f"{loc}: no {key} found in play-listing.md")
            if len(fields[key]) > limit:
                raise ValueError(f"{loc}: {key} is {len(fields[key])} characters, Play allows {limit}")
    return result


def files(listing):
    return {
        os.path.join(OUT, loc, f"{key}.txt"): value + "\n"
        for loc, fields in listing.items()
        for key, value in fields.items()
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--check", action="store_true", help="report stale files without writing")
    a = p.parse_args(argv)
    with open(SOURCE, encoding="utf-8") as f:
        wanted = files(parse(f.read()))
    stale = []
    for path, content in wanted.items():
        try:
            with open(path, encoding="utf-8") as f:
                current = f.read()
        except FileNotFoundError:
            current = None
        if current == content:
            continue
        stale.append(os.path.relpath(path, ROOT))
        if not a.check:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
    if a.check and stale:
        print("Stale; run python scripts/store_metadata.py:\n  " + "\n  ".join(stale), file=sys.stderr)
        return 1
    for path in stale:
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
