"""scripts/store_metadata.py: Play listing files stay in sync with docs/store."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import store_metadata as sm  # noqa: E402

SAMPLE = """# Listing

## English (en-US)

**App name** (5): Hello

**Short description** (9):

> Short one

**Full description**:

> The first paragraph is hard-wrapped the way the listing is, at around seventy
> characters.
>
> What you can do
> • A bullet that is
> wrapped
> • Second bullet
>
> IMPORTANT: a long first line with no final punctuation and no heading
> continues here.

## Category, tags, contact

**App name** (3): not a locale
"""


class ParseTests(unittest.TestCase):
    def test_sample(self):
        listing = sm.parse(SAMPLE)
        self.assertEqual(list(listing), ["en-US"])
        en = listing["en-US"]
        self.assertEqual(en["title"], "Hello")
        self.assertEqual(en["short_description"], "Short one")
        self.assertEqual(
            en["full_description"],
            "The first paragraph is hard-wrapped the way the listing is, at around seventy characters.\n\n"
            "What you can do\n• A bullet that is wrapped\n• Second bullet\n\n"
            "IMPORTANT: a long first line with no final punctuation and no heading continues here.",
        )

    def test_limit_enforced(self):
        with self.assertRaisesRegex(ValueError, "title is 31 characters"):
            sm.parse(SAMPLE.replace("Hello", "x" * 31))

    def test_missing_field(self):
        with self.assertRaisesRegex(ValueError, "no short_description"):
            sm.parse(SAMPLE.replace("**Short description**", "**Short**"))


class RepoTests(unittest.TestCase):
    def test_both_locales_parsed(self):
        with open(sm.SOURCE, encoding="utf-8") as f:
            self.assertEqual(sorted(sm.parse(f.read())), ["en-US", "iw-IL"])

    def test_committed_files_are_current(self):
        self.assertEqual(sm.main(["--check"]), 0, "run python scripts/store_metadata.py and commit")


if __name__ == "__main__":
    unittest.main()
